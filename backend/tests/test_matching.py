from types import SimpleNamespace

from app.services.matching import (
    _assign_bed_pillows,
    _bed_pillow_sizes,
    _home_scope,
    _include_saved_pieces,
    _keep_by_place,
    _place_rank,
    _room_then_rest,
    _scope_to_home,
    _sheet_fit,
    _usable_units,
    duvet_is_reserved,
    items_to_alter,
    reservation_applies,
    units_free_for_set,
    without_in_use_duvets,
    without_saved_units,
)


class _Unit:
    def __init__(self, status="available", archived=False):
        self.status = status
        self.archived = archived
        self.location_id = None


class _Category:
    name = "Pillowcases"
    slug = "pillowcase"


def _case(item_id, width, length, quantity=1, damaged=0):
    units = [_Unit() for _ in range(quantity)]
    units.extend(_Unit(status="damaged") for _ in range(damaged))
    return SimpleNamespace(
        id=item_id,
        name=f"Case {item_id}",
        width=width,
        length=length,
        height=None,
        diameter=None,
        attributes={},
        primary_color="white",
        material="cotton",
        pattern="plain",
        photos=[],
        category=_Category(),
        units=units,
    )


def _assign(sizes, cases):
    rejected = []
    plan = _assign_bed_pillows(sizes, cases, lambda _location: "", {}, rejected)
    return plan, rejected


def test_home_search_drops_textiles_stored_in_another_home():
    at_home = SimpleNamespace(archived=False, status="available", location_id=10)
    elsewhere = SimpleNamespace(archived=False, status="available", location_id=20)
    case = SimpleNamespace(id=1, category=SimpleNamespace(slug="pillowcase"), units=[at_home, elsewhere])
    duvet = SimpleNamespace(id=2, category=SimpleNamespace(slug="duvet"), units=[elsewhere])
    scoped = _scope_to_home([case, duvet], {10})
    assert [item.id for item in scoped] == [1]
    assert _usable_units(scoped[0]) == [at_home]
    assert _scope_to_home([case], set()) == []
    assert _scope_to_home([case], None) == [case]


def test_home_scope_names_all_homes_or_the_chosen_home():
    homes = [SimpleNamespace(id=4, name="Michel, Saint-Malo")]
    rooms = [SimpleNamespace(id=8, home_id=4)]
    locations = [SimpleNamespace(id=15, room_id=8), SimpleNamespace(id=16, room_id=9)]
    assert _home_scope(homes, rooms, locations, None) == (None, "all homes")
    location_ids, label = _home_scope(homes, rooms, locations, 4)
    assert location_ids == {15}
    assert label == "Michel, Saint-Malo"


def test_bed_pillow_sizes_come_from_the_bed_only():
    bed = SimpleNamespace(
        kind="bed",
        attributes={
            "pillows": [
                {"width": 60, "length": 60},
                {"width": 60, "length": 60},
                {"width": "", "length": 40},
                {"width": 60, "length": 40},
            ]
        },
    )
    assert _bed_pillow_sizes(bed) == [
        {"width": 60, "length": 60},
        {"width": 60, "length": 60},
        {"width": 60, "length": 40},
    ]
    mattress = SimpleNamespace(kind="mattress", attributes={"pillows": [{"width": 60, "length": 60}]})
    assert _bed_pillow_sizes(mattress) == []


def test_pillowcase_quantity_covers_one_pillow_per_unit():
    sizes = [
        {"width": 60, "length": 60},
        {"width": 60, "length": 60},
        {"width": 60, "length": 60},
        {"width": 60, "length": 40},
    ]
    first = _case(1, 60, 60, quantity=2)
    second = _case(2, 60, 60, quantity=1)
    close_but_not_exact = _case(4, 65, 65, quantity=1)
    too_small = _case(3, 40, 40, quantity=1)
    plan, rejected = _assign(sizes, [first, second, close_but_not_exact, too_small])

    assert [row["item_id"] for row in plan["rows"]] == [1, 1, 2]
    assert "Bed pillow 1: 60 × 60 cm." in plan["rows"][0]["technical"]["explanation"]
    assert "Bed pillow 3: 60 × 60 cm." in plan["rows"][2]["technical"]["explanation"]
    assert plan["missing"] == [
        {
            "category": "Pillowcase",
            "reason": "1 suitable pillowcase is still missing.",
            "required": "60 × 40 cm",
        }
    ]
    assert [row["item_id"] for row in rejected] == [3]
    assert rejected[0]["technical"]["explanation"] == "The pillowcase does not fit any pillow size on this bed."


