# Meal tracker Telegram bot 🍽

A Telegram bot for two people sharing a group chat. Each person sets up a profile with
their goal and macro targets, then sends meal photos (with a caption if they have one).
Claude estimates calories and macros for each photo, and the bot tracks each person's
progress against their calorie, deficit and macro targets.

## What it does

- **Profiles**: `/setup` asks for sex, age, height, weight, activity level and goal
  (lose / maintain / gain + deficit size). It works out:
  - BMR (Mifflin-St Jeor) and TDEE (maintenance calories)
  - Calorie target = TDEE − deficit. It never goes below 1200 kcal (women) or 1500 kcal (men).
  - Protein 1.8 g/kg bodyweight, fat 25% of calories, carbs make up the rest.
  - To set your own numbers, use `/macros 1600 120 150 50` (kcal, protein, carbs, fat).
- **Logging**: send a photo. The caption is optional, but it helps. Examples:
  - `chicken rice` or `mcspicy meal, coke zero`
  - `oats 50g, banana, 200ml oat milk` (when you give grams, they're used as exact)
  - no caption at all: Claude estimates from the photo alone

  The bot replies with a breakdown of each item, the meal total, a confidence level and
  how your day is going:

  ```
  🍽 Chicken rice — Anna
  • Steamed chicken ~120g — 250 kcal P30 C0 F14
  • Rice ~250g — 325 kcal P4 C70 F0
  Meal: 575 kcal · P 34g · C 70g · F 14g
  Confidence: medium — Assumed a standard hawker portion

  Today
  ✅ Calories 575 / 1,322 — 747 left
  ⚠️ Protein 34 / 109g (min)
  ✅ Carbs 70 / 139g
  ✅ Fat 14 / 37g
  ```
- **Corrections**: reply to the bot's estimate with something like `rice was only 150g` or
  `no sauce`. Claude re-estimates that meal using the original photo, and the message is
  updated in place. Only the person who logged the meal can correct it. If your partner
  replies to comment on your meal, the bot leaves it alone.
- **How the ticks work**:
  - Calories ✅ when you've eaten no more than your target plus any logged exercise.
  - Protein ✅ at 90% or more of target (it's treated as a minimum).
  - Carbs and fat ✅ up to 110% of target.
  - Deficit = TDEE + exercise − what you ate.
- **Group summary**: every night at `DAILY_SUMMARY_TIME` the bot posts both people's day
  to the group, including whether the deficit and macros were hit.

### Commands

| Command | What it does |
|---|---|
| `/setup` | Create or redo your profile |
| `/profile` | Show your profile and targets |
| `/macros 1600 120 150 50` | Custom kcal / protein / carbs / fat (`/macros reset` to undo) |
| `/weight 62.5` | Log your weight (calculated targets update automatically) |
| *photo* | Log a meal |
| `/log 2 eggs and toast` | Log a meal without a photo |
| *reply to an estimate* | Correct it |
| `/undo` | Delete your most recent meal today |
| `/exercise 300 run` | Add calories burned, which raises today's allowance |
| `/today` | Today's totals for everyone in the chat |
| `/week` | Last 7 days per person, plus the total deficit (≈ kg of fat) |
| `/whoami` | Show your Telegram user ID |

## Setup

### 1. Create the bot

1. In Telegram, message **@BotFather** → `/newbot` and copy the token.
2. Still in BotFather: `/setprivacy` → choose your bot → **Disable**.
   By default bots in groups only see commands, not photos. With privacy turned off, the
   bot can see the meal photos and the replies you send to correct an estimate. (Making
   the bot a group admin works too.)
3. Get an Anthropic API key from https://platform.claude.com/.

### 2. Run it

Requires Python 3.11+.

```bash
cd meal-bot
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then fill in TELEGRAM_BOT_TOKEN and ANTHROPIC_API_KEY
python -m mealbot
```

Or with Docker:

```bash
docker build -t meal-bot .
docker run -d --name meal-bot --env-file .env -v $(pwd)/data:/data -e DB_PATH=/data/mealbot.db meal-bot
```

The bot uses long polling, so it doesn't need a public URL or webhook. Any always-on
machine works: a small VPS, a Raspberry Pi, Railway or Fly.io. Keep the SQLite file on
persistent storage.

### 3. Start using it

1. Create a group with your partner and add the bot.
2. Each of you sends `/whoami`. Put both IDs in `ALLOWED_USER_IDS` in `.env` and restart
   the bot. This stops strangers who find the bot from using up your API credit.
3. Each of you runs `/setup`. You can do this in the group or in a private chat with the bot.
4. Start sending meal photos 📸

## Configuration (`.env`)

| Variable | Default | Notes |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | Required |
| `ANTHROPIC_API_KEY` | — | Required |
| `ALLOWED_USER_IDS` | empty (anyone) | Comma-separated user IDs |
| `TIMEZONE` | `Asia/Singapore` | Decides which day a meal counts towards |
| `DAILY_SUMMARY_TIME` | `21:30` | Leave empty to turn off the nightly summary |
| `DB_PATH` | `mealbot.db` | SQLite file |
| `CLAUDE_MODEL` | `claude-opus-5-5` | Model used for the estimates |

## Notes and limits

- These are **estimates**. Photo-based calorie counting is typically off by ±20–30%,
  mostly because of hidden oil and portion size. Adding grams or naming the dish in the
  caption makes estimates noticeably better. Use corrections for anything that looks off.
- If you send several photos as one album, each photo is logged as a separate meal, and
  only the first photo carries the caption. Send one photo per meal, or use `/undo`.
- If Claude's safety filter declines a request, the API retries it on a recommended
  fallback model (`fallbacks: "default"`).
- Data lives in a single SQLite file: profiles, meals, exercise and weights.

## Development

```bash
pip install pytest
python -m pytest tests
```

Code layout: `mealbot/nutrition.py` (target maths), `estimator.py` (Claude vision call
with a JSON schema), `db.py` (SQLite), `formatting.py` (messages), `bot.py` (Telegram handlers).
