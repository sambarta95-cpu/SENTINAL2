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
                    last_seen TIMESTAMPTZ DEFAULT NOW(),
                    PRIMARY KEY (chat_id, user_id)
                );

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

                CREATE TABLE IF NOT EXISTS sentinel_rep_cooldowns (
                    chat_id BIGINT NOT NULL,
                    giver_id BIGINT NOT NULL,
                    last_given_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (chat_id, giver_id)
                );

                CREATE TABLE IF NOT EXISTS sentinel_card_prefs (
                    user_id BIGINT PRIMARY KEY,
                    template TEXT NOT NULL DEFAULT 'midnight_violet',
                    avatar_shape TEXT NOT NULL DEFAULT 'circle',
                    tagline TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );

                ALTER TABLE sentinel_card_prefs
                    ALTER COLUMN template SET DEFAULT 'midnight_violet';
                ALTER TABLE sentinel_card_prefs
                    ALTER COLUMN avatar_shape SET DEFAULT 'circle';

                -- Per-chat moderation, greeting, service cleanup & report settings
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

                -- Content locks per chat (/lock & /unlock)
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
        self,
        chat_id: int,
        cmd_name: str,
        text_html: Optional[str],
        sticker_id: Optional[str],
        updated_by: int,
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
                "DELETE FROM sentinel_custom_replies WHERE chat_id=$1 AND cmd_name=$2",
                chat_id, cmd_name.lower(),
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
            rows = await conn.fetch(
                "SELECT slot, emoji_html FROM sentinel_info_emojis WHERE chat_id=$1", chat_id
            )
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
                SELECT user_id, display_name, username
                FROM sentinel_members
                WHERE chat_id=$1 AND LOWER(username)=$2
                LIMIT 1
            """, chat_id, clean)
            if not row:
                row = await conn.fetchrow("""
                    SELECT user_id, display_name, username
                    FROM sentinel_members
                    WHERE LOWER(username)=$1
                    ORDER BY last_seen DESC
                    LIMIT 1
                """, clean)
            return dict(row) if row else None

    # ---------- CARD CUSTOMIZATION ----------
    async def get_card_prefs(self, user_id: int) -> dict[str, str]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT template, avatar_shape, tagline FROM sentinel_card_prefs WHERE user_id=$1",
                user_id,
            )
            if not row:
                return {"template": "midnight_violet", "avatar_shape": "circle", "tagline": ""}
            return dict(row)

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
                VALUES ($1, COALESCE($2, 'midnight_violet'), COALESCE($3, 'circle'), COALESCE($4, ''), NOW())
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
            row = await conn.fetchrow(
                """
                SELECT ai_mod_enabled, blacklist_mode, warn_limit,
                       welcome_enabled, welcome_text, welcome_media_type, welcome_media_id,
                       clean_welcome, last_welcome_msg_id,
                       goodbye_enabled, goodbye_text, goodbye_media_type, goodbye_media_id,
                       clean_service, reports_enabled
                FROM sentinel_chat_settings WHERE chat_id=$1
                """,
                chat_id,
            )
            if not row:
                return dict(DEFAULT_CHAT_SETTINGS)
            merged = dict(DEFAULT_CHAT_SETTINGS)
            merged.update(dict(row))
            return merged

    async def update_chat_settings(self, chat_id: int, **kwargs: Any) -> dict[str, Any]:
        allowed = set(DEFAULT_CHAT_SETTINGS.keys())
        updates = {k: v for k, v in kwargs.items() if k in allowed and v is not _UNSET and (v is not None or k == "last_welcome_msg_id")}
        async with self.pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO sentinel_chat_settings (chat_id) VALUES ($1) ON CONFLICT (chat_id) DO NOTHING",
                chat_id,
            )
            if updates:
                sets = [f"{col} = ${idx}" for idx, col in enumerate(updates.keys(), start=2)]
                sets.append("updated_at = NOW()")
                sql = f"UPDATE sentinel_chat_settings SET {', '.join(sets)} WHERE chat_id = $1"
                await conn.execute(sql, chat_id, *updates.values())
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
            res = await conn.execute(
                "DELETE FROM sentinel_rose_admins WHERE chat_id=$1 AND user_id=$2", chat_id, user_id
            )
            return res.endswith("1")

    async def is_rose_admin(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval(
                "SELECT 1 FROM sentinel_rose_admins WHERE chat_id=$1 AND user_id=$2", chat_id, user_id
            )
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
                VALUES ($1, $2, $3)
                ON CONFLICT (chat_id, word) DO NOTHING
            """, chat_id, word.lower().strip(), added_by)

    async def remove_blacklist_word(self, chat_id: int, word: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "DELETE FROM sentinel_blacklist WHERE chat_id=$1 AND word=$2", chat_id, word.lower().strip()
            )
            return res.endswith("1")

    async def list_blacklist_words(self, chat_id: int) -> list[str]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT word FROM sentinel_blacklist WHERE chat_id=$1 ORDER BY word ASC", chat_id
            )
            return [r["word"] for r in rows]

    # ---------- CUSTOM WORD FILTERS & REACTIONS (/filter & /react) ----------
    async def get_filter(self, chat_id: int, trigger_word: str) -> Optional[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT trigger_word, reply_text, sticker_id, react_emoji, react_custom_id, react_big
                FROM sentinel_filters
                WHERE chat_id=$1 AND trigger_word=$2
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
                    added_by = $8,
                    added_at = NOW()
                RETURNING trigger_word, reply_text, sticker_id, react_emoji, react_custom_id, react_big
            """, chat_id, trigger_word.lower().strip(), reply_text, sticker_id, react_emoji, react_custom_id, react_big, added_by)
            return dict(row)

    async def add_filter(self, chat_id: int, trigger_word: str, reply_text: str, added_by: int) -> None:
        await self.upsert_filter(chat_id, trigger_word, reply_text=reply_text, added_by=added_by)

    async def remove_filter(self, chat_id: int, trigger_word: str) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute(
                "DELETE FROM sentinel_filters WHERE chat_id=$1 AND trigger_word=$2",
                chat_id, trigger_word.lower().strip(),
            )
            return res.endswith("1")

    async def list_filters(self, chat_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT trigger_word, reply_text, sticker_id, react_emoji, react_custom_id, react_big
                FROM sentinel_filters
                WHERE chat_id=$1
                ORDER BY trigger_word ASC
            """, chat_id)
            return [dict(r) for r in rows]

    # ---------- MANUAL WARNS (/warn) ----------
    async def get_manual_warns(self, chat_id: int, user_id: int) -> int:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval(
                "SELECT count FROM sentinel_warns WHERE chat_id=$1 AND user_id=$2", chat_id, user_id
            )
            return int(val or 0)

    async def add_manual_warn(self, chat_id: int, user_id: int, reason: str) -> int:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval("""
                INSERT INTO sentinel_warns (chat_id, user_id, count, last_reason, updated_at)
                VALUES ($1, $2, 1, $3, NOW())
                ON CONFLICT (chat_id, user_id) DO UPDATE SET
                    count = sentinel_warns.count + 1,
                    last_reason = EXCLUDED.last_reason,
                    updated_at = NOW()
                RETURNING count
            """, chat_id, user_id, reason or "")
            return int(val)

    async def reset_manual_warns(self, chat_id: int, user_id: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("DELETE FROM sentinel_warns WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)

    # ---------- WHITELIST (/approve) & USERBOT IGNORE (/ignore) ----------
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
            val = await conn.fetchval(
                "SELECT 1 FROM sentinel_approved WHERE chat_id=$1 AND user_id=$2", chat_id, user_id
            )
            return val is not None

    async def list_approved(self, chat_id: int) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT a.user_id,
                       COALESCE(NULLIF(m.display_name, ''), NULLIF(a.display_name, ''), 'User ' || a.user_id::text) AS name,
                       COALESCE(m.username, '') AS username,
                       a.approved_at
                FROM sentinel_approved a
                LEFT JOIN sentinel_members m ON m.chat_id = a.chat_id AND m.user_id = a.user_id
                WHERE a.chat_id = $1
                ORDER BY a.approved_at DESC
            """, chat_id)
            return [dict(r) for r in rows]

    async def ignore_user(self, chat_id: int, user_id: int, display_name: str, added_by: int) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO sentinel_ignored (chat_id, user_id, display_name, added_by)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (chat_id, user_id) DO NOTHING
            """, chat_id, user_id, display_name, added_by)

    async def unignore_user(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            res = await conn.execute("DELETE FROM sentinel_ignored WHERE chat_id=$1 AND user_id=$2", chat_id, user_id)
            return res.endswith("1")

    async def is_ignored(self, chat_id: int, user_id: int) -> bool:
        async with self.pool.acquire() as conn:
            val = await conn.fetchval(
                "SELECT 1 FROM sentinel_ignored WHERE chat_id=$1 AND user_id=$2", chat_id, user_id
            )
            return val is not None

    # ---------- MESSAGE & MODERATION LOGGING ----------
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
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("""
                    INSERT INTO sentinel_members (
                        chat_id, user_id, display_name, username, live_messages,
                        warnings_count, hate_speech_count, last_seen
                    )
                    VALUES ($1, $2, $3, $4, 1, $5, $6, NOW())
                    ON CONFLICT (chat_id, user_id) DO UPDATE SET
                        display_name = EXCLUDED.display_name,
                        username = COALESCE(NULLIF(EXCLUDED.username, ''), sentinel_members.username),
                        live_messages = sentinel_members.live_messages + 1,
                        warnings_count = sentinel_members.warnings_count + $5,
                        hate_speech_count = sentinel_members.hate_speech_count + $6,
                        last_seen = NOW()
                """, chat_id, user_id, display_name, username or "", 1 if is_warned else 0, 1 if is_hate_speech else 0)

                await conn.execute("""
                    INSERT INTO sentinel_message_logs (
                        chat_id, user_id, tg_message_id, msg_type, language, is_hate_speech, is_warned
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (chat_id, tg_message_id) DO NOTHING
                """, chat_id, user_id, tg_message_id, msg_type, language, is_hate_speech, is_warned)

    # ---------- REPUTATION (/rep) ----------
    async def give_rep(
        self,
        chat_id: int,
        giver_id: int,
        target_id: int,
        target_name: str,
        target_username: str,
        cooldown_hours: int = 6,
    ) -> tuple[bool, int, int]:
        now = datetime.now(timezone.utc)
        async with self.pool.acquire() as conn:
            last_given = await conn.fetchval(
                "SELECT last_given_at FROM sentinel_rep_cooldowns WHERE chat_id=$1 AND giver_id=$2",
                chat_id, giver_id,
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
            start_week = start_day - timedelta(days=start_day.weekday())
            return start_week.astimezone(timezone.utc)
        if period == "monthly":
            start_month = start_day.replace(day=1)
            return start_month.astimezone(timezone.utc)
        return None

    async def get_leaderboard(self, chat_id: int, period: str = "all", limit: int = 10) -> list[dict[str, Any]]:
        async with self.pool.acquire() as conn:
            if period == "rep":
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
                           RANK() OVER (ORDER BY (m.legacy_messages + m.live_messages) DESC) AS rank,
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
                "SELECT COALESCE(SUM(legacy_messages + live_messages), 0) FROM sentinel_members WHERE user_id=$1",
                user_id,
            )
            data = dict(row)
            data["global_messages"] = int(global_msgs or data["total_messages"])
            data.update(calc_level(data["total_messages"]))
            return data

    # ---------- MINI APP ANALYTICS ----------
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
                GROUP BY l.user_id, m.display_name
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
