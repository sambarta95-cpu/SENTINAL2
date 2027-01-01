import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
import asyncpg

IST = timezone(timedelta(hours=5, minutes=30))
_UNSET = object()


def calc_level(total_messages: int) -> dict[str, int]:
    """Return level, progress within current level, needed for next level, and percentage."""
    level = 1
    req = 100
    remaining = max(0, int(total_messages))
    while remaining >= req:
        remaining -= req
        level += 1
        req = int(100 * (level ** 1.35))
    pct = min(100, int((remaining / req) * 100)) if req > 0 else 100
    return {
        "level": level,
        "current_xp": remaining,
        "needed_xp": req,
        "to_next": max(0, req - remaining),
        "percent": pct,
    }


DEFAULT_CHAT_SETTINGS: dict[str, Any] = {
    "ai_mod_enabled": False,
    "blacklist_mode": "delete",
    "warn_limit": 3,
    "welcome_enabled": False,
    "welcome_text": "",
    "welcome_media_type": "",
    "welcome_media_id": "",
    "clean_welcome": True,
    "last_welcome_msg_id": None,
    "goodbye_enabled": False,
    "goodbye_text": "",
    "goodbye_media_type": "",
    "goodbye_media_id": "",
    "clean_service": False,
    "reports_enabled": True,
}