def test_three_pillows_and_two_units_report_one_missing():
    sizes = [
        {"width": 60, "length": 60},
        {"width": 60, "length": 60},
        {"width": 60, "length": 60},
    ]
    plan, _rejected = _assign(sizes, [_case(1, 60, 60, quantity=1), _case(2, 60, 60, quantity=1)])
    assert [row["item_id"] for row in plan["rows"]] == [1, 2]
    assert plan["missing"] == [
        {
            "category": "Pillowcase",
            "reason": "1 suitable pillowcase is still missing.",
            "required": "60 × 60 cm",
        }
    ]


def test_same_missing_size_is_counted_together():
    sizes = [{"width": 60, "length": 60}, {"width": 60, "length": 60}]
    plan, rejected = _assign(sizes, [_case(1, 50, 50)])
    assert plan["rows"] == []
    assert plan["missing"] == [
        {
            "category": "Pillowcase",
            "reason": "2 suitable pillowcases are still missing.",
            "required": "60 × 60 cm",
        }
    ]
    assert [row["item_id"] for row in rejected] == [1]


def test_damaged_pillowcase_units_are_not_used():
    plan, _rejected = _assign([{"width": 60, "length": 60}], [_case(1, 60, 60, quantity=0, damaged=2)])
    assert plan["rows"] == []
    assert plan["missing"][0]["required"] == "60 × 60 cm"


def test_sheet_type_decides_fitted_or_flat_fit():
    fitted_in_flat_category = SimpleNamespace(
        attributes={"sheet_type": "fitted"},
        category=SimpleNamespace(slug="bed-sheet"),
    )
    top_sheet = SimpleNamespace(
        attributes={"sheet_type": "top"},
        category=SimpleNamespace(slug="bed-sheet"),
    )
    unmarked_fitted = SimpleNamespace(attributes={}, category=SimpleNamespace(slug="fitted-sheet"))
    assert _sheet_fit(fitted_in_flat_category) == "fitted"
    assert _sheet_fit(top_sheet) == "flat"
    assert _sheet_fit(unmarked_fitted) == "fitted"


def _located(item_id, location_id):
    unit = _Unit()
    unit.location_id = location_id
    return SimpleNamespace(id=item_id, units=[unit])


def test_place_rank_puts_the_room_before_the_home_and_other_homes():
    loc_room = {1: 10, 2: 11, 3: 20}
    room_home = {10: 1, 11: 1, 20: 2}
    assert _place_rank(_located(1, 1), loc_room, room_home, 10, 1) == 0
    assert _place_rank(_located(2, 2), loc_room, room_home, 10, 1) == 1
    assert _place_rank(_located(3, 3), loc_room, room_home, 10, 1) == 2
    both = SimpleNamespace(units=[_Unit(), _Unit()])
    both.units[0].location_id = 3
    both.units[1].location_id = 1
    assert _place_rank(both, loc_room, room_home, 10, 1) == 0
    assert _place_rank(_located(4, None), loc_room, room_home, 10, 1) == 2


def test_room_candidates_are_kept_ahead_of_other_places():
    rows = [
        {"place_rank": 2, "name": "other"},
        {"place_rank": 0, "name": "room"},
        {"place_rank": 1, "name": "home"},
    ]
    ordered = sorted(rows, key=lambda row: row["place_rank"])
    picked = _room_then_rest(ordered, rest=1, room_limit=6)
    assert [row["name"] for row in picked] == ["room", "home"]


