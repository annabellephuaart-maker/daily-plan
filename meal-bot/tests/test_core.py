from datetime import date

import pytest

from mealbot.db import DB
from mealbot.foods import FoodIndex, Item, merge_correction
from mealbot.formatting import day_status_block, meal_message, profile_message
from mealbot.nutrition import bmr_mifflin, compute_targets, evaluate_day


def test_bmr_mifflin():
    # 30y female, 60 kg, 165 cm: 600 + 1031.25 - 150 - 161
    assert bmr_mifflin("female", 60, 165, 30) == pytest.approx(1320.25)
    assert bmr_mifflin("male", 80, 180, 30) == pytest.approx(1780)


def test_targets_macros_add_up():
    t = compute_targets("female", 30, 165, 60, "light", 500)
    assert t.tdee == round(1320.25 * 1.375)
    assert t.kcal == t.tdee - 500
    assert t.protein_g == 108
    assert abs(t.protein_g * 4 + t.carbs_g * 4 + t.fat_g * 9 - t.kcal) < 10


def test_targets_floor():
    t = compute_targets("female", 60, 150, 45, "sedentary", 1000)
    assert t.kcal == 1200


def _items(kcal=600):
    return [
        Item("Chicken", "chicken breast", "150g", 150, kcal / 2, 35, 0, 15),
        Item("Rice <white>", "white rice", "1 bowl", 200, kcal / 2, 5, 80, 1),
    ]


@pytest.fixture
def db(tmp_path):
    d = DB(str(tmp_path / "t.db"))
    t = compute_targets("female", 30, 165, 60, "light", 500)
    d.upsert_profile(
        1, name="Anna", sex="female", age=30, height_cm=165, weight_kg=60, activity="light",
        goal="lose", deficit=500, bmr=t.bmr, tdee=t.tdee, kcal_target=t.kcal,
        protein_g=t.protein_g, carbs_g=t.carbs_g, fat_g=t.fat_g, custom_targets=0,
    )
    return d


def test_meal_flow(db):
    day = date(2026, 10, 10)
    mid = db.add_meal(user_id=1, chat_id=-100, day=day, user_text="chicken rice",
                      photo_file_id="abc", items=_items())
    db.set_meal_message(mid, 42)
    assert db.meal_by_message(-100, 42)["id"] == mid
    db.add_meal(user_id=1, chat_id=-100, day=day, user_text=None, photo_file_id=None,
                items=_items(400))
    totals = db.day_totals(1, day)
    assert totals["kcal"] == 1000 and totals["n"] == 2

    db.update_meal_items(mid, _items(800), "chicken rice | more rice")
    assert db.meal_items(db.meal_by_message(-100, 42))[0].key == "chicken breast"
    assert db.day_totals(1, day)["kcal"] == 1200

    assert db.delete_last_meal(1, day)["kcal"] == 400
    assert db.day_totals(1, day)["n"] == 1


def test_evaluate_day_and_format(db):
    p = db.get_profile(1)
    s = evaluate_day({"kcal": p["kcal_target"] - 100, "protein_g": p["protein_g"],
                      "carbs_g": 50, "fat_g": 30}, p, exercise_kcal=200)
    assert s.calories_ok and s.protein_ok and s.carbs_ok and s.fat_ok
    assert s.remaining == 300
    assert s.actual_deficit == 500 + 100 + 200

    over = evaluate_day({"kcal": p["kcal_target"] + 50, "protein_g": 10,
                         "carbs_g": 0, "fat_g": 0}, p)
    assert not over.calories_ok and not over.protein_ok
    assert "50 over" in day_status_block(p, over)

    msg = meal_message("Anna", _items(), ["mystery"])
    assert "Rice &lt;white&gt;" in msg and "600 kcal" in msg and "mystery" in msg
    assert "Daily targets" in profile_message(p)


def test_group_membership(db):
    db.add_chat_member(-100, 1)
    db.add_chat_member(555, 1)  # private chat
    assert db.group_chats() == [-100]
    assert [p["name"] for p in db.chat_profiles(-100)] == ["Anna"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("chicken rice, kopi-c", [("chicken rice", 607), ("kopi c", 90)]),
        ("chiken rice", [("chicken rice", 607)]),
        ("2 eggs and 2 slices wholemeal toast", [("egg", 144), ("wholemeal bread", 170)]),
        ("1 tsp sugar", [("sugar", 16)]),
        ("oats 50g, 1 banana, 200ml oat milk", [("oats", 190), ("banana", 105), ("oat milk", 96)]),
        ("half avocado", [("avocado", 160)]),
        ("1/2 bowl rice", [("white rice", 130)]),
        ("3x satay", [("satay", 135)]),
        ("1 tbsp peanut butter", [("peanut butter", 94)]),
        ("teh o kosong", [("teh o kosong", 2)]),
        ("chicken rice with extra egg, less oil", [("chicken rice", 607), ("egg", 72)]),
        ("grilled salmon 150g", [("salmon", 308.8)]),
    ],
)
def test_parse(text, expected):
    parsed = FoodIndex().parse(text)
    assert not parsed.unknown
    assert [(i.key, round(i.kcal, 1)) for i in parsed.items] == expected


def test_parse_explicit_numbers_and_unknown():
    fi = FoodIndex()
    p = fi.parse("granola bar 180kcal 3p 25c 7f, mystery thing")
    (bar,) = p.items
    assert (bar.name, bar.kcal, bar.protein_g, bar.carbs_g, bar.fat_g) == (
        "Granola bar", 180, 3, 25, 7)
    assert p.unknown == ["mystery thing"]
    # a known food with explicit kcal overrides that food
    assert fi.parse("chicken rice 550kcal").items[0].key == "chicken rice"


def test_correction_merge():
    fi = FoodIndex()
    items = fi.parse("chicken rice, egg, kopi").items
    fixed = merge_correction(items, fi.parse("2 eggs, no kopi, add teh o"))
    assert [(i.key, i.kcal) for i in fixed] == [("chicken rice", 607), ("egg", 144), ("teh o", 60)]


def test_custom_food_persisted(db):
    from mealbot.foods import Food
    db.add_custom_food(Food("granola", ["granola"], 100, "100g", 450, 10, 60, 18), added_by=1)
    fi = FoodIndex(db.custom_foods())
    (item,) = fi.parse("granola 40g").items
    assert item.kcal == 180 and item.carbs_g == 24
