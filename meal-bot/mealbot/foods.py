"""Built-in food table and a parser that turns typed meals into nutrition.

Everything here is offline: no API, no AI. Values are typical averages per serving
(raw ingredients from USDA-style tables, hawker dishes from Singapore HPB-style
per-plate figures). Use /addfood for anything missing or brand-specific.
"""

import difflib
import re
from dataclasses import asdict, dataclass

# aliases (| separated), serving grams, serving unit, kcal, protein, carbs, fat  (per serving)
BUILTIN_FOODS = [
    # --- staples ---
    ("white rice|rice|steamed rice", 200, "bowl", 260, 5.4, 56, 0.6),
    ("brown rice", 200, "bowl", 224, 5, 46, 1.8),
    ("white bread|bread|toast", 30, "slice", 80, 2.7, 15, 1),
    ("wholemeal bread|wholemeal toast|whole wheat bread|wholegrain bread", 35, "slice", 85, 4, 14, 1.2),
    ("oats|oatmeal|porridge oats|rolled oats", 40, "serving", 152, 5.3, 27, 2.7),
    ("pasta|spaghetti|penne", 200, "plate", 316, 11.6, 61, 1.8),
    ("egg noodles|noodles|mee", 200, "serving", 276, 9, 50, 4.2),
    ("bee hoon|rice noodles|vermicelli|kway teow|pho noodles", 200, "serving", 218, 3.6, 48, 0.4),
    ("potato|potatoes", 150, "medium", 130, 2.6, 30, 0.2),
    ("sweet potato", 150, "medium", 129, 2.4, 30, 0.2),
    ("tortilla|wrap", 60, "wrap", 180, 5, 30, 4.5),
    ("granola", 50, "serving", 230, 5, 32, 9),
    ("cereal|cornflakes", 30, "serving", 113, 2, 25, 0.3),
    ("naan", 90, "piece", 260, 8, 45, 5),
    ("chapati|roti", 40, "piece", 120, 3, 18, 3.7),
    ("bagel", 100, "bagel", 270, 10, 53, 1.5),
    ("croissant", 60, "piece", 245, 5, 27, 13),
    # --- protein ---
    ("chicken breast|chicken|grilled chicken", 120, "serving", 198, 37, 0, 4.3),
    ("chicken thigh", 120, "serving", 250, 31, 0, 13),
    ("egg|eggs|boiled egg|fried egg|scrambled egg|soft boiled egg", 50, "egg", 72, 6.3, 0.4, 4.8),
    ("egg white", 33, "egg white", 17, 3.6, 0.2, 0),
    ("salmon", 120, "fillet", 247, 26, 0, 14.4),
    ("tuna|canned tuna", 100, "can", 116, 26, 0, 0.8),
    ("white fish|fish|cod|dory|sea bass", 120, "fillet", 126, 27.6, 0, 1.1),
    ("prawn|prawns|shrimp", 100, "serving", 99, 24, 0.2, 0.3),
    ("steak|beef", 150, "steak", 330, 40, 0, 18),
    ("minced beef|ground beef", 100, "serving", 250, 26, 0, 15),
    ("pork|pork loin|pork chop", 120, "serving", 290, 32, 0, 17),
    ("pork belly", 100, "serving", 518, 9, 0, 53),
    ("tofu|firm tofu|taukwa", 100, "block", 144, 17, 3, 9),
    ("silken tofu|soft tofu", 100, "serving", 55, 5, 2, 3),
    ("tempeh", 100, "serving", 192, 20, 8, 11),
    ("greek yogurt|greek yoghurt", 170, "cup", 100, 17, 6, 0.7),
    ("yogurt|yoghurt", 150, "cup", 92, 5, 7, 5),
    ("milk|full cream milk|whole milk", 250, "glass", 155, 8, 12, 8),
    ("low fat milk|skim milk|skimmed milk|hilo milk", 250, "glass", 105, 8.5, 12.5, 2.5),
    ("oat milk", 250, "glass", 120, 1, 16, 5),
    ("soy milk|soya milk|soya bean milk", 250, "glass", 80, 7, 3, 4),
    ("whey|protein shake|whey protein|protein powder", 30, "scoop", 120, 24, 3, 1.5),
    ("cheese|cheddar", 20, "slice", 80, 5, 0.3, 6.6),
    ("sausage|hotdog", 50, "sausage", 150, 6, 2, 13),
    ("ham", 15, "slice", 22, 3, 0.2, 0.8),
    ("bacon", 10, "slice", 45, 3.5, 0, 3.5),
    ("luncheon meat|spam", 30, "slice", 95, 4, 1, 8.5),
    # --- fruit & veg ---
    ("banana", 120, "banana", 105, 1.3, 27, 0.4),
    ("apple", 180, "apple", 95, 0.5, 25, 0.3),
    ("orange", 150, "orange", 70, 1.4, 18, 0.2),
    ("grapes", 100, "serving", 69, 0.7, 18, 0.2),
    ("strawberries|strawberry", 100, "serving", 32, 0.7, 7.7, 0.3),
    ("blueberries|blueberry|berries", 100, "serving", 57, 0.7, 14.5, 0.3),
    ("mango", 200, "mango", 120, 1.6, 30, 0.8),
    ("watermelon", 200, "slice", 60, 1.2, 15, 0.3),
    ("papaya", 150, "serving", 65, 0.7, 16, 0.4),
    ("pear", 180, "pear", 100, 0.6, 27, 0.2),
    ("avocado", 200, "avocado", 320, 4, 17, 29),
    ("salad|green salad|mixed greens", 150, "bowl", 120, 2, 8, 9),
    ("vegetables|veg|veggies|mixed vegetables", 100, "serving", 25, 1.5, 4.5, 0.2),
    ("stir fried vegetables|fried vegetables|stir fry veg", 150, "serving", 120, 3, 8, 8),
    ("broccoli", 100, "serving", 35, 2.4, 7, 0.4),
    ("spinach", 100, "serving", 23, 3, 3.6, 0.3),
    ("kai lan|bok choy|chye sim|choy sum|leafy greens", 100, "serving", 20, 1.5, 3, 0.2),
    ("corn", 100, "cob", 96, 3.4, 21, 1.5),
    ("hummus", 30, "tbsp x2", 50, 2.4, 4.3, 2.9),
    # --- fats, snacks, sweets ---
    ("olive oil|oil", 14, "tbsp", 119, 0, 0, 13.5),
    ("butter", 10, "pat", 72, 0.1, 0, 8.1),
    ("peanut butter", 16, "tbsp", 94, 3.5, 3.5, 8),
    ("almonds", 28, "handful", 164, 6, 6, 14),
    ("nuts|mixed nuts|peanuts|cashews", 30, "handful", 180, 5, 6, 16),
    ("chocolate", 25, "serving", 135, 2, 15, 8),
    ("chips|crisps|potato chips", 30, "pack", 160, 2, 15, 10),
    ("cookie|biscuit", 15, "cookie", 70, 1, 10, 3),
    ("ice cream", 70, "scoop", 145, 2.5, 17, 7.5),
    ("cake", 80, "slice", 300, 4, 40, 14),
    ("protein bar", 60, "bar", 210, 20, 22, 7),
    ("sugar", 4, "tsp", 16, 0, 4, 0),
    ("honey", 21, "tbsp", 64, 0, 17, 0),
    ("curry puff", 70, "piece", 250, 5, 26, 14),
    # --- drinks ---
    ("coke|cola|soft drink|soda", 330, "can", 140, 0, 35, 0),
    ("coke zero|diet coke|pepsi max|zero sugar soda", 330, "can", 1, 0, 0, 0),
    ("orange juice|juice", 250, "glass", 112, 1.7, 26, 0.5),
    ("beer", 330, "can", 150, 1.6, 13, 0),
    ("wine|red wine|white wine", 150, "glass", 125, 0, 4, 0),
    ("kopi|kopi peng|kopi siew dai", 200, "cup", 110, 2, 18, 3),
    ("teh|teh peng|teh siew dai", 200, "cup", 110, 2, 18, 3),
    ("kopi c|kopi c peng", 200, "cup", 90, 2, 14, 2.5),
    ("teh c|teh c peng", 200, "cup", 90, 2, 14, 2.5),
    ("kopi o|kopi o peng", 200, "cup", 60, 0, 15, 0),
    ("teh o|teh o peng|teh o ice", 200, "cup", 60, 0, 15, 0),
    ("kopi c kosong", 200, "cup", 45, 2, 3, 2.5),
    ("teh c kosong", 200, "cup", 45, 2, 3, 2.5),
    ("kopi o kosong|black coffee|americano|coffee|long black|espresso", 200, "cup", 5, 0.3, 0, 0),
    ("teh o kosong|tea|green tea|chinese tea", 200, "cup", 2, 0, 0.5, 0),
    ("latte|flat white", 350, "cup", 190, 10, 15, 10),
    ("cappuccino", 250, "cup", 130, 7, 10, 7),
    ("bubble tea|boba|milk tea", 500, "cup", 300, 2, 55, 8),
    ("milo", 250, "cup", 180, 6, 27, 5),
    ("teh tarik", 250, "cup", 150, 3, 24, 4.5),
    # --- hawker & meals (per plate/bowl) ---
    ("chicken rice|steamed chicken rice|roast chicken rice|hainanese chicken rice", 380, "plate", 607, 25, 75, 23),
    ("nasi lemak", 350, "plate", 650, 20, 70, 32),
    ("char kway teow|char kuay teow|ckt", 380, "plate", 744, 23, 76, 38),
    ("laksa", 600, "bowl", 590, 23, 58, 30),
    ("hokkien mee|hokkien prawn mee", 400, "plate", 522, 18, 70, 19),
    ("fishball noodles|fishball noodle|fishball mee", 450, "bowl", 360, 18, 55, 6),
    ("wanton mee|wonton noodles|wanton noodles", 350, "plate", 410, 15, 58, 13),
    ("bak chor mee|minced meat noodles", 350, "bowl", 510, 26, 55, 20),
    ("fish soup", 500, "bowl", 250, 30, 8, 10),
    ("fish soup bee hoon|fish bee hoon|sliced fish bee hoon", 600, "bowl", 350, 28, 40, 8),
    ("yong tau foo|ytf", 500, "bowl", 450, 25, 50, 15),
    ("economic rice|cai fan|mixed rice|cai png", 450, "plate", 650, 25, 80, 25),
    ("mee goreng", 400, "plate", 660, 16, 80, 30),
    ("mee rebus", 550, "bowl", 570, 20, 82, 18),
    ("mee siam", 500, "plate", 520, 16, 75, 17),
    ("prata|roti prata|plain prata", 80, "piece", 210, 4, 25, 10),
    ("egg prata", 110, "piece", 280, 8, 26, 15),
    ("satay|chicken satay", 25, "stick", 45, 4, 1.5, 2.5),
    ("satay sauce|peanut sauce", 30, "serving", 90, 3, 6, 6),
    ("xiao long bao|dumpling|dumplings|gyoza", 25, "piece", 45, 2, 4, 2.3),
    ("siew mai|siu mai", 30, "piece", 55, 3, 3, 3.5),
    ("bao|char siew bao|pau", 80, "bun", 200, 7, 30, 6),
    ("kaya toast", 80, "set", 300, 5, 34, 15),
    ("popiah", 150, "roll", 190, 6, 30, 5),
    ("chee cheong fun|chee cheong fun", 250, "plate", 300, 6, 55, 6),
    ("carrot cake|chai tow kway|fried carrot cake", 300, "plate", 524, 12, 58, 28),
    ("duck rice", 400, "plate", 670, 30, 80, 25),
    ("char siew rice|char siu rice", 350, "plate", 605, 23, 91, 16),
    ("chicken briyani|briyani|biryani", 450, "plate", 800, 35, 95, 30),
    ("ban mian|mee hoon kway", 550, "bowl", 475, 22, 55, 17),
    ("fried rice|egg fried rice|nasi goreng", 350, "plate", 600, 16, 85, 22),
    ("sushi|nigiri", 35, "piece", 55, 3, 9, 0.5),
    ("maki|sushi roll", 180, "roll (6 pcs)", 250, 8, 45, 4),
    ("pizza", 110, "slice", 285, 12, 36, 10),
    ("burger|big mac", 220, "burger", 550, 25, 46, 30),
    ("cheeseburger", 120, "burger", 300, 15, 33, 13),
    ("chicken burger|mcspicy|mcchicken", 200, "burger", 480, 22, 46, 23),
    ("fries|french fries", 117, "medium", 365, 4, 48, 17),
    ("fried chicken", 130, "piece", 360, 28, 12, 22),
    ("sandwich", 200, "sandwich", 350, 20, 40, 12),
    ("ramen", 600, "bowl", 600, 25, 75, 22),
    ("pho", 600, "bowl", 450, 30, 55, 10),
    ("curry chicken|chicken curry", 250, "bowl", 450, 30, 10, 32),
    ("steamed fish", 150, "serving", 180, 30, 2, 6),
    ("soup|clear soup", 250, "bowl", 60, 4, 5, 2),
    ("dal|dhal", 200, "bowl", 230, 12, 30, 7),
]

NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "half": 0.5, "quarter": 0.25, "1/2": 0.5, "1/4": 0.25, "3/4": 0.75,
}
UNIT_WORDS = {
    "bowl", "plate", "piece", "pc", "pcs", "slice", "cup", "glass", "can", "scoop", "stick",
    "serving", "portion", "handful", "x", "tbsp", "tsp", "tablespoon", "teaspoon",
}
SPOON_GRAMS = {"tbsp": 15, "tablespoon": 15, "tsp": 5, "teaspoon": 5}
FILLER_WORDS = {"of", "was", "were", "is", "only", "about", "around", "approx", "actually",
                "like", "maybe", "ish", "i", "had", "some"}
REMOVE_PREFIXES = ("no ", "without ", "remove ", "minus ", "delete ", "skip ")
IGNORE_PREFIXES = ("less ", "little ", "light ", "lite ", "siew dai", "kosong")
EXTRA_PREFIXES = ("extra ", "add ", "plus ", "more ")

_NUM = r"(\d+(?:\.\d+)?)"
_KCAL_RE = re.compile(_NUM + r"\s*(?:kcal|cals?|calories)\b")
_MACRO_RES = {
    "protein_g": re.compile(_NUM + r"\s*g?\s*(?:p|protein|prot)\b"),
    "carbs_g": re.compile(_NUM + r"\s*g?\s*(?:c|carbs?|carbohydrates?)\b"),
    "fat_g": re.compile(_NUM + r"\s*g?\s*(?:f|fats?)\b"),
}
_MASS_RE = re.compile(_NUM + r"\s*(kg|g|gm|grams?|ml|l)\b")
_LEADING_COUNT_RE = re.compile(r"^(\d/\d|\d+(?:\.\d+)?)\s*(?:x\b|×)?\s*")
_TRAILING_COUNT_RE = re.compile(r"\s*(?:x|×)\s*(\d+(?:\.\d+)?)$")


