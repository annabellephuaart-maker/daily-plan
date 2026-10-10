import os
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    telegram_token: str
    allowed_user_ids: frozenset[int]
    tz: ZoneInfo
    summary_time: time | None
    db_path: str
    claude_model: str


def load_config() -> Config:
    load_dotenv()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set (see .env.example)")

    allowed = frozenset(
        int(x) for x in os.environ.get("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x
    )

    summary_time = None
    raw_time = os.environ.get("DAILY_SUMMARY_TIME", "21:30").strip()
    if raw_time:
        hh, mm = raw_time.split(":")
        summary_time = time(int(hh), int(mm))

    tz = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Singapore"))
    return Config(
        telegram_token=token,
        allowed_user_ids=allowed,
        tz=tz,
        summary_time=summary_time.replace(tzinfo=tz) if summary_time else None,
        db_path=os.environ.get("DB_PATH", "mealbot.db"),
        claude_model=os.environ.get("CLAUDE_MODEL", "claude-opus-5-5"),
    )
