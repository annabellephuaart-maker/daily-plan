"""Estimate calories and macros from a meal photo and/or description using Claude."""

import base64
import json
import logging
from dataclasses import dataclass, field

import anthropic

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are an experienced dietitian who estimates the nutrition of meals from photos and short \
descriptions sent to a calorie-tracking chat.

How to estimate:
- Identify every food and drink visible. Split mixed plates into components (e.g. rice, \
protein, vegetables, sauce) so the user can see where the calories come from.
- If the user gives weights (e.g. "150g chicken") or counts, treat those as exact and use them.
- If the user names the dish or restaurant, use that to pin down the recipe and portion.
- Otherwise estimate portion size from visual cues (plate/bowl size, utensils, hands, \
packaging) and the portion typical for that cuisine and setting.
- Account for hidden calories: cooking oil, butter, sauces, dressings, gravy, sugar in drinks.
- When unsure between two sizes, pick the middle; don't systematically under-estimate.
- Give grams as your best estimate of the cooked/as-served weight.

Set confidence to "high" when weights were given or the item is a packaged/standard product, \
"medium" for a clear photo of a common dish, and "low" when the photo is unclear or the dish \
is ambiguous. Use notes for one short sentence on the main assumption (e.g. "Assumed a \
standard hawker portion; tell me if you had extra rice"). Keep notes empty if nothing to add.

If the image contains no food or drink, set is_food to false and leave items empty."""

ESTIMATE_SCHEMA = {
    "type": "object",
    "properties": {
        "is_food": {"type": "boolean"},
        "meal_name": {"type": "string", "description": "Short name for the whole meal"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "grams": {"type": "number"},
                    "kcal": {"type": "number"},
                    "protein_g": {"type": "number"},
                    "carbs_g": {"type": "number"},
                    "fat_g": {"type": "number"},
                },
                "required": ["name", "grams", "kcal", "protein_g", "carbs_g", "fat_g"],
                "additionalProperties": False,
            },
        },
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "notes": {"type": "string"},
    },
    "required": ["is_food", "meal_name", "items", "confidence", "notes"],
    "additionalProperties": False,
}


@dataclass
class Item:
    name: str
    grams: float
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float


@dataclass
class Estimate:
    is_food: bool
    meal_name: str
    items: list[Item] = field(default_factory=list)
    confidence: str = "medium"
    notes: str = ""

    def totals(self) -> dict:
        return {
            k: round(sum(getattr(i, k) for i in self.items), 1)
            for k in ("kcal", "protein_g", "carbs_g", "fat_g")
        }

    def to_json(self) -> str:
        return json.dumps(
            {
                "meal_name": self.meal_name,
                "items": [i.__dict__ for i in self.items],
                "confidence": self.confidence,
                "notes": self.notes,
            }
        )

    @classmethod
    def from_dict(cls, d: dict) -> "Estimate":
        return cls(
            is_food=d.get("is_food", True),
            meal_name=d.get("meal_name") or "Meal",
            items=[Item(**i) for i in d.get("items", [])],
            confidence=d.get("confidence", "medium"),
            notes=d.get("notes", ""),
        )


class EstimationError(Exception):
    pass


class Estimator:
    def __init__(self, model: str):
        self.client = anthropic.AsyncAnthropic()
        self.model = model

    async def estimate(
        self,
        *,
        image: bytes | None = None,
        media_type: str = "image/jpeg",
        text: str | None = None,
        previous: Estimate | None = None,
    ) -> Estimate:
        content: list[dict] = []
        if image:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": media_type,
                        "data": base64.standard_b64encode(image).decode(),
                    },
                }
            )

        if previous:
            prompt = (
                f"Your previous estimate for this meal was:\n{previous.to_json()}\n\n"
                f"The user corrected it: \"{text}\"\n\n"
                "Re-estimate the whole meal applying the correction. Keep items the user "
                "didn't mention unless the correction implies otherwise."
            )
        elif text:
            prompt = f"The user's description of this meal: \"{text}\"\n\nEstimate its nutrition."
        else:
            prompt = "No description given. Estimate this meal's nutrition from the photo."
        content.append({"type": "text", "text": prompt})

        try:
            response = await self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": content}],
                thinking={"type": "adaptive"},
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": ESTIMATE_SCHEMA},
                },
                # If a safety classifier declines, let the API retry on a recommended model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.RateLimitError as e:
            raise EstimationError("Claude is rate-limited right now, try again in a minute.") from e
        except anthropic.APIStatusError as e:
            log.exception("Claude API error")
            raise EstimationError(f"Claude API error ({e.status_code}).") from e
        except anthropic.APIConnectionError as e:
            raise EstimationError("Couldn't reach Claude, try again shortly.") from e

        if response.stop_reason == "refusal":
            raise EstimationError("Claude declined to estimate this one.")
        if response.stop_reason == "max_tokens":
            raise EstimationError("Estimate got cut off, please try again.")

        raw = next((b.text for b in response.content if b.type == "text"), None)
        if not raw:
            raise EstimationError("Got an empty estimate back.")
        try:
            return Estimate.from_dict(json.loads(raw))
        except (json.JSONDecodeError, TypeError) as e:
            log.error("Bad estimate JSON: %s", raw)
            raise EstimationError("Couldn't read the estimate, please try again.") from e
