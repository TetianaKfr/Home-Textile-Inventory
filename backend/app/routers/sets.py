from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import Context, get_context, require_role
from app.models import HouseholdObject, Item, SavedSet, SetLink
from app.serialize import item_dict
from app.services.activity import add_history
from app.services.matching import _unit_place_rank, build_match, reserved_by_saved_sets, units_free_for_set
from app.services.places import location_catalog

router = APIRouter(prefix="/api")


class MatchIn(BaseModel):
    object_id: int
    table_overhang_cm: float | None = None
    sheet_side_overhang_cm: float | None = None
    sheet_head_overhang_cm: float | None = None
    sheet_foot_overhang_cm: float | None = None
    size_tolerance_cm: float | None = None
    duvet_tolerance_cm: float | None = None
    pillow_allowance_cm: float | None = None
    curtain_fullness: float | None = None
    home_id: int | None = None


class SetIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    object_id: int | None = None
    notes: str = ""
    item_ids: list[int] = []
    roles: dict[str, str] = {}
    quantities: dict[str, int] = {}


@router.post("/matching")
def match(payload: MatchIn, ctx: Context = Depends(get_context)):
    obj = ctx.db.get(HouseholdObject, payload.object_id)
    if obj is None or obj.archived or obj.family_id != ctx.family.id:
        raise HTTPException(status_code=404, detail="Object not found")
    if payload.home_id is not None:
        homes, _, _, _ = location_catalog(ctx.db, ctx.family.id)
        if not any(home.id == payload.home_id for home in homes):
            raise HTTPException(status_code=404, detail="Home not found")
    overrides = payload.model_dump(exclude={"object_id", "home_id"}, exclude_none=True)
    preferences = {**(ctx.family.preferences or {})}
    return build_match(ctx.db, ctx.family.id, obj, overrides, preferences, payload.home_id)


@router.get("/sets")
def list_sets(ctx: Context = Depends(get_context)):
    stmt = (
        select(SavedSet)
        .where(SavedSet.family_id == ctx.family.id, SavedSet.archived.is_(False))
        .options(selectinload(SavedSet.links).selectinload(SetLink.item).selectinload(Item.units), selectinload(SavedSet.links).selectinload(SetLink.item).selectinload(Item.category), selectinload(SavedSet.links).selectinload(SetLink.item).selectinload(Item.photos), selectinload(SavedSet.household_object))
        .order_by(SavedSet.updated_at.desc())
    )
    _, _, _, path = location_catalog(ctx.db, ctx.family.id)
    return [_set_dict(row, path) for row in ctx.db.scalars(stmt)]


@router.post("/sets", status_code=201)
def create_set(payload: SetIn, ctx: Context = Depends(require_role("editor"))):
    obj = None
    if payload.object_id is not None:
        obj = ctx.db.get(HouseholdObject, payload.object_id)
        if obj is None or obj.family_id != ctx.family.id:
            raise HTTPException(status_code=422, detail="The related object is not in this family group")
    share_object_id = obj.id if obj is not None and obj.kind in {"bed", "mattress"} else None
    unit_ids, whole_items, _shared_ids = reserved_by_saved_sets(ctx.db, ctx.family.id, share_object_id)
    _, rooms, locations, _ = location_catalog(ctx.db, ctx.family.id)
    loc_room = {location.id: location.room_id for location in locations}
    room_home = {room.id: room.home_id for room in rooms}
    room_id = obj.room_id if obj else None
    home_id = obj.home_id if obj else None

    def rank_of(unit) -> int:
        return _unit_place_rank(unit, loc_room, room_home, room_id, home_id)

    chosen: list[tuple[Item, list, str]] = []
    seen: set[int] = set()
    for item_id in payload.item_ids:
        if item_id in seen:
            continue
        seen.add(item_id)
        item = ctx.db.get(Item, item_id)
        if item is None or item.family_id != ctx.family.id:
            raise HTTPException(status_code=422, detail=f"Item {item_id} is not in this family group")
        need = payload.quantities.get(str(item_id), 1)
        if need < 1:
            raise HTTPException(status_code=422, detail="Quantity must be at least 1")
        free = units_free_for_set(item, unit_ids, whole_items, rank_of)
        if len(free) < need:
            reserved = item.id in whole_items or any(getattr(unit, "id", None) in unit_ids for unit in item.units)
            if not free and reserved:
                raise HTTPException(status_code=422, detail=f"{item.name} is already saved in another set")
            if not free:
                raise HTTPException(status_code=422, detail=f"{item.name} has no available pieces")
            raise HTTPException(
                status_code=422,
                detail=f"Only {len(free)} of {item.name} can be saved. The others are already in a saved set.",
            )
        picked = free[:need]
        unit_ids.update(unit.id for unit in picked)
        chosen.append((item, picked, payload.roles.get(str(item_id), "")))

    saved = SavedSet(family_id=ctx.family.id, name=payload.name.strip(), object_id=payload.object_id, notes=payload.notes)
    ctx.db.add(saved)
    ctx.db.flush()
    for item, picked, role in chosen:
        for unit in picked:
            ctx.db.add(SetLink(set_id=saved.id, item_id=item.id, unit_id=unit.id, role=role))
        add_history(
            ctx.db,
            ctx.family.id,
            ctx.user.id,
            "added_to_set",
            item.id,
            new={"set": saved.name, "quantity": len(picked)},
        )
    ctx.db.commit()
    return {"id": saved.id, "name": saved.name}


@router.delete("/sets/{set_id}")
def archive_set(set_id: int, ctx: Context = Depends(require_role("editor"))):
    saved = ctx.db.get(SavedSet, set_id)
    if saved is None or saved.family_id != ctx.family.id:
        raise HTTPException(status_code=404, detail="Saved set not found")
    saved.archived = True
    ctx.db.commit()
    return {"archived": set_id}


def _set_dict(saved: SavedSet, path) -> dict:
    groups: list[dict] = []
    index: dict[int, dict] = {}
    for link in saved.links:
        bucket = index.get(link.item_id)
        if bucket is None:
            bucket = {"links": [], "role": link.role or ""}
            index[link.item_id] = bucket
            groups.append(bucket)
        bucket["links"].append(link)
        if link.role:
            bucket["role"] = link.role
    items = []
    needs_attention = False
    for bucket in groups:
        link = bucket["links"][0]
        item = link.item
        count = len(bucket["links"])
        if item is None or item.archived:
            needs_attention = True
            items.append(
                {
                    "item_id": link.item_id,
                    "name": "Missing item",
                    "role": bucket["role"],
                    "missing": True,
                    "set_quantity": count,
                }
            )
            continue
        active = [unit for unit in item.units if not unit.archived and unit.status not in {"archived", "damaged"}]
        if not active:
            needs_attention = True
        payload = item_dict(item, path)
        reserved_ids = {row.unit_id for row in bucket["links"] if row.unit_id}
        if reserved_ids:
            reserved_units = [unit for unit in payload["units"] if unit["id"] in reserved_ids]
            if reserved_units:
                payload["units"] = reserved_units
        payload["role"] = bucket["role"]
        payload["set_quantity"] = count
        payload["needs_attention"] = not active
        items.append(payload)
    return {
        "id": saved.id,
        "name": saved.name,
        "notes": saved.notes,
        "object_id": saved.object_id,
        "object_name": saved.household_object.name if saved.household_object else "",
        "needs_attention": needs_attention,
        "items": items,
        "created_at": saved.created_at.isoformat() if saved.created_at else None,
        "updated_at": saved.updated_at.isoformat() if saved.updated_at else None,
    }