class SentinelDB:
    def __init__(self, database_url: Optional[str] = None):
        raw_url = database_url or os.getenv("DATABASE_URL", "")
        if raw_url.startswith("postgres://"):
            raw_url = raw_url.replace("postgres://", "postgresql://", 1)
        if raw_url.startswith("postgresql+asyncpg://"):
            raw_url = raw_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        self.database_url = raw_url
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self) -> None:
        if not self.pool:
            self.pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=10)
            await self.ensure_tables()

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()
            self.pool = None

    async def ensure_tables(self) -> None:
        assert self.pool is not None
        async with self.pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS sentinel_known_chats (
                    chat_id BIGINT PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT 'Group',
                    username TEXT DEFAULT '',
                    busiest_day_date TEXT NOT NULL DEFAULT '',
                    busiest_day_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                ALTER TABLE sentinel_known_chats ADD COLUMN IF NOT EXISTS busiest_day_date TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_known_chats ADD COLUMN IF NOT EXISTS busiest_day_count INTEGER NOT NULL DEFAULT 0;

                CREATE TABLE IF NOT EXISTS sentinel_disabled_cmds (
                    chat_id BIGINT NOT NULL,
                    cmd_name TEXT NOT NULL,
                    disabled_by BIGINT,
                    disabled_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, cmd_name)
                );

                CREATE TABLE IF NOT EXISTS sentinel_approved (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    display_name TEXT DEFAULT '',
                    approved_by BIGINT,
                    approved_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_ignored (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    display_name TEXT DEFAULT '',
                    added_by BIGINT,
                    added_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_members (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT 'Member',
                    username TEXT DEFAULT '',
                    legacy_messages INTEGER NOT NULL DEFAULT 0,
                    live_messages INTEGER NOT NULL DEFAULT 0,
                    legacy_rep INTEGER NOT NULL DEFAULT 0,
                    live_rep INTEGER NOT NULL DEFAULT 0,
                    warnings_count INTEGER NOT NULL DEFAULT 0,
                    hate_speech_count INTEGER NOT NULL DEFAULT 0,
                    current_streak INTEGER NOT NULL DEFAULT 0,
                    longest_streak INTEGER NOT NULL DEFAULT 0,
                    last_streak_date TEXT NOT NULL DEFAULT '',
                    manual_tag TEXT NOT NULL DEFAULT '',
                    tag_locked BOOLEAN NOT NULL DEFAULT FALSE,
                    last_applied_tag TEXT NOT NULL DEFAULT '',
                    last_seen TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id)
                );

                ALTER TABLE sentinel_members ADD COLUMN IF NOT EXISTS current_streak INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE sentinel_members ADD COLUMN IF NOT EXISTS longest_streak INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE sentinel_members ADD COLUMN IF NOT EXISTS last_streak_date TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_members ADD COLUMN IF NOT EXISTS manual_tag TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_members ADD COLUMN IF NOT EXISTS tag_locked BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE sentinel_members ADD COLUMN IF NOT EXISTS last_applied_tag TEXT NOT NULL DEFAULT '';

                CREATE TABLE IF NOT EXISTS sentinel_message_logs (
                    id BIGSERIAL PRIMARY KEY,
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    tg_message_id BIGINT,
                    msg_type TEXT NOT NULL DEFAULT 'text',
                    language TEXT NOT NULL DEFAULT 'Unknown',
                    is_hate_speech BOOLEAN NOT NULL DEFAULT FALSE,
                    is_warned BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    UNIQUE (chat_id, tg_message_id)
                );

                CREATE INDEX IF NOT EXISTS idx_sml_chat_time
                    ON sentinel_message_logs (chat_id, created_at DESC);

                CREATE INDEX IF NOT EXISTS idx_sml_chat_user_time
                    ON sentinel_message_logs (chat_id, user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS sentinel_reply_duos (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    target_id BIGINT NOT NULL,
                    target_name TEXT NOT NULL DEFAULT 'Member',
                    reply_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id, target_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_quotes (
                    id BIGSERIAL PRIMARY KEY,
                    chat_id BIGINT NOT NULL,
                    author_id BIGINT NOT NULL DEFAULT 0,
                    author_name TEXT NOT NULL DEFAULT 'Member',
                    quote_text TEXT NOT NULL,
                    saved_by BIGINT NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );

                CREATE INDEX IF NOT EXISTS idx_squotes_chat_time
                    ON sentinel_quotes (chat_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS sentinel_rep_cooldowns (
                    chat_id BIGINT NOT NULL,
                    giver_id BIGINT NOT NULL,
                    last_given_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (chat_id, giver_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_card_prefs (
                    user_id BIGINT PRIMARY KEY,
                    template TEXT NOT NULL DEFAULT 'sentinel_signature',
                    avatar_shape TEXT NOT NULL DEFAULT 'circle',
                    tagline TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                ALTER TABLE sentinel_card_prefs ALTER COLUMN template SET DEFAULT 'sentinel_signature';
                ALTER TABLE sentinel_card_prefs ALTER COLUMN avatar_shape SET DEFAULT 'circle';

                CREATE TABLE IF NOT EXISTS sentinel_chat_settings (
                    chat_id BIGINT PRIMARY KEY,
                    ai_mod_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    blacklist_mode TEXT NOT NULL DEFAULT 'delete',
                    warn_limit INTEGER NOT NULL DEFAULT 3,
                    welcome_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    welcome_text TEXT NOT NULL DEFAULT '',
                    welcome_media_type TEXT NOT NULL DEFAULT '',
                    welcome_media_id TEXT NOT NULL DEFAULT '',
                    clean_welcome BOOLEAN NOT NULL DEFAULT TRUE,
                    last_welcome_msg_id BIGINT DEFAULT NULL,
                    goodbye_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                    goodbye_text TEXT NOT NULL DEFAULT '',
                    goodbye_media_type TEXT NOT NULL DEFAULT '',
                    goodbye_media_id TEXT NOT NULL DEFAULT '',
                    clean_service BOOLEAN NOT NULL DEFAULT FALSE,
                    reports_enabled BOOLEAN NOT NULL DEFAULT TRUE,
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS welcome_enabled BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS welcome_text TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS welcome_media_type TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS welcome_media_id TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS clean_welcome BOOLEAN NOT NULL DEFAULT TRUE;
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS last_welcome_msg_id BIGINT DEFAULT NULL;
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS goodbye_enabled BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS goodbye_text TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS goodbye_media_type TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS goodbye_media_id TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS clean_service BOOLEAN NOT NULL DEFAULT FALSE;
                ALTER TABLE sentinel_chat_settings ADD COLUMN IF NOT EXISTS reports_enabled BOOLEAN NOT NULL DEFAULT TRUE;

                CREATE TABLE IF NOT EXISTS sentinel_locks (
                    chat_id BIGINT NOT NULL,
                    lock_type TEXT NOT NULL,
                    updated_by BIGINT,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, lock_type)
                );

                CREATE TABLE IF NOT EXISTS sentinel_rose_admins (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    display_name TEXT DEFAULT '',
                    granted_by BIGINT,
                    granted_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_fbans (
                    user_id BIGINT PRIMARY KEY,
                    display_name TEXT DEFAULT '',
                    reason TEXT DEFAULT 'Federated ban',
                    banned_by BIGINT,
                    banned_at TIMESTAMPTZ DEFAULT NOW()
                );

                CREATE TABLE IF NOT EXISTS sentinel_blacklist (
                    chat_id BIGINT NOT NULL,
                    word TEXT NOT NULL,
                    added_by BIGINT,
                    added_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, word)
                );

                CREATE TABLE IF NOT EXISTS sentinel_filters (
                    chat_id BIGINT NOT NULL,
                    trigger_word TEXT NOT NULL,
                    reply_text TEXT NOT NULL DEFAULT '',
                    sticker_id TEXT NOT NULL DEFAULT '',
                    react_emoji TEXT NOT NULL DEFAULT '',
                    react_custom_id TEXT NOT NULL DEFAULT '',
                    react_big BOOLEAN NOT NULL DEFAULT FALSE,
                    added_by BIGINT,
                    added_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, trigger_word)
                );

                ALTER TABLE sentinel_filters ADD COLUMN IF NOT EXISTS sticker_id TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_filters ADD COLUMN IF NOT EXISTS react_emoji TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_filters ADD COLUMN IF NOT EXISTS react_custom_id TEXT NOT NULL DEFAULT '';
                ALTER TABLE sentinel_filters ADD COLUMN IF NOT EXISTS react_big BOOLEAN NOT NULL DEFAULT FALSE;

                CREATE TABLE IF NOT EXISTS sentinel_warns (
                    chat_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    last_reason TEXT DEFAULT '',
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_custom_replies (
                    chat_id BIGINT NOT NULL,
                    cmd_name TEXT NOT NULL,
                    text_html TEXT DEFAULT '',
                    sticker_id TEXT DEFAULT '',
                    updated_by BIGINT,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, cmd_name)
                );

                CREATE TABLE IF NOT EXISTS sentinel_info_emojis (
                    chat_id BIGINT NOT NULL,
                    slot TEXT NOT NULL,
                    emoji_html TEXT NOT NULL,
                    PRIMARY KEY (chat_id, slot)
                );
            """)

    # ---------- KNOWN CHATS (MINI APP GROUP SWITCHER) ----------
    async def upsert_chat(self, chat_id: int, title: str, username: str = "") -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_known_chats (chat_id, title, username, updated_at)
                VALUES ($1, $2, $3, NOW())
                ON CONFLICT (chat_id) DO UPDATE SET
                    title = EXCLUDED.title,
                    username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_known_chats.username),
                    updated_at = NOW()
            """, chat_id, title or f"Group {chat_id}", username or "")

    async def list_known_chats(self) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT chat_id, title, username
                FROM sentinel_known_chats
                ORDER BY updated_at DESC
                LIMIT 30
            """)
            if rows:
                return [dict(r) for r in rows]
            fallback = await conn.fetch("SELECT DISTINCT chat_id FROM sentinel_members ORDER BY chat_id LIMIT 20")
            return [{"chat_id": r["chat_id"], "title": f"Group {r['chat_id']}", "username": ""} for r in fallback]

    # ---------- DISABLED COMMANDS (/disable & /enable) ----------
    async def get_disabled_cmds(self, chat_id: int) -> set[str]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT cmd_name FROM sentinel_disabled_cmds WHERE chat_id=$1", chat_id)
            return {r["cmd_name"] for r in rows}

    async def set_cmd_disabled(self, chat_id: int, cmd_name: str, disabled: bool, by_uid: int = 0) -> set[str]:
        c = cmd_name.lower().strip()
        async with self.pool.acquire() as conn:
            if disabled:
                await conn.execute("""
                    INSERT INTO sentinel_disabled_cmds (chat_id, cmd_name, disabled_by, disabled_at)
                    VALUES ($1, $2, $3, NOW())
                    ON CONFLICT (chat_id, cmd_name) DO UPDATE SET disabled_by=$3, disabled_at=NOW()
                """, chat_id, c, by_uid)
            else:
                await conn.execute("DELETE FROM sentinel_disabled_cmds WHERE chat_id=$1 AND cmd_name=$2", chat_id, c)
            rows = await conn.fetch("SELECT cmd_name FROM sentinel_disabled_cmds WHERE chat_id=$1", chat_id)
            return {r["cmd_name"] for r in rows}

    async def set_many_cmds_disabled(self, chat_id: int, cmds: list[str], disabled: bool, by_uid: int = 0) -> set[str]:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for cmd in cmds:
                    c = cmd.lower().strip()
                    if disabled:
                        await conn.execute("""
                            INSERT INTO sentinel_disabled_cmds (chat_id, cmd_name, disabled_by, disabled_at)
                            VALUES ($1, $2, $3, NOW())
                            ON CONFLICT (chat_id, cmd_name) DO NOTHING
                        """, chat_id, c, by_uid)
                    else:
                        await conn.execute("DELETE FROM sentinel_disabled_cmds WHERE chat_id=$1 AND cmd_name=$2", chat_id, c)
            rows = await conn.fetch("SELECT cmd_name FROM sentinel_disabled_cmds WHERE chat_id=$1", chat_id)
            return {r["cmd_name"] for r in rows}

    async def clear_disabled_cmds(self, chat_id: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM sentinel_disabled_cmds WHERE chat_id=$1", chat_id)

    # ---------- MANUAL TAG PROTECTION & AUTO-TAG STATE ----------
    async def set_member_tag_state(self, chat_id: int, user_id: int, display_name: str, tag: str, locked: bool) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_members (chat_id, user_id, display_name, manual_tag, tag_locked, last_applied_tag, last_seen)
                VALUES ($1, $2, $3, $4, $5, $4, NOW())
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    manual_tag = $4,
                    tag_locked = $5,
                    last_applied_tag = CASE WHEN $5 THEN $4 ELSE '' END
            """, chat_id, user_id, display_name or f"User {user_id}", tag, locked)

    async def set_last_applied_tag(self, chat_id: int, user_id: int, tag: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                "UPDATE sentinel_members SET last_applied_tag=$3 WHERE chat_id=$1 AND user_id=$2",
                chat_id, user_id, tag,
            )

    # ---------- REPLY DUOS, QUOTES, INSIGHTS, CHRONICLE & PULSE ----------
    async def record_reply_interaction(self, chat_id: int, user_id: int, target_id: int, target_name: str) -> None:
        if user_id == target_id:
            return
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_reply_duos (chat_id, user_id, target_id, target_name, reply_count, updated_at)
                VALUES ($1, $2, $3, $4, 1, NOW())
                ON CONFLICT (chat_id, user_id, target_id) DO UPDATE SET
                    target_name = COALESCE(NULLIF(EXCLUDED.target_name, ''), sentinel_reply_duos.target_name),
                    reply_count = sentinel_reply_duos.reply_count + 1,
                    updated_at = NOW()
            """, chat_id, user_id, target_id, (target_name or "Member")[:64])

    async def add_quote(self, chat_id: int, author_id: int, author_name: str, quote_text: str, saved_by: int) -> int:
        async with self.pool.acquire() as conn:
            qid = await conn.fetchval("""
                INSERT INTO sentinel_quotes (chat_id, author_id, author_name, quote_text, saved_by)
                VALUES ($1, $2, $3, $4, $5)
                RETURNING id
            """, chat_id, author_id, (author_name or "Member")[:64], quote_text.strip()[:360], saved_by)
            return int(qid)

    async def list_quotes(self, chat_id: int, limit: int = 20) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, author_id, author_name, quote_text, created_at
                FROM sentinel_quotes
                WHERE chat_id=$1
                ORDER BY created_at DESC
                LIMIT $2
            """, chat_id, limit)
            out = []
            for r in rows:
                d = dict(r)
                dt = d.get("created_at")
                d["created_at"] = dt.astimezone(IST).strftime("%d %b %Y") if isinstance(dt, datetime) else ""
                out.append(d)
            return out

    async def delete_quote(self, chat_id: int, quote_id: int) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM sentinel_quotes WHERE chat_id=$1 AND id=$2", chat_id, quote_id)
            return res.endswith("1")

    async def get_member_insights(self, chat_id: int, user_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            # 1. Next Rival on All-Time Leaderboard
            rival_row = await conn.fetchrow("""
                WITH ranked AS (
                    SELECT m.user_id, m.display_name AS name,
                           (m.legacy_messages + m.live_messages) AS total_messages,
                           RANK() OVER (ORDER BY (m.legacy_messages + m.live_messages) DESC) AS rank
                    FROM sentinel_members m
                    LEFT JOIN sentinel_ignored i ON i.chat_id = m.chat_id AND i.user_id = m.user_id
                    WHERE m.chat_id = $1 AND i.user_id IS NULL
                ),
                me AS (
                    SELECT COALESCE((SELECT total_messages FROM ranked WHERE user_id = $2), 0) AS my_msgs
                )
                SELECT r.user_id, r.name, r.rank, r.total_messages,
                       GREATEST(1, (r.total_messages - me.my_msgs))::int AS gap
                FROM ranked r, me
                WHERE r.user_id <> $2 AND r.total_messages > me.my_msgs
                ORDER BY r.total_messages ASC
                LIMIT 1
            """, chat_id, user_id)

            # 2. Peak Activity Archetype (IST)
            peak_row = await conn.fetchrow("""
                SELECT EXTRACT(HOUR FROM (created_at AT TIME ZONE 'Asia/Kolkata'))::int AS hr,
                       COUNT(*)::int AS cnt
                FROM sentinel_message_logs
                WHERE chat_id=$1 AND user_id=$2 AND created_at >= NOW() - INTERVAL '30 days'
                GROUP BY hr
                ORDER BY cnt DESC
                LIMIT 1
            """, chat_id, user_id)

            if peak_row is not None:
                hr = int(peak_row["hr"])
                if hr < 5:
                    archetype = {"icon": "🌙", "label": "Night Owl", "window": "12 AM – 5 AM IST"}
                elif hr < 12:
                    archetype = {"icon": "🌅", "label": "Dawn Grinder", "window": "5 AM – 12 PM IST"}
                elif hr < 18:
                    archetype = {"icon": "☀️", "label": "Daytime Core", "window": "12 PM – 6 PM IST"}
                else:
                    archetype = {"icon": "⚡", "label": "Prime-Time", "window": "6 PM – 12 AM IST"}
            else:
                archetype = {"icon": "✨", "label": "Rising", "window": "IST Active"}

            # 3. Top Duo
            duo_row = await conn.fetchrow("""
                SELECT target_id, target_name, reply_count
                FROM sentinel_reply_duos
                WHERE chat_id=$1 AND user_id=$2
                ORDER BY reply_count DESC
                LIMIT 1
            """, chat_id, user_id)

            return {
                "rival": dict(rival_row) if rival_row else None,
                "archetype": archetype,
                "top_duo": dict(duo_row) if duo_row else None,
            }

    async def get_chronicle(self, chat_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            chat_row = await conn.fetchrow(
                "SELECT busiest_day_date, busiest_day_count FROM sentinel_known_chats WHERE chat_id=$1", chat_id
            )
            live_busy = await conn.fetchrow("""
                SELECT TO_CHAR(created_at AT TIME ZONE 'Asia/Kolkata', 'YYYY-MM-DD') AS dt,
                       COUNT(*)::int AS cnt
                FROM sentinel_message_logs
                WHERE chat_id=$1
                GROUP BY dt
                ORDER BY cnt DESC
                LIMIT 1
            """, chat_id)

            b_date = (chat_row["busiest_day_date"] if chat_row else "") or ""
            b_cnt = int(chat_row["busiest_day_count"] if chat_row else 0)
            if live_busy and int(live_busy["cnt"]) > b_cnt:
                b_date = live_busy["dt"]
                b_cnt = int(live_busy["cnt"])

            climber = await conn.fetchrow("""
                SELECT l.user_id,
                       COALESCE(m.display_name, 'Member') AS name,
                       COUNT(*)::int AS weekly_msgs
                FROM sentinel_message_logs l
                LEFT JOIN sentinel_members m ON m.chat_id = l.chat_id AND m.user_id = l.user_id
                LEFT JOIN sentinel_ignored i ON i.chat_id = l.chat_id AND i.user_id = l.user_id
                WHERE l.chat_id=$1 AND l.created_at >= NOW() - INTERVAL '7 days' AND i.user_id IS NULL
                GROUP BY l.user_id, m.display_name
                ORDER BY weekly_msgs DESC
                LIMIT 1
            """, chat_id)

            hall = await conn.fetch("""
                SELECT m.user_id, m.display_name AS name, m.longest_streak, m.current_streak
                FROM sentinel_members m
                LEFT JOIN sentinel_ignored i ON i.chat_id = m.chat_id AND i.user_id = m.user_id
                WHERE m.chat_id=$1 AND i.user_id IS NULL AND m.longest_streak > 0
                ORDER BY m.longest_streak DESC, m.current_streak DESC
                LIMIT 5
            """, chat_id)

        quotes = await self.list_quotes(chat_id, limit=20)
        return {
            "busiest_day": {"date": b_date, "count": b_cnt},
            "fastest_climber": dict(climber) if climber else None,
            "streak_hall": [dict(r) for r in hall],
            "quotes": quotes,
        }

    async def get_group_pulse(self, chat_id: int) -> dict[str, Any]:
        since_today = self._period_start_utc("daily")
        async with self.pool.acquire() as conn:
            recent = await conn.fetchrow("""
                SELECT COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '10 minutes')::int AS m10,
                       COUNT(DISTINCT user_id) FILTER (WHERE created_at >= NOW() - INTERVAL '30 minutes')::int AS act30,
                       COUNT(*) FILTER (WHERE created_at >= $2)::int AS tot_today,
                       COUNT(*) FILTER (WHERE created_at >= $2 AND (is_warned OR is_hate_speech))::int AS flag_today
                FROM sentinel_message_logs
                WHERE chat_id=$1 AND created_at >= LEAST($2, NOW() - INTERVAL '30 minutes')
            """, chat_id, since_today)

        m10 = int(recent["m10"]) if recent else 0
        act30 = int(recent["act30"]) if recent else 0
        tot = int(recent["tot_today"]) if recent else 0
        flagged = int(recent["flag_today"]) if recent else 0
        health_pct = 100 if tot == 0 else max(0, min(100, round(((tot - flagged) / tot) * 100)))
        return {
            "velocity_per_min": round(m10 / 10.0, 1),
            "active_30m": act30,
            "health_pct": health_pct,
        }

    # ---------- CHAT HISTORY BULK IMPORT (result.json) ----------
    async def bulk_import_members(
        self,
        chat_id: int,
        rows: list[dict[str, Any]],
        *,
        busiest_day: Optional[dict[str, Any]] = None,
        duos: Optional[list[dict[str, Any]]] = None,
    ) -> int:
        count = 0
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                for r in rows:
                    uid = int(r["user_id"])
                    name = (r.get("name") or f"User {uid}")[:64]
                    msgs = max(0, int(r.get("messages", 0)))
                    cur_s = max(0, int(r.get("current_streak", 0)))
                    max_s = max(cur_s, int(r.get("longest_streak", cur_s)))
                    last_d = str(r.get("last_date") or "")[:10]
                    await conn.execute("""
                        INSERT INTO sentinel_members (
                            chat_id, user_id, display_name, legacy_messages,
                            current_streak, longest_streak, last_streak_date, last_seen
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
                        ON CONFLICT (chat_id, user_id) DO UPDATE SET
                            display_name = COALESCE(NULLIF(EXCLUDED.display_name, ''), sentinel_members.display_name),
                            legacy_messages = GREATEST(sentinel_members.legacy_messages, EXCLUDED.legacy_messages),
                            current_streak = GREATEST(sentinel_members.current_streak, EXCLUDED.current_streak),
                            longest_streak = GREATEST(sentinel_members.longest_streak, EXCLUDED.longest_streak),
                            last_streak_date = CASE
                                WHEN EXCLUDED.last_streak_date > sentinel_members.last_streak_date
                                THEN EXCLUDED.last_streak_date
                                ELSE sentinel_members.last_streak_date
                            END
                    """, chat_id, uid, name, msgs, cur_s, max_s, last_d)
                    count += 1

                if busiest_day and busiest_day.get("date") and int(busiest_day.get("count", 0)) > 0:
                    b_date = str(busiest_day["date"])[:10]
                    b_cnt = int(busiest_day["count"])
                    await conn.execute("""
                        INSERT INTO sentinel_known_chats (chat_id, title, busiest_day_date, busiest_day_count, updated_at)
                        VALUES ($1, $2, $3, $4, NOW())
                        ON CONFLICT (chat_id) DO UPDATE SET
                            busiest_day_date = CASE
                                WHEN EXCLUDED.busiest_day_count >= sentinel_known_chats.busiest_day_count
                                THEN EXCLUDED.busiest_day_date ELSE sentinel_known_chats.busiest_day_date END,
                            busiest_day_count = GREATEST(sentinel_known_chats.busiest_day_count, EXCLUDED.busiest_day_count)
                    """, chat_id, f"Group {chat_id}", b_date, b_cnt)

                if duos:
                    for d in duos[:1500]:
                        u1 = int(d["user_id"])
                        u2 = int(d["target_id"])
                        if u1 == u2:
                            continue
                        tname = (d.get("target_name") or f"User {u2}")[:64]
                        rc = max(1, int(d.get("count", 1)))
                        await conn.execute("""
                            INSERT INTO sentinel_reply_duos (chat_id, user_id, target_id, target_name, reply_count, updated_at)
                            VALUES ($1, $2, $3, $4, $5, NOW())
                            ON CONFLICT (chat_id, user_id, target_id) DO UPDATE SET
                                target_name = COALESCE(NULLIF(EXCLUDED.target_name, ''), sentinel_reply_duos.target_name),
                                reply_count = GREATEST(sentinel_reply_duos.reply_count, EXCLUDED.reply_count),
                                updated_at = NOW()
                        """, chat_id, u1, u2, tname, rc)
        return count

    # ---------- GROUP LOCKS (/lock & /unlock) ----------
    async def get_locks(self, chat_id: int) -> set[str]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT lock_type FROM sentinel_locks WHERE chat_id=$1", chat_id)
            return {r["lock_type"] for r in rows}

    async def set_lock(self, chat_id: int, lock_type: str, locked: bool, updated_by: int = 0) -> set[str]:
        lt = lock_type.lower().strip()
        async with self.pool.acquire() as conn:
            if locked:
                await conn.execute("""
                    INSERT INTO sentinel_locks (chat_id, lock_type, updated_by, updated_at)
                    VALUES ($1, $2, $3, NOW())
                    ON CONFLICT (chat_id, lock_type) DO UPDATE SET updated_by=$3, updated_at=NOW()
                """, chat_id, lt, updated_by)
            else:
                await conn.execute("DELETE FROM sentinel_locks WHERE chat_id=$1 AND lock_type=$2", chat_id, lt)
            rows = await conn.fetch("SELECT lock_type FROM sentinel_locks WHERE chat_id=$1", chat_id)
            return {r["lock_type"] for r in rows}

    async def clear_locks(self, chat_id: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM sentinel_locks WHERE chat_id=$1", chat_id)

    # ---------- CUSTOM COMMAND REPLIES (/change) ----------
    async def get_custom_reply(self, chat_id: int, cmd_name: str) -> Optional[dict[str, str]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT text_html, sticker_id FROM sentinel_custom_replies WHERE chat_id=$1 AND cmd_name=$2",
                chat_id, cmd_name.lower(),
            )
            return dict(row) if row else None

    async def set_custom_reply(
        self, chat_id: int, cmd_name: str, text_html: Optional[str], sticker_id: Optional[str], updated_by: int
    ) -> dict[str, str]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                INSERT INTO sentinel_custom_replies (chat_id, cmd_name, text_html, sticker_id, updated_by, updated_at)
                VALUES ($1, $2, COALESCE($3, ''), COALESCE($4, ''), $5, NOW())
                ON CONFLICT (chat_id, cmd_name) DO UPDATE SET
                    text_html = COALESCE($3, sentinel_custom_replies.text_html),
                    sticker_id = COALESCE($4, sentinel_custom_replies.sticker_id),
                    updated_by = $5,
                    updated_at = NOW()
                RETURNING text_html, sticker_id
            """, chat_id, cmd_name.lower(), text_html, sticker_id, updated_by)
            return dict(row)

    async def delete_custom_reply(self, chat_id: int, cmd_name: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "DELETE FROM sentinel_custom_replies WHERE chat_id=$1 AND cmd_name=$2", chat_id, cmd_name.lower()
            )
            return res.endswith("1")

    async def list_custom_replies(self, chat_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT cmd_name, text_html, sticker_id FROM sentinel_custom_replies WHERE chat_id=$1 ORDER BY cmd_name ASC",
                chat_id,
            )
            return [dict(r) for r in rows]

    # ---------- CUSTOM /info PREMIUM EMOJI SLOTS ----------
    async def get_info_emojis(self, chat_id: int) -> dict[str, str]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT slot, emoji_html FROM sentinel_info_emojis WHERE chat_id=$1", chat_id)
            return {r["slot"]: r["emoji_html"] for r in rows}

    async def set_info_emoji(self, chat_id: int, slot: str, emoji_html: str) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_info_emojis (chat_id, slot, emoji_html)
                VALUES ($1, $2, $3)
                ON CONFLICT (chat_id, slot) DO UPDATE SET emoji_html = EXCLUDED.emoji_html
            """, chat_id, slot.lower(), emoji_html)

    async def reset_info_emojis(self, chat_id: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM sentinel_info_emojis WHERE chat_id=$1", chat_id)

    # ---------- USERNAME LOOKUP ----------
    async def find_user_by_username(self, chat_id: int, username: str) -> Optional[dict[str, Any]]:
        clean = username.lstrip("@").strip().lower()
        if not clean:
            return None
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT user_id, display_name, username FROM sentinel_members
                WHERE chat_id=$1 AND LOWER(username)=$2 LIMIT 1
            """, chat_id, clean)
            if not row:
                row = await conn.fetchrow("""
                    SELECT user_id, display_name, username FROM sentinel_members
                    WHERE LOWER(username)=$1 ORDER BY last_seen DESC LIMIT 1
                """, clean)
            return dict(row) if row else None

    # ---------- CARD CUSTOMIZATION ----------
    async def get_card_prefs(self, user_id: int) -> dict[str, str]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT template, avatar_shape, tagline FROM sentinel_card_prefs WHERE user_id=$1", user_id
            )
            if not row:
                return {"template": "sentinel_signature", "avatar_shape": "circle", "tagline": ""}
            d = dict(row)
            if d.get("template") == "midnight_violet":
                d["template"] = "sentinel_signature"
            return d

    async def set_card_prefs(
        self,
        user_id: int,
        template: Optional[str] = None,
        avatar_shape: Optional[str] = None,
        tagline: Optional[str] = None,
    ) -> dict[str, str]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                INSERT INTO sentinel_card_prefs (user_id, template, avatar_shape, tagline, updated_at)
                VALUES ($1, COALESCE($2, 'sentinel_signature'), COALESCE($3, 'circle'), COALESCE($4, ''), NOW())
                ON CONFLICT (user_id) DO UPDATE SET
                    template = COALESCE($2, sentinel_card_prefs.template),
                    avatar_shape = COALESCE($3, sentinel_card_prefs.avatar_shape),
                    tagline = COALESCE($4, sentinel_card_prefs.tagline),
                    updated_at = NOW()
                RETURNING template, avatar_shape, tagline
            """, user_id, template, avatar_shape, tagline)
            return dict(row)

    # ---------- CHAT SETTINGS ----------
    async def get_chat_settings(self, chat_id: int) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT ai_mod_enabled, blacklist_mode, warn_limit,
                       welcome_enabled, welcome_text, welcome_media_type, welcome_media_id,
                       clean_welcome, last_welcome_msg_id,
                       goodbye_enabled, goodbye_text, goodbye_media_type, goodbye_media_id,
                       clean_service, reports_enabled
                FROM sentinel_chat_settings WHERE chat_id=$1
            """, chat_id)
            if not row:
                return dict(DEFAULT_CHAT_SETTINGS)
            merged = dict(DEFAULT_CHAT_SETTINGS)
            merged.update(dict(row))
            return merged

    async def update_chat_settings(self, chat_id: int, **kwargs: Any) -> dict[str, Any]:
        allowed = set(DEFAULT_CHAT_SETTINGS.keys())
        updates = {
            k: v for k, v in kwargs.items()
            if k in allowed and v is not _UNSET and (v is not None or k == "last_welcome_msg_id")
        }
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO sentinel_chat_settings (chat_id) VALUES ($1) ON CONFLICT (chat_id) DO NOTHING", chat_id
            )
            if updates:
                sets = [f"{col} = ${idx}" for idx, col in enumerate(updates.keys(), start=2)]
                sets.append("updated_at = NOW()")
                await conn.execute(
                    f"UPDATE sentinel_chat_settings SET {', '.join(sets)} WHERE chat_id = $1",
                    chat_id, *updates.values(),
                )
        return await self.get_chat_settings(chat_id)

    # ---------- OWNER-APPROVED ROSE ADMINS ----------
    async def grant_rose_admin(self, chat_id: int, user_id: int, display_name: str, granted_by: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_rose_admins (chat_id, user_id, display_name, granted_by)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    display_name = EXCLUDED.display_name, granted_by = EXCLUDED.granted_by, granted_at = NOW()
            """, chat_id, user_id, display_name, granted_by)

    async def revoke_rose_admin(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM sentinel_rose_admins WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return res.endswith("1")

    async def is_rose_admin(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("SELECT 1 FROM sentinel_rose_admins WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return val is not None

    async def list_rose_admins(self, chat_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT user_id, display_name, granted_at FROM sentinel_rose_admins WHERE chat_id=$1 ORDER BY granted_at DESC",
                chat_id,
            )
            return [dict(r) for r in rows]

    # ---------- FEDERATION BANS (/fban) ----------
    async def add_fban(self, user_id: int, display_name: str, reason: str, banned_by: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_fbans (user_id, display_name, reason, banned_by, banned_at)
                VALUES ($1, $2, $3, $4, NOW())
                ON CONFLICT (user_id) DO UPDATE SET
                    display_name = EXCLUDED.display_name, reason = EXCLUDED.reason, banned_by = EXCLUDED.banned_by, banned_at = NOW()
            """, user_id, display_name, reason or "Federated ban", banned_by)

    async def remove_fban(self, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM sentinel_fbans WHERE user_id=$1", user_id)
            return res.endswith("1")

    async def get_fban(self, user_id: int) -> Optional[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM sentinel_fbans WHERE user_id=$1", user_id)
            return dict(row) if row else None

    async def list_fbans(self, limit: int = 30) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT user_id, display_name, reason, banned_at FROM sentinel_fbans ORDER BY banned_at DESC LIMIT $1",
                limit,
            )
            return [dict(r) for r in rows]

    # ---------- WORD BLACKLIST ----------
    async def add_blacklist_word(self, chat_id: int, word: str, added_by: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_blacklist (chat_id, word, added_by)
                VALUES ($1, $2, $3) ON CONFLICT (chat_id, word) DO NOTHING
            """, chat_id, word.lower().strip(), added_by)

    async def remove_blacklist_word(self, chat_id: int, word: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "DELETE FROM sentinel_blacklist WHERE chat_id=$1 AND word=$2", chat_id, word.lower().strip()
            )
            return res.endswith("1")

    async def list_blacklist_words(self, chat_id: int) -> list[str]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("SELECT word FROM sentinel_blacklist WHERE chat_id=$1 ORDER BY word ASC", chat_id)
            return [r["word"] for r in rows]

    # ---------- CUSTOM WORD FILTERS & REACTIONS ----------
    async def get_filter(self, chat_id: int, trigger_word: str) -> Optional[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT trigger_word, reply_text, sticker_id, react_emoji, react_custom_id, react_big
                FROM sentinel_filters WHERE chat_id=$1 AND trigger_word=$2
            """, chat_id, trigger_word.lower().strip())
            return dict(row) if row else None

    async def upsert_filter(
        self,
        chat_id: int,
        trigger_word: str,
        *,
        reply_text: Optional[str] = None,
        sticker_id: Optional[str] = None,
        react_emoji: Optional[str] = None,
        react_custom_id: Optional[str] = None,
        react_big: Optional[bool] = None,
        added_by: int = 0,
    ) -> dict[str, Any]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                INSERT INTO sentinel_filters (
                    chat_id, trigger_word, reply_text, sticker_id,
                    react_emoji, react_custom_id, react_big, added_by, added_at
                )
                VALUES (
                    $1, $2, COALESCE($3, ''), COALESCE($4, ''),
                    COALESCE($5, ''), COALESCE($6, ''), COALESCE($7, FALSE), $8, NOW()
                )
                ON CONFLICT (chat_id, trigger_word) DO UPDATE SET
                    reply_text = COALESCE($3, sentinel_filters.reply_text),
                    sticker_id = COALESCE($4, sentinel_filters.sticker_id),
                    react_emoji = COALESCE($5, sentinel_filters.react_emoji),
                    react_custom_id = COALESCE($6, sentinel_filters.react_custom_id),
                    react_big = COALESCE($7, sentinel_filters.react_big),
                    added_by = $8, added_at = NOW()
                RETURNING trigger_word, reply_text, sticker_id, react_emoji, react_custom_id, react_big
            """, chat_id, trigger_word.lower().strip(), reply_text, sticker_id, react_emoji, react_custom_id, react_big, added_by)
            return dict(row)

    async def add_filter(self, chat_id: int, trigger_word: str, reply_text: str, added_by: int) -> None:
        await self.upsert_filter(chat_id, trigger_word, reply_text=reply_text, added_by=added_by)

    async def remove_filter(self, chat_id: int, trigger_word: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "DELETE FROM sentinel_filters WHERE chat_id=$1 AND trigger_word=$2", chat_id, trigger_word.lower().strip()
            )
            return res.endswith("1")

    async def list_filters(self, chat_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT trigger_word, reply_text, sticker_id, react_emoji, react_custom_id, react_big
                FROM sentinel_filters WHERE chat_id=$1 ORDER BY trigger_word ASC
            """, chat_id)
            return [dict(r) for r in rows]

    # ---------- MANUAL WARNS ----------
    async def get_manual_warns(self, chat_id: int, user_id: int) -> int:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("SELECT count FROM sentinel_warns WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return int(val or 0)

    async def add_manual_warn(self, chat_id: int, user_id: int, reason: str) -> int:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("""
                INSERT INTO sentinel_warns (chat_id, user_id, count, last_reason, updated_at)
                VALUES ($1, $2, 1, $3, NOW())
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    count = sentinel_warns.count + 1, last_reason = EXCLUDED.last_reason, updated_at = NOW()
                RETURNING count
            """, chat_id, user_id, reason or "")
            return int(val)

    async def decrement_manual_warn(self, chat_id: int, user_id: int) -> int:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("""
                UPDATE sentinel_warns
                SET count = GREATEST(0, count - 1), updated_at = NOW()
                WHERE chat_id=$1 AND user_id=$2
                RETURNING count
            """, chat_id, user_id)
            rem = int(val or 0)
            if rem <= 0:
                await conn.execute("DELETE FROM sentinel_warns WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
                return 0
            return rem

    async def reset_manual_warns(self, chat_id: int, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM sentinel_warns WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)

    # ---------- WHITELIST (/approve) & IGNORE (/ignore) ----------
    async def approve_user(self, chat_id: int, user_id: int, display_name: str, approved_by: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_approved (chat_id, user_id, display_name, approved_by)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (chat_id, user_id)
                DO UPDATE SET display_name = EXCLUDED.display_name, approved_by = EXCLUDED.approved_by, approved_at = NOW()
            """, chat_id, user_id, display_name, approved_by)

    async def unapprove_user(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM sentinel_approved WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return res.endswith("1")

    async def is_approved(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("SELECT 1 FROM sentinel_approved WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return val is not None

    async def list_approved(self, chat_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT a.user_id,
                       COALESCE(NULLIF(m.display_name, ''), NULLIF(a.display_name, ''), 'User ' || a.user_id::text) AS name,
                       COALESCE(m.username, '') AS username, a.approved_at
                FROM sentinel_approved a
                LEFT JOIN sentinel_members m ON m.chat_id = a.chat_id AND m.user_id = a.user_id
                WHERE a.chat_id = $1 ORDER BY a.approved_at DESC
            """, chat_id)
            return [dict(r) for r in rows]

    async def ignore_user(self, chat_id: int, user_id: int, display_name: str, added_by: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_ignored (chat_id, user_id, display_name, added_by)
                VALUES ($1, $2, $3, $4) ON CONFLICT (chat_id, user_id) DO NOTHING
            """, chat_id, user_id, display_name, added_by)

    async def unignore_user(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM sentinel_ignored WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return res.endswith("1")

    async def is_ignored(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("SELECT 1 FROM sentinel_ignored WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return val is not None

    # ---------- LIVE MESSAGE + IST STREAK LOGGING ----------
    async def record_live_message(
        self,
        chat_id: int,
        user_id: int,
        display_name: str,
        username: str,
        tg_message_id: int,
        msg_type: str = "text",
        language: str = "Unknown",
        is_hate_speech: bool = False,
        is_warned: bool = False,
    ) -> None:
        now_ist = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        yest_str = (now_ist - timedelta(days=1)).strftime("%Y-%m-%d")

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO sentinel_members (
                        chat_id, user_id, display_name, username, live_messages,
                        warnings_count, hate_speech_count,
                        current_streak, longest_streak, last_streak_date, last_seen
                    )
                    VALUES ($1, $2, $3, $4, 1, $5, $6, 1, 1, $7, NOW())
                    ON CONFLICT (chat_id, user_id) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_members.username),
                        live_messages = sentinel_members.live_messages + 1,
                        warnings_count = sentinel_members.warnings_count + $5,
                        hate_speech_count = sentinel_members.hate_speech_count + $6,
                        current_streak = CASE
                            WHEN sentinel_members.last_streak_date = $7 THEN sentinel_members.current_streak
                            WHEN sentinel_members.last_streak_date = $8 THEN sentinel_members.current_streak + 1
                            ELSE 1
                        END,
                        longest_streak = GREATEST(
                            sentinel_members.longest_streak,
                            CASE
                                WHEN sentinel_members.last_streak_date = $7 THEN sentinel_members.current_streak
                                WHEN sentinel_members.last_streak_date = $8 THEN sentinel_members.current_streak + 1
                                ELSE 1
                            END
                        ),
                        last_streak_date = $7,
                        last_seen = NOW()
                """, chat_id, user_id, display_name, username or "", 1 if is_warned else 0, 1 if is_hate_speech else 0, today_str, yest_str)

                await conn.execute("""
                    INSERT INTO sentinel_message_logs (
                        chat_id, user_id, tg_message_id, msg_type, language, is_hate_speech, is_warned
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (chat_id, tg_message_id) DO NOTHING
                """, chat_id, user_id, tg_message_id, msg_type, language, is_hate_speech, is_warned)

    # ---------- REPUTATION & LEGACY STATS ----------
    async def give_rep(
        self, chat_id: int, giver_id: int, target_id: int, target_name: str, target_username: str, cooldown_hours: int = 6
    ) -> tuple[bool, int, int]:
        now = datetime.now(timezone.utc)
        async with self.pool.acquire() as conn:
            last_given = await conn.fetchval(
                "SELECT last_given_at FROM sentinel_rep_cooldowns WHERE chat_id=$1 AND giver_id=$2", chat_id, giver_id
            )
            if last_given is not None:
                delta = now - last_given
                limit = timedelta(hours=cooldown_hours)
                if delta < limit:
                    mins = max(1, int((limit - delta).total_seconds() // 60))
                    return False, 0, mins

            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO sentinel_rep_cooldowns (chat_id, giver_id, last_given_at)
                    VALUES ($1, $2, NOW())
                    ON CONFLICT (chat_id, giver_id) DO UPDATE SET last_given_at = NOW()
                """, chat_id, giver_id)
                row = await conn.fetchrow("""
                    INSERT INTO sentinel_members (chat_id, user_id, display_name, username, live_rep)
                    VALUES ($1, $2, $3, $4, 1)
                    ON CONFLICT (chat_id, user_id) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_members.username),
                        live_rep = sentinel_members.live_rep + 1
                    RETURNING (legacy_rep + live_rep) AS total_rep
                """, chat_id, target_id, target_name, target_username or "")
                return True, int(row["total_rep"]), 0

    async def set_legacy_stats(
        self,
        chat_id: int,
        user_id: int,
        display_name: str,
        username: str,
        legacy_messages: Optional[int] = None,
        legacy_rep: Optional[int] = None,
    ) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_members (chat_id, user_id, display_name, username, legacy_messages, legacy_rep)
                VALUES ($1, $2, $3, $4, COALESCE($5, 0), COALESCE($6, 0))
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    display_name = COALESCE(NULLIF(EXCLUDED.display_name, ''), sentinel_members.display_name),
                    username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_members.username),
                    legacy_messages = COALESCE($5, sentinel_members.legacy_messages),
                    legacy_rep = COALESCE($6, sentinel_members.legacy_rep)
            """, chat_id, user_id, display_name, username or "", legacy_messages, legacy_rep)

    # ---------- LEADERBOARDS & RANK ----------
    def _period_start_utc(self, period: str) -> Optional[datetime]:
        now_ist = datetime.now(IST)
        start_day = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
        if period == "daily":
            return start_day.astimezone(timezone.utc)
        if period == "weekly":
            return (start_day - timedelta(days=start_day.weekday())).astimezone(timezone.utc)
        if period == "monthly":
            return start_day.replace(day=1).astimezone(timezone.utc)
        return None

    async def get_leaderboard(self, chat_id: int, period: str = "all", limit: int = 10) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            if period == "streaks":
                rows = await conn.fetch("""
                    SELECT m.user_id, m.display_name AS name, m.username,
                           (m.legacy_messages + m.live_messages) AS total_messages,
                           (m.legacy_rep + m.live_rep) AS rep,
                           m.current_streak AS score, m.longest_streak
                    FROM sentinel_members m
                    LEFT JOIN sentinel_ignored i ON i.chat_id = m.chat_id AND i.user_id = m.user_id
                    WHERE m.chat_id = $1 AND i.user_id IS NULL AND m.current_streak > 0
                    ORDER BY m.current_streak DESC, total_messages DESC
                    LIMIT $2
                """, chat_id, limit)
            elif period == "rep":
                rows = await conn.fetch("""
                    SELECT m.user_id, m.display_name AS name, m.username,
                           (m.legacy_messages + m.live_messages) AS total_messages,
                           (m.legacy_rep + m.live_rep) AS score
                    FROM sentinel_members m
                    LEFT JOIN sentinel_ignored i ON i.chat_id = m.chat_id AND i.user_id = m.user_id
                    WHERE m.chat_id = $1 AND i.user_id IS NULL AND (m.legacy_rep + m.live_rep) > 0
                    ORDER BY score DESC, total_messages DESC
                    LIMIT $2
                """, chat_id, limit)
            elif period in ("daily", "weekly", "monthly"):
                since_utc = self._period_start_utc(period)
                rows = await conn.fetch("""
                    SELECT l.user_id,
                           COALESCE(m.display_name, 'Member') AS name,
                           COALESCE(m.username, '') AS username,
                           COALESCE(m.legacy_messages + m.live_messages, COUNT(*)) AS total_messages,
                           COALESCE(m.legacy_rep + m.live_rep, 0) AS rep,
                           COUNT(*)::int AS score
                    FROM sentinel_message_logs l
                    LEFT JOIN sentinel_members m ON m.chat_id = l.chat_id AND m.user_id = l.user_id
                    LEFT JOIN sentinel_ignored i ON i.chat_id = l.chat_id AND i.user_id = l.user_id
                    WHERE l.chat_id = $1 AND l.created_at >= $2 AND i.user_id IS NULL
                    GROUP BY l.user_id, m.display_name, m.username, m.legacy_messages, m.live_messages, m.legacy_rep, m.live_rep
                    ORDER BY score DESC
                    LIMIT $3
                """, chat_id, since_utc, limit)
            else:
                rows = await conn.fetch("""
                    SELECT m.user_id, m.display_name AS name, m.username,
                           (m.legacy_messages + m.live_messages) AS total_messages,
                           (m.legacy_rep + m.live_rep) AS rep,
                           m.current_streak,
                           (m.legacy_messages + m.live_messages) AS score
                    FROM sentinel_members m
                    LEFT JOIN sentinel_ignored i ON i.chat_id = m.chat_id AND i.user_id = m.user_id
                    WHERE m.chat_id = $1 AND i.user_id IS NULL AND (m.legacy_messages + m.live_messages) > 0
                    ORDER BY score DESC
                    LIMIT $2
                """, chat_id, limit)

            results = []
            for idx, r in enumerate(rows, 1):
                d = dict(r)
                lvl = calc_level(d["total_messages"])
                d["rank"] = idx
                d["level"] = lvl["level"]
                d["rep"] = d.get("rep", d["score"] if period == "rep" else 0)
                results.append(d)
            return results

    async def get_user_rank(self, chat_id: int, user_id: int) -> Optional[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                WITH ranked AS (
                    SELECT m.user_id, m.display_name AS name, m.username,
                           (m.legacy_messages + m.live_messages) AS total_messages,
                           (m.legacy_rep + m.live_rep) AS rep,
                           m.warnings_count,
                           m.current_streak,
                           m.longest_streak,
                           m.manual_tag,
                           m.tag_locked,
                           m.last_applied_tag,
                           RANK() OVER (ORDER BY (m.legacy_messages + m.live_messages) DESC) AS rank,
                           RANK() OVER (ORDER BY m.current_streak DESC) AS streak_rank,
                           COUNT(*) OVER () AS total_members
                    FROM sentinel_members m
                    LEFT JOIN sentinel_ignored i ON i.chat_id = m.chat_id AND i.user_id = m.user_id
                    WHERE m.chat_id = $1 AND i.user_id IS NULL
                )
                SELECT * FROM ranked WHERE user_id = $2
            """, chat_id, user_id)
            if not row:
                return None
            global_msgs = await conn.fetchval(
                "SELECT COALESCE(SUM(legacy_messages + live_messages), 0) FROM sentinel_members WHERE user_id=$1", user_id
            )
            data = dict(row)
            data["global_messages"] = int(global_msgs or data["total_messages"])
            data.update(calc_level(data["total_messages"]))
            return data

    # ---------- TODAY ANALYTICS ----------
    async def get_today_analytics(self, chat_id: int) -> dict[str, Any]:
        since_utc = self._period_start_utc("daily")
        async with self.pool.acquire() as conn:
            summary = await conn.fetchrow("""
                SELECT COUNT(*)::int AS total_messages,
                       COUNT(DISTINCT l.user_id)::int AS active_members,
                       COUNT(*) FILTER (WHERE l.is_warned)::int AS warns_today,
                       COUNT(*) FILTER (WHERE l.is_hate_speech)::int AS hate_speech_today
                FROM sentinel_message_logs l
                LEFT JOIN sentinel_ignored i ON i.chat_id = l.chat_id AND i.user_id = l.user_id
                WHERE l.chat_id = $1 AND l.created_at >= $2 AND i.user_id IS NULL
            """, chat_id, since_utc)

            type_rows = await conn.fetch("""
                SELECT l.msg_type, COUNT(*)::int AS count
                FROM sentinel_message_logs l
                LEFT JOIN sentinel_ignored i ON i.chat_id = l.chat_id AND i.user_id = l.user_id
                WHERE l.chat_id = $1 AND l.created_at >= $2 AND i.user_id IS NULL
                GROUP BY l.msg_type ORDER BY count DESC
            """, chat_id, since_utc)

            lang_rows = await conn.fetch("""
                SELECT l.language, COUNT(*)::int AS count
                FROM sentinel_message_logs l
                LEFT JOIN sentinel_ignored i ON i.chat_id = l.chat_id AND i.user_id = l.user_id
                WHERE l.chat_id = $1 AND l.created_at >= $2 AND i.user_id IS NULL
                GROUP BY l.language ORDER BY count DESC
            """, chat_id, since_utc)

            member_rows = await conn.fetch("""
                SELECT l.user_id,
                       COALESCE(m.display_name, 'Member') AS name,
                       COALESCE(m.username, '') AS username,
                       COALESCE(m.current_streak, 0) AS current_streak,
                       COALESCE(m.manual_tag, '') AS manual_tag,
                       COALESCE(m.tag_locked, FALSE) AS tag_locked,
                       COUNT(*)::int AS total,
                       COUNT(*) FILTER (WHERE l.msg_type = 'text')::int AS text_cnt,
                       COUNT(*) FILTER (WHERE l.msg_type = 'sticker')::int AS sticker_cnt,
                       COUNT(*) FILTER (WHERE l.msg_type = 'gif')::int AS gif_cnt,
                       COUNT(*) FILTER (WHERE l.msg_type IN ('photo', 'video', 'audio'))::int AS media_cnt,
                       COUNT(*) FILTER (WHERE l.is_warned)::int AS warns,
                       COUNT(*) FILTER (WHERE l.is_hate_speech)::int AS hate_speech,
                       MODE() WITHIN GROUP (ORDER BY l.language) AS primary_language
                FROM sentinel_message_logs l
                LEFT JOIN sentinel_members m ON m.chat_id = l.chat_id AND m.user_id = l.user_id
                LEFT JOIN sentinel_ignored i ON i.chat_id = l.chat_id AND i.user_id = l.user_id
                WHERE l.chat_id = $1 AND l.created_at >= $2 AND i.user_id IS NULL
                GROUP BY l.user_id, m.display_name, m.username, m.current_streak, m.manual_tag, m.tag_locked
                ORDER BY total DESC
                LIMIT 50
            """, chat_id, since_utc)

            return {
                "total_messages_today": summary["total_messages"] if summary else 0,
                "active_members_today": summary["active_members"] if summary else 0,
                "warns_today": summary["warns_today"] if summary else 0,
                "hate_speech_today": summary["hate_speech_today"] if summary else 0,
                "by_type": {r["msg_type"]: r["count"] for r in type_rows},
                "by_language": {r["language"]: r["count"] for r in lang_rows},
                "members": [dict(r) for r in member_rows],
            }
