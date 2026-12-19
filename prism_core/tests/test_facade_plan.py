import pytest

from prism_core.facade_plan import compile_plan
from prism_core.freecad_engine import checked_script


def small_facade():
    return {
        "width": 10, "depth": 2, "height": 6,
        "openings": [
            {"x": -2, "width": 1.4, "sill": .3, "spring": 3.2, "type": "niche"},
            {"x": 1, "width": 2.3, "sill": 0, "spring": 3.2, "type": "passage"},
        ],
        "columns": [{"x": -3.4, "radius": .23, "role": "GRANITE"}],
        "attic": {"width": 4, "height": 1.2, "crown_width": 2.4, "crown_rise": .9, "scrolls": True},
        "basin": {"radius_x": 2.4, "radius_y": 1.3, "height": .6,
                  "water_level": .42, "jets": [{"x": -.5, "width": .4, "height": 1.1}]},
    }


def test_facade_plan_compiles_to_geometry_only_data():
    source, plan = compile_plan(small_facade())
    assert checked_script(source) == source
    assert plan["openings"][1]["type"] == "passage"
    with pytest.raises(ValueError):
        checked_script("architectural_facade(dict())")
    with pytest.raises(ValueError):
        checked_script(source + "\narchitectural_facade({})")


def test_facade_plan_rejects_occluded_or_overlapping_openings():
    plan = small_facade()
    plan["columns"][0]["x"] = 1.0
    with pytest.raises(ValueError, match="solid|opening|pier"):
        compile_plan(plan)
    plan = small_facade()
    plan["openings"][1]["x"] = -1.0
    with pytest.raises(ValueError, match="intersect"):
        compile_plan(plan)


def test_facade_plan_preserves_depth_panels_and_decorated_spouts():
    plan = small_facade()
    niche, passage = plan["openings"]
    niche.update(niche_depth=1.2, panel="recess")
    passage["panel"] = "none"
    plan["basin"]["jets"][0]["spout"] = "shell"
    source, compiled = compile_plan(plan)
    assert checked_script(source) == source
    assert compiled["openings"][0]["niche_depth"] == 1.2
    assert compiled["openings"][0]["panel"] == "recess"
    assert compiled["basin"]["jets"][0]["spout"] == "shell"

    passage["panel"] = "recess"
    with pytest.raises(ValueError, match="back wall"):
        compile_plan(plan)
    passage["panel"] = "none"
    niche["niche_depth"] = 1.95
    with pytest.raises(ValueError, match="rear wall"):
        compile_plan(plan)


def test_facade_plan_converts_reference_crown_ratio_to_spring_height():
    plan = small_facade()
    opening = plan["openings"][0]
    del opening["spring"]
    opening["crown_ratio"] = .8
    source, compiled = compile_plan(plan)
    assert compiled["openings"][0]["spring"] == pytest.approx(4.1)
    assert checked_script(source) == source
