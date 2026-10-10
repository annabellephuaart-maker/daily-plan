import json
import logging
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

from . import formatting as fmt
from .config import Config, load_config
from .db import DB
from .estimator import Estimate, EstimationError, Estimator
from .nutrition import ACTIVITY_LABELS, KCAL_PER_KG_FAT, compute_targets, evaluate_day

log = logging.getLogger(__name__)

# Claude accepts images up to 5 MB; Telegram "photos" are always well under that.
MAX_IMAGE_BYTES = 5 * 1024 * 1024
IMAGE_MIME_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}

HELP = """\
<b>Meal tracker</b> 🍽

<b>Set up</b>
/setup — create or redo your profile (goal, deficit, macro targets)
/profile — show your profile and targets
/macros 1600 120 150 50 — set custom kcal / protein / carbs / fat
/macros reset — go back to calculated targets
/weight 64.5 — log today's weight (targets update)

<b>Every day</b>
📸 Send a photo of your meal. Add a caption if you can, e.g.
  <i>"chicken rice, less rice"</i> or <i>"oats 50g, 1 banana, 200ml milk"</i>
/log 2 eggs and toast — log a meal without a photo
↩️ Reply to my estimate to correct it, e.g. <i>"rice was 150g"</i>
/undo — remove your last meal today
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
        fmt.profile_message(p) + note + "\n\nAll set! Send a meal photo to start logging. "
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


async def _log_meal(
    update: Update,
    ctx: ContextTypes.DEFAULT_TYPE,
    *,
    text: str | None,
    file_id: str | None,
    media_type: str = "image/jpeg",
) -> None:
    db, msg, user = _db(ctx), update.effective_message, update.effective_user
    profile = db.get_profile(user.id)
    if not profile:
        await _reply(update, f"{user.first_name}, set up your profile first with /setup 🙂")
        return
    db.add_chat_member(update.effective_chat.id, user.id)
    await ctx.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)

    image = None
    if file_id:
        image = bytes(await (await ctx.bot.get_file(file_id)).download_as_bytearray())

    try:
        est = await ctx.bot_data["estimator"].estimate(image=image, media_type=media_type, text=text)
    except EstimationError as e:
        await _reply(update, f"😕 {e}")
        return
    if not est.is_food or not est.items:
        await _reply(update, "I couldn't spot any food there — nothing logged.")
        return

    day = _msg_day(ctx, msg)
    meal_id = db.add_meal(
        user_id=user.id, chat_id=update.effective_chat.id, day=day,
        user_text=text, photo_file_id=file_id, estimate=est,
    )
    status = _status_for(ctx, profile, day)
    sent = await _reply(
        update,
        fmt.meal_message(profile["name"], est)
        + "\n\n"
        + fmt.day_status_block(profile, status, title="<b>Today</b>")
        + "\n\n<i>↩️ Reply to this message to correct it.</i>",
    )
    db.set_meal_message(meal_id, sent.message_id)


async def photo_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if msg.photo:
        file_id, media_type = msg.photo[-1].file_id, "image/jpeg"
    else:
        doc = msg.document
        if doc.mime_type not in IMAGE_MIME_TYPES or (doc.file_size or 0) > MAX_IMAGE_BYTES:
            await _reply(update, "Please send the meal as a photo (JPEG/PNG under 5 MB).")
            return
        file_id, media_type = doc.file_id, doc.mime_type
    await _log_meal(update, ctx, text=msg.caption, file_id=file_id, media_type=media_type)


async def log_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(ctx.args)
    if not text:
        await _reply(update, "Usage: <code>/log 2 eggs, 1 slice wholemeal toast with butter</code>")
        return
    await _log_meal(update, ctx, text=text, file_id=None)


async def correction_handler(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """A text reply to one of the bot's meal estimates re-estimates that meal."""
    db, msg, user = _db(ctx), update.effective_message, update.effective_user
    replied = msg.reply_to_message
    if not replied or replied.from_user.id != ctx.bot.id:
        return
    meal = db.meal_by_message(update.effective_chat.id, replied.message_id)
    if not meal:
        return
    if meal["user_id"] != user.id:
        return  # partner commenting on someone else's meal — leave it alone
    profile = db.get_profile(user.id)

    await ctx.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    image = None
    if meal["photo_file_id"]:
        image = bytes(await (await ctx.bot.get_file(meal["photo_file_id"])).download_as_bytearray())
    previous = Estimate.from_dict(
        {
            "meal_name": meal["meal_name"],
            "items": json.loads(meal["items_json"]),
            "confidence": meal["confidence"],
            "notes": meal["notes"] or "",
        }
    )
    if meal["user_text"]:
        previous.notes = f"(original caption: {meal['user_text']}) {previous.notes}".strip()
    try:
        est = await ctx.bot_data["estimator"].estimate(image=image, text=msg.text, previous=previous)
    except EstimationError as e:
        await _reply(update, f"😕 {e}")
        return
    if not est.items:
        await _reply(update, "That correction left the meal empty — use /undo to delete it instead.")
        return

    combined = " | ".join(filter(None, [meal["user_text"], msg.text]))
    db.update_meal_estimate(meal["id"], est, combined)
    day = date.fromisoformat(meal["day"])
    status = _status_for(ctx, profile, day)
    old_kcal = meal["kcal"]
    new_text = (
        fmt.meal_message(profile["name"], est)
        + "\n\n"
        + fmt.day_status_block(profile, status, title="<b>Today</b>")
        + "\n\n<i>✏️ Corrected. Reply again to adjust further.</i>"
    )
    await replied.edit_text(new_text, parse_mode=ParseMode.HTML)
    await _reply(
        update,
        f"✏️ Updated: {round(old_kcal)} → <b>{round(est.totals()['kcal'])} kcal</b>. "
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
            BotCommand("log", "Log a meal by text"),
            BotCommand("undo", "Remove your last meal"),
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
    app.bot_data["estimator"] = Estimator(cfg.claude_model)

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
        ("log", log_cmd), ("undo", undo_cmd), ("today", today_cmd), ("week", week_cmd),
    ]:
        app.add_handler(CommandHandler(name, fn))

    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, photo_handler))
    app.add_handler(MessageHandler(text & filters.REPLY, correction_handler))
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
