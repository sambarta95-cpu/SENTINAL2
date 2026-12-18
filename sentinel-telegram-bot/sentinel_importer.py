import io
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
import ijson
from sentinel_db import SentinelDB, IST


def normalize_bot_api_chat_id(raw_id: int) -> int:
    """Converts MTProto/Web supergroup ID (-4292652973) to Bot API format (-1004292652973)."""
    abs_id = abs(int(raw_id))
    if abs_id < 1_000_000_000_000:
        return -(1_000_000_000_000 + abs_id)
    return -abs_id


async def import_telegram_web_json(
    db: SentinelDB,
    raw_bytes: bytes,
    override_chat_id: int | None = None,
    exclude_deleted: bool = True,
) -> dict[str, Any]:
    """Stream-parses Telegram Web JSON export and seeds PostgreSQL without double-counting."""
    chat_meta = next(ijson.items(io.BytesIO(raw_bytes), "chat"))
    chat_id = override_chat_id or normalize_bot_api_chat_id(chat_meta["id"])

    now_ist = datetime.now(IST)
    start_of_month_utc = now_ist.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    users: dict[int, dict[str, Any]] = {}
    recent_logs: list[tuple[int, int, int, str, str, bool, bool, datetime]] = []
    skipped = defaultdict(int)

    for msg in ijson.items(io.BytesIO(raw_bytes), "messages.item"):
        if msg.get("type") != "message":
            skipped["service"] += 1
            continue

        sender = msg.get("from") or {}
        sender_id_str = str(sender.get("id") or "")
        if not sender_id_str.startswith("user"):
            skipped["channels"] += 1
            continue

        uid = int(sender_id_str.removeprefix("user"))
        name = (sender.get("name") or "").strip() or "Member"
        username = (sender.get("username") or "").strip()

        if username.lower().endswith("bot"):
            skipped["bots"] += 1
            continue

        if exclude_deleted and name == "Deleted Account":
            skipped["deleted_accounts"] += 1
            continue

        entry = users.setdefault(uid, {"user_id": uid, "name": name, "username": username, "total": 0})
        entry["name"] = name
        if username:
            entry["username"] = username
        entry["total"] += 1

        # Seed current-month timestamped rows so /daily, /weekly, /monthly work immediately
        ts = msg.get("date")
        tg_msg_id = msg.get("id")
        if ts and tg_msg_id:
            dt_utc = datetime.fromtimestamp(int(ts), tz=timezone.utc)
            if dt_utc >= start_of_month_utc:
                media = msg.get("media") or {}
                mtype = media.get("type")
                if mtype not in {"sticker", "gif", "photo", "video", "audio"}:
                    mtype = "text"
                recent_logs.append((chat_id, uid, int(tg_msg_id), mtype, "Imported", False, False, dt_utc))

    assert db.pool is not None
    async with db.pool.acquire() as conn:
        async with conn.transaction():
            await conn.executemany("""
                INSERT INTO sentinel_members (chat_id, user_id, display_name, username, legacy_messages)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    display_name = EXCLUDED.display_name,
                    username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_members.username),
                    legacy_messages = GREATEST(sentinel_members.legacy_messages, EXCLUDED.legacy_messages)
            """, [(chat_id, u["user_id"], u["name"], u["username"], u["total"]) for u in users.values()])

            if recent_logs:
                await conn.executemany("""
                    INSERT INTO sentinel_message_logs (
                        chat_id, user_id, tg_message_id, msg_type, language, is_hate_speech, is_warned, created_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    ON CONFLICT (chat_id, tg_message_id) DO NOTHING
                """, recent_logs)

    return {
        "chat_id": chat_id,
        "members_imported": len(users),
        "current_month_messages_seeded": len(recent_logs),
        "skipped": dict(skipped),
    }


async def import_bulk_rep_lines(db: SentinelDB, chat_id: int, text: str) -> dict[str, int]:
    """
    Accepts lines in format:
      user_id_or_username, rep_points
    Example:
      19425770, 5
      @raika, 13
    """
    updated = 0
    unmatched = 0
    assert db.pool is not None
    async with db.pool.acquire() as conn:
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line or "," not in line:
                continue
            ident, rep_str = [p.strip() for p in line.split(",", 1)]
            if not rep_str.isdigit():
                continue
            rep_val = int(rep_str)
            if ident.isdigit():
                await conn.execute("""
                    INSERT INTO sentinel_members (chat_id, user_id, display_name, legacy_rep)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (chat_id, user_id) DO UPDATE SET
                        legacy_rep = GREATEST(sentinel_members.legacy_rep, EXCLUDED.legacy_rep)
                """, chat_id, int(ident), f"User {ident}", rep_val)
                updated += 1
            else:
                handle = ident.lstrip("@").lower()
                res = await conn.execute("""
                    UPDATE sentinel_members
                    SET legacy_rep = GREATEST(legacy_rep, $3)
                    WHERE chat_id = $1 AND LOWER(username) = $2
                """, chat_id, handle, rep_val)
                if res.endswith("0"):
                    unmatched += 1
                else:
                    updated += 1
    return {"updated": updated, "unmatched": unmatched}
