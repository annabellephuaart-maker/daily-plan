# Meal tracker Telegram bot 🍽

A free Telegram bot for two people sharing a group chat. Each of you sets up a profile
with your goal and macro targets, then types what you ate. The bot works out calories
and macros from a built-in food list and tracks each person's calories, deficit and
macros for the day.

**No AI, no API keys, no cost.** All you need is a Telegram bot token, which is free.

> **Easiest way to run it: [`apps-script/`](apps-script/SETUP.md).** That version runs free
> on Google Apps Script, inside a Google Sheet, so it's always on and nothing runs on your
> computer. Follow [apps-script/SETUP.md](apps-script/SETUP.md). The Python version
> described below works the same way, but it needs a computer or server that stays on.

## What it does

- **Profiles**: `/setup` asks for sex, age, height, weight, activity level and goal
  (lose / maintain / gain + deficit size). It works out:
  - BMR (Mifflin-St Jeor) and TDEE (maintenance calories)
  - Calorie target = TDEE − deficit. It never goes below 1200 kcal (women) or 1500 kcal (men).
  - Protein 1.8 g/kg bodyweight, fat 25% of calories, carbs make up the rest.
  - To set your own numbers, use `/macros 1600 120 150 50` (kcal, protein, carbs, fat).
- **Logging**: type what you ate. Use `/log ...`, or start a message with `+`. In a
  private chat with the bot, just type.

  ```
  + chicken rice, kopi c
  + 2 eggs, 2 slices wholemeal toast, kopi o kosong
  + oats 50g, 1 banana, 200ml oat milk
  + salmon 150g with brown rice 1 bowl and broccoli
  + protein bar 200kcal 20p 22c 7f        ← your own numbers
  ```

  - **Amounts**:
    - Grams or ml (`150g`, `200ml`) are used exactly.
    - Counts (`2 eggs`, `3x satay`, `half avocado`, `1/2 bowl rice`) multiply the
      standard serving.
    - With no amount, one standard serving is assumed: a plate, a bowl, a cup, etc.
  - **The reply** is the breakdown plus how your day is going:

    ```
    🍽 Chicken rice, Egg, Kopi c — Anna
    • Chicken rice (1 plate) — 607 kcal P25 C75 F23
    • Egg (1 egg) — 72 kcal P6 C0 F5
    • Kopi c (1 cup) — 90 kcal P2 C14 F2
    Meal: 769 kcal · P 33g · C 89g · F 30g

    Today
    ✅ Calories 769 / 1,322 — 553 left
    ⚠️ Protein 33 / 109g (min)
    ✅ Carbs 89 / 139g
    ✅ Fat 30 / 37g
    ```
- **Photos**: send a photo with the food written in the caption. If you send a photo
  with no caption, the bot asks what's in it; reply with the food.
- **Corrections**: reply to a meal with `rice 150g`, `2 eggs`, `no kopi` or `add teh o`.
  Only the lines you mention change. Only the person who logged a meal can change it.
- **Missing foods**: anything the bot doesn't recognise is listed as "not counted".
  You can fix that in two ways:
  - Reply with the calories, e.g. `kueh lapis 250kcal`.
  - Save it for next time with `/addfood`. Saved foods work for both of you.
  - `/food rice` shows what the bot already knows.
- **How the ticks work**:
  - Calories ✅ when you've eaten no more than your target plus any logged exercise.
  - Protein ✅ at 90% or more of target (it's treated as a minimum).
  - Carbs and fat ✅ up to 110% of target.
  - Deficit = TDEE + exercise − what you ate.
- **Group summary**: every night at `DAILY_SUMMARY_TIME`, the bot posts both people's
  day to the group, including whether the deficit and macros were hit.

### Commands

| Command | What it does |
|---|---|
| `/setup` | Create or redo your profile |
| `/profile` | Show your profile and targets |
| `/macros 1600 120 150 50` | Custom kcal / protein / carbs / fat (`/macros reset` to undo) |
| `/weight 62.5` | Log your weight (calculated targets update automatically) |
| `/log chicken rice` or `+ chicken rice` | Log a meal (also `/l`) |
| *reply to a meal* | Correct it |
| `/undo` | Delete your most recent meal today |
| `/food kopi` | Look up foods the bot knows |
| `/addfood ...` | Save a new food (see below) |
| `/exercise 300 run` | Add calories burned, which raises today's allowance |
| `/today` | Today's totals for everyone in the chat |
| `/week` | Last 7 days per person, plus the total deficit (≈ kg of fat) |
| `/whoami` | Show your Telegram user ID |

### Adding foods

```
/addfood mcspicy 529 26 46 26          per item: kcal protein carbs fat
/addfood granola 100g 450 10 60 18     per 100g, so "granola 40g" scales correctly
/addfood kueh lapis 150                calories only
```

Nutrition labels and the HPB Energy & Nutrient Composition database (search "HPB ENC")
are good places to find the numbers.

## Setup

### 1. Create the bot

1. In Telegram, message **@BotFather** → `/newbot` and copy the token.
2. Still in BotFather: `/setprivacy` → choose your bot → **Disable**.
   By default bots in groups only see commands, so `+ ...` messages and photos wouldn't
   reach the bot. If you'd rather leave privacy on, use `/log` and replies to the bot;
   both of those still work.

### 2. Run it

Requires Python 3.11+.

```bash
cd meal-bot
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then fill in TELEGRAM_BOT_TOKEN
python -m mealbot
```

Or with Docker:

```bash
docker build -t meal-bot .
docker run -d --name meal-bot --env-file .env -v $(pwd)/data:/data -e DB_PATH=/data/mealbot.db meal-bot
```

The bot uses long polling, so it doesn't need a public URL. It needs a machine that stays
on: an old laptop, a Raspberry Pi, or a free or cheap cloud machine. Keep the SQLite file
on persistent storage.

### 3. Start using it

1. Create a group with your partner and add the bot.
2. Each of you sends `/whoami`. Put both IDs in `ALLOWED_USER_IDS` in `.env` and restart
   the bot, so strangers who find it can't use it.
3. Each of you runs `/setup`.
4. Start logging: `+ kaya toast, 2 soft boiled eggs, kopi c`

## Configuration (`.env`)

| Variable | Default | Notes |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | Required |
| `ALLOWED_USER_IDS` | empty (anyone) | Comma-separated user IDs |
| `TIMEZONE` | `Asia/Singapore` | Decides which day a meal counts towards |
| `DAILY_SUMMARY_TIME` | `21:30` | Leave empty to turn off the nightly summary |
| `DB_PATH` | `mealbot.db` | SQLite file |

## Notes and limits

- The built-in list has about 150 foods, including common hawker dishes. The numbers are
  typical averages: hawker dishes are per standard plate or bowl (HPB-style), and the
  rest come from standard nutrition tables. Real portions vary, so give grams when you
  know them, and correct or `/addfood` anything you eat often.
- Matching is forgiving: "chiken rice" works, "grilled salmon" → salmon, "kopi-c" → kopi c.
  Modifiers like "less oil" or "siew dai" are ignored.
- Data lives in a single SQLite file: profiles, meals, custom foods, exercise and weights.

## Development

```bash
pip install pytest
python -m pytest tests
```

Code layout:
- `mealbot/foods.py`: food list and meal-text parser
- `nutrition.py`: target maths
- `db.py`: SQLite storage
- `formatting.py`: message text
- `bot.py`: Telegram handlers
