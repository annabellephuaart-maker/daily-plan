"""Calorie / macro target maths. Pure functions, no I/O."""

from dataclasses import dataclass

ACTIVITY_FACTORS = {
    "sedentary": 1.2,  # desk job, little exercise
    "light": 1.375,  # light exercise 1-3 days/week
    "moderate": 1.55,  # exercise 3-5 days/week
    "active": 1.725,  # hard exercise 6-7 days/week
    "very_active": 1.9,  # physical job + training
}

ACTIVITY_LABELS = {
    "sedentary": "Sedentary (desk job)",
    "light": "Light (1-3x/week)",
    "moderate": "Moderate (3-5x/week)",
    "active": "Active (6-7x/week)",
    "very_active": "Very active (physical job)",
}

# Never suggest eating below these, whatever deficit is asked for.
MIN_KCAL = {"female": 1200, "male": 1500}

KCAL_PER_KG_FAT = 7700

PROTEIN_HIT_RATIO = 0.9  # protein counts as met at >= 90% of target
OVER_RATIO = 1.1  # carbs/fat count as OK up to 110% of target


@dataclass
class Targets:
    bmr: int
    tdee: int
    kcal: int
    protein_g: int
    carbs_g: int
    fat_g: int


def bmr_mifflin(sex: str, weight_kg: float, height_cm: float, age: int) -> float:
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    return base + 5 if sex == "male" else base - 161


def compute_targets(
    sex: str,
    age: int,
    height_cm: float,
    weight_kg: float,
    activity: str,
    deficit: int,
    protein_per_kg: float = 1.8,
    fat_pct: float = 0.25,
) -> Targets:
    """deficit > 0 means eat below TDEE (cut), < 0 means surplus (bulk)."""
    bmr = bmr_mifflin(sex, weight_kg, height_cm, age)
    tdee = bmr * ACTIVITY_FACTORS[activity]
    kcal = max(tdee - deficit, MIN_KCAL.get(sex, 1200))
    protein = protein_per_kg * weight_kg
    fat = kcal * fat_pct / 9
    carbs = max((kcal - protein * 4 - fat * 9) / 4, 0)
    return Targets(
        bmr=round(bmr),
        tdee=round(tdee),
        kcal=round(kcal),
        protein_g=round(protein),
        carbs_g=round(carbs),
        fat_g=round(fat),
    )


@dataclass
class DayStatus:
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    exercise_kcal: float
    allowance: float  # target + exercise
    remaining: float  # allowance - eaten (negative = over)
    actual_deficit: float  # tdee + exercise - eaten
    calories_ok: bool
    protein_ok: bool
    carbs_ok: bool
    fat_ok: bool

    @property
    def all_ok(self) -> bool:
        return self.calories_ok and self.protein_ok and self.carbs_ok and self.fat_ok


def evaluate_day(totals: dict, profile, exercise_kcal: float = 0) -> DayStatus:
    """totals: dict with kcal/protein_g/carbs_g/fat_g. profile: row with targets + tdee."""
    kcal = totals.get("kcal") or 0
    p = totals.get("protein_g") or 0
    c = totals.get("carbs_g") or 0
    f = totals.get("fat_g") or 0
    allowance = profile["kcal_target"] + exercise_kcal
    return DayStatus(
        kcal=kcal,
        protein_g=p,
        carbs_g=c,
        fat_g=f,
        exercise_kcal=exercise_kcal,
        allowance=allowance,
        remaining=allowance - kcal,
        actual_deficit=profile["tdee"] + exercise_kcal - kcal,
        calories_ok=kcal <= allowance,
        protein_ok=p >= profile["protein_g"] * PROTEIN_HIT_RATIO,
        carbs_ok=c <= profile["carbs_g"] * OVER_RATIO,
        fat_ok=f <= profile["fat_g"] * OVER_RATIO,
    )
