import logging
import re
import warnings
from datetime import date, datetime, timedelta

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    filters,
)
from telegram.warnings import PTBUserWarning

from . import foods
from . import formatting as fmt
from .config import Config, load_config
from .db import DB
from .nutrition import ACTIVITY_LABELS, KCAL_PER_KG_FAT, compute_targets, evaluate_day

log = logging.getLogger(__name__)

HELP = """\
<b>Meal tracker</b> 🍽

<b>Set up</b>
/setup — create or redo your profile (goal, deficit, macro targets)
/profile — show your profile and targets
/macros 1600 120 150 50 — set custom kcal / protein / carbs / fat
/macros reset — go back to calculated targets
/weight 64.5 — log today's weight (targets update)

<b>Every day</b> — just type what you ate
/log chicken rice, kopi c — or start a message with <b>+</b>:
  <i>+ 2 eggs, 2 slices wholemeal toast, kopi c kosong</i>
  <i>+ salmon 150g, brown rice 1 bowl, broccoli</i>
  <i>+ protein bar 200kcal 20p 22c 7f</i>  (your own numbers)
In a private chat with me, no + needed.
📸 Photos work too — put the food in the caption.
↩️ Reply to a meal to fix it: <i>“rice 150g”</i>, <i>“no egg”</i>, <i>“add kopi”</i>
/undo — remove your last meal today
/food rice — see what I know · /addfood — save a missing food
/exercise 300 run — add calories burned (raises today's allowance)

<b>Progress</b>
/today — today's totals for everyone
/week — last 7 days and total deficit
/whoami — your Telegram user ID
"""

# Setup conversation states
SEX, AGE, HEIGHT, WEIGHT, ACTIVITY, GOAL, DEFICIT = range(7)


def _db(ctx: ContextTypes.DEFAULT_TYPE) -> DB:
    return ctx.bot_data["db"]


def _cfg(ctx: ContextTypes.DEFAULT_TYPE) -> Config:
    return ctx.bot_data["config"]


def _today(ctx: ContextTypes.DEFAULT_TYPE) -> date:
    return datetime.now(_cfg(ctx).tz).date()


def _msg_day(ctx: ContextTypes.DEFAULT_TYPE, msg: Message) -> date:
    return msg.date.astimezone(_cfg(ctx).tz).date()


def _keyboard(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(text, callback_data=data) for text, data in row] for row in rows]
    )


def _parse_number(text: str, lo: float, hi: float) -> float | None:
    try:
        v = float(text.strip().lower().rstrip("kgcmyrs ").replace(",", "."))
    except ValueError:
        return None
    return v if lo <= v <= hi else None


def _targets_for(p: dict) -> dict:
    t = compute_targets(
        p["sex"], p["age"], p["height_cm"], p["weight_kg"], p["activity"], p["deficit"]
    )
    return {
        "bmr": t.bmr, "tdee": t.tdee, "kcal_target": t.kcal,
        "protein_g": t.protein_g, "carbs_g": t.carbs_g, "fat_g": t.fat_g,
    }


async def _reply(update: Update, text: str, **kw) -> Message:
    return await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML, **kw)