def test_shown_combinations_list_the_room_before_other_places():
    room = {"items": [{"item_id": 1}], "place_rank": 0}
    home = {"items": [{"item_id": 2}], "place_rank": 1}
    other = {"items": [{"item_id": 3}], "place_rank": 2}
    shown = _keep_by_place([other, room, home])
    assert [row["place_rank"] for row in shown] == [0, 1, 2]


def test_protectors_stay_available_for_another_set_on_the_same_bed():
    for slug in ("mattress-protector", "pillow-protector"):
        assert reservation_applies(slug, 11, 11) is False
        assert reservation_applies(slug, 11, 6) is True
        assert reservation_applies(slug, 11, None) is True
    assert reservation_applies("fitted-sheet", 11, 11) is True
    assert reservation_applies(None, 11, 11) is True


def test_an_available_duvet_can_be_used_on_any_bed_and_an_in_use_duvet_stays_put():
    assert duvet_is_reserved("available", 11, 6) is False
    assert duvet_is_reserved("available", 11, 11) is False
    assert duvet_is_reserved("in_use", 11, 11) is False
    assert duvet_is_reserved("in_use", 11, 6) is True
    assert duvet_is_reserved("in_use", 11, None) is True
    duvet = _case(40, 220, 200, quantity=2)
    duvet.category = SimpleNamespace(name="Duvets", slug="duvet")
    duvet.units[0].id = 1
    duvet.units[0].status = "available"
    duvet.units[1].id = 2
    duvet.units[1].status = "in_use"
    kept, held = without_in_use_duvets([duvet], set())
    assert held is True
    assert [unit.id for unit in _usable_units(kept[0])] == [1]
    kept_here, held_here = without_in_use_duvets([duvet], {40})
    assert held_here is False
    assert [unit.id for unit in _usable_units(kept_here[0])] == [1, 2]


def test_a_saved_duvet_stays_in_the_shown_combinations():
    shown = [{"items": [{"item_id": 1}]}]
    saved = {"items": [{"item_id": 40}, {"item_id": 1}]}
    later = {"items": [{"item_id": 9}]}
    kept = _include_saved_pieces(shown, [shown[0], later, saved], {40})
    assert kept[-1]["items"][0]["item_id"] == 40
    assert _include_saved_pieces(shown, [shown[0], saved], set()) == shown
    assert _include_saved_pieces([saved], [saved], {40}) == [saved]


def test_units_saved_in_a_set_are_left_out_of_other_combinations():
    case = _case(1, 60, 60, quantity=3)
    for index, unit in enumerate(case.units, start=10):
        unit.id = index
    other = _case(2, 60, 60, quantity=1)
    other.units[0].id = 20
    kept, held = without_saved_units([case, other], {10, 11}, set())
    assert held is True
    assert [item.id for item in kept] == [1, 2]
    assert len(_usable_units(kept[0])) == 1
    plan, _rejected = _assign(
        [{"width": 60, "length": 60}, {"width": 60, "length": 60}, {"width": 60, "length": 60}],
        kept,
    )
    assert [row["item_id"] for row in plan["rows"]] == [1, 2]
    assert plan["missing"] == [
        {
            "category": "Pillowcase",
            "reason": "1 suitable pillowcase is still missing.",
            "required": "60 × 60 cm",
        }
    ]


def test_an_older_saved_link_keeps_the_whole_item_out():
    case = _case(1, 60, 60, quantity=2)
    kept, held = without_saved_units([case], set(), {1})
    assert kept == []
    assert held is True


def test_other_reservations_leave_this_item_available():
    case = _case(1, 60, 60, quantity=1)
    case.units[0].id = 5
    kept, held = without_saved_units([case], {9}, set())
    assert kept == [case]
    assert held is False


