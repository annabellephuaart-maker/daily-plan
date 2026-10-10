"""Telegram HTML message builders."""

from html import escape

from .nutrition import ACTIVITY_LABELS, KCAL_PER_KG_FAT, DayStatus


def _n(x: float) -> str:
    return f"{round(x):,}"


def _mark(ok: bool) -> str:
    return "✅" if ok else "⚠️"


def meal_message(name: str, estimate) -> str:
    t = estimate.totals()
    lines = [f"🍽 <b>{escape(estimate.meal_name)}</b> — {escape(name)}"]
    for i in estimate.items:
        lines.append(
            f"• {escape(i.name)} ~{_n(i.grams)}g — <b>{_n(i.kcal)} kcal</b> "
            f"<i>P{_n(i.protein_g)} C{_n(i.carbs_g)} F{_n(i.fat_g)}</i>"
        )
    lines.append(
        f"<b>Meal: {_n(t['kcal'])} kcal</b> · P {_n(t['protein_g'])}g · "
        f"C {_n(t['carbs_g'])}g · F {_n(t['fat_g'])}g"
    )
    conf = f"Confidence: {estimate.confidence}"
    if estimate.notes:
        conf += f" — {escape(estimate.notes)}"
    lines.append(f"<i>{conf}</i>")
    return "\n".join(lines)


def day_status_block(profile, s: DayStatus, *, title: str | None = None) -> str:
    lines = []
    if title:
        lines.append(title)
    left = (
        f"{_n(s.remaining)} left" if s.remaining >= 0 else f"<b>{_n(-s.remaining)} over</b>"
    )
    ex = f" (incl. +{_n(s.exercise_kcal)} exercise)" if s.exercise_kcal else ""
    lines.append(
        f"{_mark(s.calories_ok)} Calories {_n(s.kcal)} / {_n(s.allowance)}{ex} — {left}"
    )
    lines.append(
        f"{_mark(s.protein_ok)} Protein {_n(s.protein_g)} / {profile['protein_g']}g (min)"
    )
    lines.append(f"{_mark(s.carbs_ok)} Carbs {_n(s.carbs_g)} / {profile['carbs_g']}g")
    lines.append(f"{_mark(s.fat_ok)} Fat {_n(s.fat_g)} / {profile['fat_g']}g")
    if profile["deficit"] > 0:
        lines.append(
            f"Deficit so far: {_n(s.actual_deficit)} kcal (goal {_n(profile['deficit'])})"
        )
    return "\n".join(lines)


def end_of_day_verdict(profile, s: DayStatus) -> str:
    if profile["deficit"] > 0:
        hit = s.actual_deficit >= profile["deficit"] * 0.9 and s.calories_ok
        deficit = f"deficit {_n(s.actual_deficit)} kcal {'✅' if hit else '❌'}"
    else:
        deficit = f"calories {'✅' if s.calories_ok else '❌'}"
    macros = "macros ✅" if (s.protein_ok and s.carbs_ok and s.fat_ok) else "macros ⚠️"
    return f"{deficit} · {macros}"


def profile_message(p) -> str:
    goal = {"lose": "Lose weight", "maintain": "Maintain", "gain": "Gain"}[p["goal"]]
    custom = " (custom)" if p["custom_targets"] else ""
    if p["deficit"] > 0:
        pace = p["deficit"] * 7 / KCAL_PER_KG_FAT
        plan = f"Deficit: {p['deficit']} kcal/day (≈ {pace:.2f} kg/week)"
    elif p["deficit"] < 0:
        plan = f"Surplus: {-p['deficit']} kcal/day"
    else:
        plan = "No deficit (maintenance)"
    return (
        f"👤 <b>{escape(p['name'])}</b>\n"
        f"{p['sex'].title()}, {p['age']}y, {p['height_cm']:g} cm, {p['weight_kg']:g} kg\n"
        f"Activity: {ACTIVITY_LABELS[p['activity']]}\n"
        f"Goal: {goal}\n"
        f"BMR {p['bmr']:,} · TDEE (maintenance) {p['tdee']:,} kcal\n"
        f"{plan}\n\n"
        f"🎯 <b>Daily targets{custom}</b>\n"
        f"Calories: {p['kcal_target']:,} kcal\n"
        f"Protein: {p['protein_g']} g · Carbs: {p['carbs_g']} g · Fat: {p['fat_g']} g"
    )