@dataclass
class Food:
    key: str  # canonical name
    aliases: list[str]
    serving_g: float
    unit: str
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


@dataclass
class Item:
    name: str
    key: str
    qty: str  # human label: "150g", "2 egg", "1 plate"
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ParsedMeal:
    items: list[Item]
    unknown: list[str]
    removals: list[str]  # food keys the user wants removed (corrections)


def normalize(text: str) -> str:
    text = text.lower().replace("-", " ").replace("’", "'")
    text = re.sub(r"[^\w\s./]", " ", text)
    words = []
    for w in text.split():
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]  # crude singular: eggs -> egg, prawns -> prawn
        words.append(w)
    return " ".join(words)


def total(items: list[Item]) -> dict:
    return {
        k: round(sum(getattr(i, k) for i in items), 1)
        for k in ("kcal", "protein_g", "carbs_g", "fat_g")
    }


class FoodIndex:
    def __init__(self, custom_foods: list[Food] = ()):
        self.foods: dict[str, Food] = {}
        self.alias_to_key: dict[str, str] = {}
        for aliases, serving_g, unit, kcal, p, c, f in BUILTIN_FOODS:
            names = aliases.split("|")
            self.add(Food(names[0], names, serving_g, unit, kcal, p, c, f))
        for food in custom_foods:
            self.add(food)

    def add(self, food: Food) -> None:
        self.foods[food.key] = food
        for a in food.aliases:
            self.alias_to_key[normalize(a)] = food.key  # later (custom) entries win

    def match(self, text: str) -> Food | None:
        t = normalize(text)
        if not t:
            return None
        if t in self.alias_to_key:
            return self.foods[self.alias_to_key[t]]
        # near-exact typo of a whole name ("chiken rice") beats a partial match ("rice")
        close = difflib.get_close_matches(t, self.alias_to_key.keys(), n=1, cutoff=0.85)
        if close:
            return self.foods[self.alias_to_key[close[0]]]
        # longest alias that appears as whole words inside the text
        padded = f" {t} "
        best = max(
            (a for a in self.alias_to_key if f" {a} " in padded), key=len, default=None
        )
        if best:
            return self.foods[self.alias_to_key[best]]
        return None

    def search(self, text: str, limit: int = 8) -> list[Food]:
        t = normalize(text)
        hits = [k for a, k in self.alias_to_key.items() if t in a]
        hits += [
            self.alias_to_key[a]
            for a in difflib.get_close_matches(t, self.alias_to_key.keys(), n=limit, cutoff=0.6)
        ]
        return [self.foods[k] for k in dict.fromkeys(hits)][:limit]

    # ------------------------------------------------------------------
    def parse(self, text: str) -> ParsedMeal:
        items, unknown, removals = [], [], []
        for part in split_items(text):
            low = part.lower().strip()
            if low.startswith(IGNORE_PREFIXES):
                continue  # "less sugar", "little oil": modifiers we can't quantify
            if low.startswith(EXTRA_PREFIXES):
                part = low.split(" ", 1)[1]
            if low.startswith(REMOVE_PREFIXES):
                food = self.match(low.split(" ", 1)[1])
                if food:
                    removals.append(food.key)
                continue  # "no cucumber" for something we never counted: nothing to do
            item = self.parse_item(part)
            if item:
                items.append(item)
            else:
                unknown.append(part)
        return ParsedMeal(items, unknown, removals)

    def parse_item(self, part: str) -> Item | None:
        text = part.lower().strip()

        # 1. Explicit numbers: "protein bar 200kcal 20p 22c 7f"
        kcal_m = _KCAL_RE.search(text)
        if kcal_m:
            macros = {}
            rest = _KCAL_RE.sub(" ", text)
            for k, rx in _MACRO_RES.items():
                m = rx.search(rest)
                macros[k] = float(m.group(1)) if m else 0.0
                rest = rx.sub(" ", rest)
            name = _clean_name(_MASS_RE.sub(" ", rest), keep_units=True) or "custom item"
            known_key = self.alias_to_key.get(normalize(name))
            known = self.foods[known_key] if known_key else None
            # "chicken rice 550kcal" overrides the built-in chicken rice line
            key = known.key if known else f"custom:{normalize(name)}"
            return Item(
                name=(known.key if known else name).capitalize(), key=key, qty="as entered",
                grams=0, kcal=float(kcal_m.group(1)), **macros,
            )

        # 2. Quantity
        grams, count, qty = None, None, None
        mass = _MASS_RE.search(text)
        if mass:
            v, unit = float(mass.group(1)), mass.group(2)
            grams = v * 1000 if unit in ("kg", "l") else v
            qty = f"{grams:g}{'ml' if unit in ('ml', 'l') else 'g'}"
            text = _MASS_RE.sub(" ", text)
        else:
            m = _LEADING_COUNT_RE.match(text) or _TRAILING_COUNT_RE.search(text)
            if m:
                raw = m.group(1)
                count = NUMBER_WORDS.get(raw) or float(eval_fraction(raw))
                text = (text[: m.start()] + " " + text[m.end():]).strip()
            else:
                first = text.split(" ", 1)
                if first[0] in NUMBER_WORDS and len(first) > 1:
                    count = NUMBER_WORDS[first[0]]
                    text = first[1]

        spoon = None
        words = text.split()
        if words and words[0] in SPOON_GRAMS:
            spoon = SPOON_GRAMS[words[0]]

        food = self.match(_clean_name(text))
        if not food:
            return None

        if grams is not None and food.serving_g:
            factor = grams / food.serving_g
        else:
            count = count or 1
            if spoon and food.serving_g and words[0] != food.unit:
                grams = count * spoon
                factor = grams / food.serving_g
                qty = f"{count:g} {words[0]}"
            else:
                factor = count
                grams = count * food.serving_g
                unit = food.unit
                if count > 1 and unit.isalpha() and not unit.endswith("s"):
                    unit += "es" if unit.endswith(("ch", "sh")) else "s"
                qty = f"{count:g} {unit}"
        return Item(
            name=food.key.capitalize(), key=food.key, qty=qty, grams=round(grams),
            kcal=round(food.kcal * factor, 1),
            protein_g=round(food.protein_g * factor, 1),
            carbs_g=round(food.carbs_g * factor, 1),
            fat_g=round(food.fat_g * factor, 1),
        )


def eval_fraction(raw: str) -> float:
    if "/" in raw:
        a, b = raw.split("/")
        return float(a) / float(b)
    return float(raw)


def _clean_name(text: str, keep_units: bool = False) -> str:
    words = [w for w in re.split(r"\s+", text.strip(" ,.~")) if w]
    words = [
        w for w in words
        if w not in FILLER_WORDS and (keep_units or normalize(w) not in UNIT_WORDS)
    ]
    return " ".join(words).strip()


def split_items(text: str) -> list[str]:
    parts = re.split(r",|;|\n|\+|&|\band\b|\bwith\b", text, flags=re.IGNORECASE)
    return [p.strip() for p in parts if p and p.strip()]


def merge_correction(items: list[Item], parsed: ParsedMeal) -> list[Item]:
    """Apply a correction: same food replaces the old line, new foods are added."""
    by_key = {i.key: i for i in items}
    for key in parsed.removals:
        by_key.pop(key, None)
    for item in parsed.items:
        by_key[item.key] = item
    return list(by_key.values())


def meal_name(items: list[Item]) -> str:
    names = [i.name for i in items]
    return ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