# ---------------------------------------------------------------------------
# Access control
# ---------------------------------------------------------------------------
async def gate(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    allowed = _cfg(ctx).allowed_user_ids
    user = update.effective_user
    if not allowed or (user and user.id in allowed):
        return
    msg = update.effective_message
    if msg and msg.text and msg.text.startswith("/whoami"):
        return
    raise ApplicationHandlerStop


# ---------------------------------------------------------------------------
# Basic commands
# ---------------------------------------------------------------------------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    _db(ctx).add_chat_member(update.effective_chat.id, update.effective_user.id)
    await _reply(update, HELP)


async def whoami(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    u = update.effective_user
    await _reply(update, f"{u.first_name}, your user ID is <code>{u.id}</code>")


async def profile_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    p = _db(ctx).get_profile(update.effective_user.id)
    if not p:
        await _reply(update, "No profile yet — send /setup first.")
        return
    await _reply(update, fmt.profile_message(p))


# ---------------------------------------------------------------------------
# /setup conversation
# ---------------------------------------------------------------------------
async def setup_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    ctx.user_data["setup"] = {"name": update.effective_user.first_name}
    _db(ctx).add_chat_member(update.effective_chat.id, update.effective_user.id)
    await _reply(
        update,
        f"Let's set up your profile, {update.effective_user.first_name}! (/cancel to stop)\n\n"
        "Sex (used for the metabolism formula)?",
        reply_markup=_keyboard([[("Female", "sex:female"), ("Male", "sex:male")]]),
    )
    return SEX


async def setup_sex(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    ctx.user_data["setup"]["sex"] = q.data.split(":")[1]
    await q.edit_message_text(f"Sex: {q.data.split(':')[1]}")
    await q.message.reply_text("Age? (years)")
    return AGE


async def setup_age(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    v = _parse_number(update.message.text, 13, 100)
    if v is None:
        await update.message.reply_text("Please send your age as a number, e.g. 29")
        return AGE
    ctx.user_data["setup"]["age"] = int(v)
    await update.message.reply_text("Height in cm? e.g. 165")
    return HEIGHT


async def setup_height(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    v = _parse_number(update.message.text, 120, 230)
    if v is None:
        await update.message.reply_text("Please send height in cm, e.g. 165")
        return HEIGHT
    ctx.user_data["setup"]["height_cm"] = v
    await update.message.reply_text("Current weight in kg? e.g. 62.5")
    return WEIGHT


async def setup_weight(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    v = _parse_number(update.message.text, 30, 300)
    if v is None:
        await update.message.reply_text("Please send weight in kg, e.g. 62.5")
        return WEIGHT
    ctx.user_data["setup"]["weight_kg"] = v
    await update.message.reply_text(
        "How active are you (outside of exercise you'll log separately)?",
        reply_markup=_keyboard([[(label, f"act:{key}")] for key, label in ACTIVITY_LABELS.items()]),
    )
    return ACTIVITY


async def setup_activity(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    key = q.data.split(":")[1]
    ctx.user_data["setup"]["activity"] = key
    await q.edit_message_text(f"Activity: {ACTIVITY_LABELS[key]}")
    await q.message.reply_text(
        "What's your goal?",
        reply_markup=_keyboard(
            [[("Lose fat", "goal:lose"), ("Maintain", "goal:maintain"), ("Gain", "goal:gain")]]
        ),
    )
    return GOAL


async def setup_goal(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    goal = q.data.split(":")[1]
    ctx.user_data["setup"]["goal"] = goal
    await q.edit_message_text(f"Goal: {goal}")
    if goal == "maintain":
        ctx.user_data["setup"]["deficit"] = 0
        return await _finish_setup(update, ctx)
    if goal == "lose":
        text = "Daily calorie deficit? (500 ≈ 0.45 kg/week) — tap or type a number"
        opts = [("250 (gentle)", "def:250"), ("500", "def:500"), ("750 (aggressive)", "def:750")]
    else:
        text = "Daily calorie surplus? — tap or type a number"
        opts = [("250 (lean)", "def:-250"), ("500", "def:-500")]
    await q.message.reply_text(text, reply_markup=_keyboard([opts]))
    return DEFICIT


async def setup_deficit_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    q = update.callback_query
    await q.answer()
    ctx.user_data["setup"]["deficit"] = int(q.data.split(":")[1])
    await q.edit_message_text(f"{'Deficit' if int(q.data.split(':')[1]) > 0 else 'Surplus'}: "
                              f"{abs(int(q.data.split(':')[1]))} kcal/day")
    return await _finish_setup(update, ctx)


async def setup_deficit_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    v = _parse_number(update.message.text, 0, 1500)
    if v is None:
        await update.message.reply_text("Please send a number between 0 and 1500")
        return DEFICIT
    sign = -1 if ctx.user_data["setup"]["goal"] == "gain" else 1
    ctx.user_data["setup"]["deficit"] = sign * int(v)
    return await _finish_setup(update, ctx)


async def _finish_setup(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    s = ctx.user_data.pop("setup")
    s.update(_targets_for(s), custom_targets=0)
    db = _db(ctx)
    db.upsert_profile(update.effective_user.id, **s)
    db.log_weight(update.effective_user.id, _today(ctx), s["weight_kg"])
    p = db.get_profile(update.effective_user.id)
    note = ""
    if p["kcal_target"] > p["tdee"] - p["deficit"]:
        note = "\n\n<i>Target was raised to a safe minimum, so your actual deficit is smaller.</i>"
    await update.effective_message.reply_text(
        fmt.profile_message(p) + note + "\n\nAll set! Log meals with /log or a message starting with +, "
        "e.g. <i>+ chicken rice, kopi c</i>. "
        "Want different macros? Use /macros kcal protein carbs fat.",
        parse_mode=ParseMode.HTML,
    )
    return ConversationHandler.END


async def setup_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> int:
    ctx.user_data.pop("setup", None)
    await update.effective_message.reply_text("Setup cancelled.")
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Targets / weight / exercise
# ---------------------------------------------------------------------------
async def macros_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db, uid = _db(ctx), update.effective_user.id
    p = db.get_profile(uid)
    if not p:
        await _reply(update, "Send /setup first.")
        return
    args = ctx.args
    if args == ["reset"]:
        db.upsert_profile(uid, **_targets_for(dict(p)), custom_targets=0)
    elif len(args) == 4 and all(a.isdigit() for a in args):
        kcal, prot, carbs, fat = map(int, args)
        db.upsert_profile(
            uid, kcal_target=kcal, protein_g=prot, carbs_g=carbs, fat_g=fat, custom_targets=1,
            deficit=p["tdee"] - kcal,
        )
    else:
        await _reply(
            update,
            "Usage: <code>/macros kcal protein carbs fat</code>\n"
            "e.g. <code>/macros 1600 120 150 50</code>, or <code>/macros reset</code>",
        )
        return
    await _reply(update, fmt.profile_message(db.get_profile(uid)))


async def weight_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db, uid = _db(ctx), update.effective_user.id
    p = db.get_profile(uid)
    v = _parse_number(ctx.args[0], 30, 300) if ctx.args else None
    if not p or v is None:
        await _reply(update, "Usage: <code>/weight 62.5</code> (after /setup)")
        return
    db.log_weight(uid, _today(ctx), v)
    updated = dict(p) | {"weight_kg": v}
    fields = {"weight_kg": v}
    if not p["custom_targets"]:
        fields |= _targets_for(updated)
    db.upsert_profile(uid, **fields)
    first = db.first_weight(uid)
    change = v - first["weight_kg"] if first else 0
    since = f" ({change:+.1f} kg since {first['day']})" if first and change else ""
    p = db.get_profile(uid)
    await _reply(
        update,
        f"⚖️ Logged {v:g} kg{since}.\nTargets: {p['kcal_target']:,} kcal · "
        f"P {p['protein_g']}g · C {p['carbs_g']}g · F {p['fat_g']}g",
    )


async def exercise_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db, uid = _db(ctx), update.effective_user.id
    p = db.get_profile(uid)
    v = _parse_number(ctx.args[0], 1, 5000) if ctx.args else None
    if not p or v is None:
        await _reply(update, "Usage: <code>/exercise 300 run</code> (kcal burned, after /setup)")
        return
    day = _msg_day(ctx, update.effective_message)
    db.add_exercise(uid, day, v, " ".join(ctx.args[1:]) or None)
    s = evaluate_day(db.day_totals(uid, day), p, db.exercise_for_day(uid, day))
    await _reply(update, f"🏃 +{v:g} kcal burned.\n\n" + fmt.day_status_block(p, s))


# ---------------------------------------------------------------------------
# Meal logging
# ---------------------------------------------------------------------------
def _status_for(ctx, profile, day: date):
    db = _db(ctx)
    return evaluate_day(
        db.day_totals(profile["user_id"], day), profile, db.exercise_for_day(profile["user_id"], day)
    )


def _meal_reply(ctx, profile, items, unknown, day: date, footer: str) -> str:
    return (
        fmt.meal_message(profile["name"], items, unknown)
        + "\n\n"
        + fmt.day_status_block(profile, _status_for(ctx, profile, day), title="<b>Today</b>")
        + f"\n\n<i>{footer}</i>"
    )


async def _log_meal(
    update: Update, ctx: ContextTypes.DEFAULT_TYPE, *, text: str, file_id: str | None = None
) -> bool:
    db, msg, user = _db(ctx), update.effective_message, update.effective_user
    profile = db.get_profile(user.id)
    if not profile:
        await _reply(update, f"{user.first_name}, set up your profile first with /setup 🙂")
        return False
    db.add_chat_member(update.effective_chat.id, user.id)

    parsed = ctx.bot_data["foods"].parse(text)
    if not parsed.items:
        await _reply(
            update,
            fmt.unknown_note(parsed.unknown or [text])
            + "\nTip: /food chicken shows what I know.",
        )
        return False

    day = _msg_day(ctx, msg)
    meal_id = db.add_meal(
        user_id=user.id, chat_id=update.effective_chat.id, day=day,
        user_text=text, photo_file_id=file_id, items=parsed.items,
    )
    sent = await _reply(
        update,
        _meal_reply(ctx, profile, parsed.items, parsed.unknown, day,
                    "↩️ Reply to fix it, e.g. “rice 150g”, “no egg”, “add kopi”."),
    )
    db.set_meal_message(meal_id, sent.message_id)
    return True


async def photo_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    file_id = msg.photo[-1].file_id if msg.photo else msg.document.file_id
    if msg.caption:
        await _log_meal(update, ctx, text=msg.caption, file_id=file_id)
        return
    prompt = await _reply(
        update,
        "📸 What's in it? Reply to this with what you ate, "
        "e.g. <i>“chicken rice, kopi c”</i> or <i>“salmon 150g, rice 1 bowl”</i>.",
    )
    ctx.bot_data["pending_photos"][(update.effective_chat.id, prompt.message_id)] = (
        update.effective_user.id, file_id,
    )


async def log_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(ctx.args)
    if not text:
        await _reply(update, "Usage: <code>/log 2 eggs, 2 slices wholemeal toast, kopi c</code>")
        return
    await _log_meal(update, ctx, text=text)


async def text_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Plain text: replies fix meals; '+ ...' logs a meal; in a private chat any text logs."""
    msg = update.effective_message
    if msg.reply_to_message:
        await _handle_reply(update, ctx)
        return
    text = msg.text.strip()
    if text.startswith("+"):
        await _log_meal(update, ctx, text=text.lstrip("+ "))
    elif update.effective_chat.type == "private":
        await _log_meal(update, ctx, text=text)


async def _handle_reply(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db, msg, user = _db(ctx), update.effective_message, update.effective_user
    replied = msg.reply_to_message
    chat_id = update.effective_chat.id

    # Reply to your own uncaptioned photo, or to the bot's "what's in it?" prompt
    if replied.photo and replied.from_user.id == user.id:
        await _log_meal(update, ctx, text=msg.text, file_id=replied.photo[-1].file_id)
        return
    pending = ctx.bot_data["pending_photos"].get((chat_id, replied.message_id))
    if pending and pending[0] == user.id:
        if await _log_meal(update, ctx, text=msg.text, file_id=pending[1]):
            del ctx.bot_data["pending_photos"][(chat_id, replied.message_id)]
        return

    if replied.from_user.id != ctx.bot.id:
        return
    meal = db.meal_by_message(chat_id, replied.message_id)
    if not meal or meal["user_id"] != user.id:
        return  # partner commenting on someone else's meal — leave it alone
    profile = db.get_profile(user.id)

    parsed = ctx.bot_data["foods"].parse(msg.text)
    if not parsed.items and not parsed.removals:
        await _reply(update, fmt.unknown_note(parsed.unknown or [msg.text]))
        return
    items = foods.merge_correction(db.meal_items(meal), parsed)
    if not items:
        await _reply(update, "That would leave the meal empty — use /undo to delete it instead.")
        return

    old_kcal = meal["kcal"]
    db.update_meal_items(meal["id"], items, " | ".join(filter(None, [meal["user_text"], msg.text])))
    day = date.fromisoformat(meal["day"])
    await replied.edit_text(
        _meal_reply(ctx, profile, items, parsed.unknown, day,
                    "✏️ Corrected. Reply again to adjust further."),
        parse_mode=ParseMode.HTML,
    )
    status = _status_for(ctx, profile, day)
    await _reply(
        update,
        f"✏️ Updated: {round(old_kcal)} → <b>{round(foods.total(items)['kcal'])} kcal</b>. "
        f"Today: {round(status.kcal):,} / {round(status.allowance):,} kcal",
    )


async def undo_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db, uid = _db(ctx), update.effective_user.id
    p = db.get_profile(uid)
    day = _msg_day(ctx, update.effective_message)
    row = db.delete_last_meal(uid, day)
    if not row or not p:
        await _reply(update, "Nothing to undo today.")
        return
    status = _status_for(ctx, p, day)
    await _reply(
        update,
        f"🗑 Removed <b>{fmt.escape(row['meal_name'])}</b> ({round(row['kcal'])} kcal).\n\n"
        + fmt.day_status_block(p, status),
    )


# ---------------------------------------------------------------------------
# Food list
# ---------------------------------------------------------------------------
_MASS_ARG = re.compile(r"^(\d+(?:\.\d+)?)(g|ml)$")


async def addfood_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """/addfood <name> [<N>g] <kcal> [<protein> <carbs> <fat>]"""
    args = list(ctx.args)
    nums = []
    while args and len(nums) < 4 and re.fullmatch(r"\d+(?:\.\d+)?", args[-1]):
        nums.insert(0, float(args.pop()))
    serving_g, unit = 0.0, "piece"  # per item unless an amount like 100g is given
    if args and _MASS_ARG.match(args[-1].lower()):
        m = _MASS_ARG.match(args.pop().lower())
        serving_g, unit = float(m.group(1)), f"{m.group(1)}{m.group(2)}"
    name = " ".join(args).strip().lower()
    if not name or len(nums) not in (1, 4):
        await _reply(
            update,
            "Usage: <code>/addfood name [amount] kcal [protein carbs fat]</code>\n"
            "• <code>/addfood mcspicy 529 26 46 26</code> — per item\n"
            "• <code>/addfood granola 100g 450 10 60 18</code> — per 100g, so “granola 40g” works\n"
            "• <code>/addfood kueh lapis 150</code> — calories only",
        )
        return
    kcal, p, c, f = nums if len(nums) == 4 else (nums[0], 0, 0, 0)
    food = foods.Food(name, [name], serving_g, unit, kcal, p, c, f)
    _db(ctx).add_custom_food(food, update.effective_user.id)
    ctx.bot_data["foods"].add(food)
    await _reply(update, "✅ Saved for both of you:\n" + fmt.food_line(food))


async def food_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(ctx.args)
    if not query:
        await _reply(update, "Usage: <code>/food rice</code> — look up what I know")
        return
    hits = ctx.bot_data["foods"].search(query)
    if not hits:
        await _reply(update, f"Nothing like “{fmt.escape(query)}” yet. Add it with /addfood.")
        return
    await _reply(update, "\n".join(fmt.food_line(f) for f in hits))


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def _people(ctx, update: Update) -> list:
    db = _db(ctx)
    chat = update.effective_chat
    if chat.type == "private":
        p = db.get_profile(update.effective_user.id)
        return [p] if p else []
    return db.chat_profiles(chat.id)


def _today_text(ctx, profiles, day: date, *, verdict: bool = False) -> str:
    db, tz = _db(ctx), _cfg(ctx).tz
    blocks = []
    for p in profiles:
        meals = db.meals_for_day(p["user_id"], day)
        s = _status_for(ctx, p, day)
        head = f"👤 <b>{fmt.escape(p['name'])}</b>"
        if verdict:
            head += " — " + (fmt.end_of_day_verdict(p, s) if meals else "no meals logged")
        lines = [head]
        for m in meals:
            t = datetime.fromisoformat(m["created_at"]).astimezone(tz).strftime("%H:%M")
            lines.append(f"  {t} {fmt.escape(m['meal_name'])} — {round(m['kcal'])} kcal")
        lines.append(fmt.day_status_block(p, s))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


async def today_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    profiles = _people(ctx, update)
    if not profiles:
        await _reply(update, "Nobody has set up a profile here yet — send /setup.")
        return
    day = _today(ctx)
    await _reply(update, f"📅 <b>{day:%a %d %b}</b>\n\n" + _today_text(ctx, profiles, day))


async def week_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(ctx)
    profiles = _people(ctx, update)
    if not profiles:
        await _reply(update, "Nobody has set up a profile here yet — send /setup.")
        return
    today = _today(ctx)
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]
    blocks = []
    for p in profiles:
        lines = [f"👤 <b>{fmt.escape(p['name'])}</b> (target {p['kcal_target']:,})"]
        total_deficit, logged = 0.0, 0
        for d in days:
            totals = db.day_totals(p["user_id"], d)
            if not totals["n"]:
                lines.append(f"<code>{d:%a}</code>  —")
                continue
            s = _status_for(ctx, p, d)
            logged += 1
            total_deficit += s.actual_deficit
            mark = "✅" if s.calories_ok else "❌"
            pmark = "💪" if s.protein_ok else ""
            lines.append(
                f"<code>{d:%a}</code> {round(s.kcal):>5,} kcal {mark}{pmark} "
                f"deficit {round(s.actual_deficit):,}"
            )
        if logged:
            lines.append(
                f"Total deficit: <b>{round(total_deficit):,} kcal</b> over {logged} logged days "
                f"(≈ {total_deficit / KCAL_PER_KG_FAT:.2f} kg)"
            )
        blocks.append("\n".join(lines))
    await _reply(
        update,
        "📈 <b>Last 7 days</b>  ✅ under target · 💪 protein hit\n\n" + "\n\n".join(blocks),
    )


async def daily_summary_job(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db = _db(ctx)
    day = _today(ctx)
    for chat_id in db.group_chats():
        profiles = db.chat_profiles(chat_id)
        if not profiles:
            continue
        text = f"🌙 <b>Daily summary — {day:%a %d %b}</b>\n\n" + _today_text(
            ctx, profiles, day, verdict=True
        )
        try:
            await ctx.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
        except Exception:
            log.exception("Failed to send summary to %s", chat_id)


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------
async def error_handler(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    log.exception("Unhandled error", exc_info=ctx.error)
    if isinstance(update, Update) and update.effective_message:
        await update.effective_message.reply_text("Something went wrong, please try again.")


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands(
        [
            BotCommand("setup", "Create / redo your profile"),
            BotCommand("today", "Today's totals"),
            BotCommand("week", "Last 7 days"),
            BotCommand("log", "Log a meal, e.g. /log chicken rice, kopi"),
            BotCommand("undo", "Remove your last meal"),
            BotCommand("food", "Look up a food"),
            BotCommand("addfood", "Save a food that's missing"),
            BotCommand("exercise", "Add calories burned"),
            BotCommand("weight", "Log your weight"),
            BotCommand("macros", "Set custom targets"),
            BotCommand("profile", "Show your profile"),
            BotCommand("help", "How to use"),
        ]
    )


def build_app(cfg: Config) -> Application:
    app = Application.builder().token(cfg.telegram_token).post_init(post_init).build()
    app.bot_data["config"] = cfg
    app.bot_data["db"] = DB(cfg.db_path)
    app.bot_data["foods"] = foods.FoodIndex(app.bot_data["db"].custom_foods())
    app.bot_data["pending_photos"] = {}

    app.add_handler(TypeHandler(Update, gate), group=-1)

    text = filters.TEXT & ~filters.COMMAND
    warnings.filterwarnings("ignore", category=PTBUserWarning, message=".*per_message.*")
    app.add_handler(
        ConversationHandler(
            entry_points=[CommandHandler("setup", setup_start)],
            states={
                SEX: [CallbackQueryHandler(setup_sex, pattern=r"^sex:")],
                AGE: [MessageHandler(text, setup_age)],
                HEIGHT: [MessageHandler(text, setup_height)],
                WEIGHT: [MessageHandler(text, setup_weight)],
                ACTIVITY: [CallbackQueryHandler(setup_activity, pattern=r"^act:")],
                GOAL: [CallbackQueryHandler(setup_goal, pattern=r"^goal:")],
                DEFICIT: [
                    CallbackQueryHandler(setup_deficit_button, pattern=r"^def:"),
                    MessageHandler(text, setup_deficit_text),
                ],
            },
            fallbacks=[CommandHandler("cancel", setup_cancel)],
            conversation_timeout=15 * 60,
        )
    )

    for name, fn in [
        ("start", start), ("help", start), ("whoami", whoami), ("profile", profile_cmd),
        ("macros", macros_cmd), ("weight", weight_cmd), ("exercise", exercise_cmd),
        ("log", log_cmd), ("l", log_cmd), ("undo", undo_cmd), ("addfood", addfood_cmd),
        ("food", food_cmd), ("today", today_cmd), ("week", week_cmd),
    ]:
        app.add_handler(CommandHandler(name, fn))

    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, photo_handler))
    app.add_handler(MessageHandler(text, text_handler))
    app.add_error_handler(error_handler)

    if cfg.summary_time:
        app.job_queue.run_daily(daily_summary_job, time=cfg.summary_time, name="daily_summary")
    return app


def main() -> None:
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config()
    build_app(cfg).run_polling(allowed_updates=Update.ALL_TYPES)