def test_a_saved_set_takes_the_closest_free_units_first():
    item = _case(1, 60, 60, quantity=2)
    item.units[0].id = 1
    item.units[0].location_id = 3
    item.units[1].id = 2
    item.units[1].location_id = 1
    free = units_free_for_set(item, set(), set(), lambda unit: 0 if unit.location_id == 1 else 2)
    assert [unit.id for unit in free] == [2, 1]
    assert free[:1][0].id == 2
    taken = units_free_for_set(item, {2}, set(), lambda unit: 0 if unit.location_id == 1 else 2)
    assert [unit.id for unit in taken] == [1]
    assert units_free_for_set(item, set(), {1}, lambda unit: 0) == []


def _textile(item_id, slug, width, length, name):
    attributes = {"sheet_type": "fitted"} if slug == "fitted-sheet" else {}
    if slug == "bed-sheet":
        attributes = {"sheet_type": "flat"}
    return SimpleNamespace(
        id=item_id,
        name=name,
        width=width,
        length=length,
        height=None,
        diameter=None,
        attributes=attributes,
        category=SimpleNamespace(slug=slug, name=slug),
    )


def _mattress(name, width, length, kind="mattress", archived=False):
    return SimpleNamespace(kind=kind, name=name, width=width, length=length, depth=20, archived=archived)


def test_sheet_that_fits_no_mattress_is_listed_for_alteration():
    small = _textile(1, "fitted-sheet", 90, 190, "Small grey fitted sheet")
    right = _textile(2, "fitted-sheet", 140, 190, "White fitted sheet")
    flat = _textile(3, "bed-sheet", 200, 260, "Ivory flat sheet")
    result = items_to_alter([small, right, flat], [_mattress("Main bed", 140, 190)], {})
    assert [row["item"].id for row in result["sheets"]] == [1]
    assert "Main bed" in result["sheets"][0]["reason"]
    assert result["mattress_count"] == 1
    assert result["covers"] == []


def test_duvet_cover_that_fits_no_duvet_is_listed_for_alteration():
    duvet = _textile(1, "duvet", 220, 200, "Winter duvet")
    exact = _textile(2, "duvet-cover", 220, 200, "Blue floral duvet cover")
    off = _textile(3, "duvet-cover", 160, 200, "Small cover")
    result = items_to_alter([duvet, exact, off], [], {})
    assert [row["item"].id for row in result["covers"]] == [3]
    assert "Winter duvet" in result["covers"][0]["reason"]
    assert result["duvet_count"] == 1
    assert result["sheets"] == []


def test_a_piece_that_fits_one_target_stays_off_the_list():
    sheet = _textile(1, "fitted-sheet", 90, 190, "Single sheet")
    cover = _textile(2, "duvet-cover", 160, 200, "Small cover")
    duvet = _textile(3, "duvet", 160, 200, "Single duvet")
    result = items_to_alter(
        [sheet, cover, duvet],
        [_mattress("Single", 90, 190), _mattress("Double", 140, 190, kind="bed")],
        {},
    )
    assert result["sheets"] == []
    assert result["covers"] == []
    assert result["mattress_count"] == 2


def test_missing_sizes_and_other_objects_are_not_treated_as_mismatches():
    unknown = _textile(1, "fitted-sheet", None, 190, "Unknown sheet")
    table = SimpleNamespace(kind="table", name="Dining table", width=90, length=160, depth=None, archived=False)
    archived = _mattress("Old mattress", 90, 190, archived=True)
    result = items_to_alter([unknown], [table, archived], {})
    assert result["sheets"] == []
    assert result["covers"] == []
    assert result["mattress_count"] == 0
    assert result["duvet_count"] == 0


def test_pillowcase_in_the_bed_room_is_chosen_before_one_elsewhere():
    near = _case(1, 60, 60)
    far = _case(2, 60, 60)

    def path(_location):
        return ""

    path.place_rank = lambda item: 0 if item.id == 1 else 2
    plan = _assign_bed_pillows([{"width": 60, "length": 60}], [far, near], path, {}, [])
    assert plan["rows"][0]["item_id"] == 1
    assert plan["rows"][0]["place_rank"] == 0
