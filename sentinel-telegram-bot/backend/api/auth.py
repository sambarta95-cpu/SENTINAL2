import hashlib
import hmac
import json
from urllib.parse import parse_qsl
from fastapi import Header, HTTPException
from sqlalchemy import select

from backend.config import settings
from backend.db.database import AsyncSessionLocal
from backend.db.models import ApprovedAdmin


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    if not init_data or not bot_token:
        return None
    try:
        parsed = dict(parse_qsl(init_data, strict_parsing=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated_hash, received_hash):
            return None
        user_json = parsed.get("user")
        return json.loads(user_json) if user_json else {}
    except Exception:
        return None


async def require_authorized_admin(x_telegram_init_data: str | None = Header(default=None)):
    if not settings.BOT_TOKEN:
        return {"id": settings.OWNER_ID or 1, "role": "owner"}

    if not x_telegram_init_data:
        raise HTTPException(status_code=401, detail="Missing Telegram Mini App authentication.")

    user = verify_telegram_init_data(x_telegram_init_data, settings.BOT_TOKEN)
    if not user:
        raise HTTPException(status_code=403, detail="Invalid Telegram initData signature.")

    uid = int(user.get("id", 0))
    if uid == settings.OWNER_ID:
        return {"id": uid, "role": "owner", "username": user.get("username")}

    async with AsyncSessionLocal() as db:
        res = await db.execute(select(ApprovedAdmin).where(ApprovedAdmin.telegram_id == uid))
        if res.scalar_one_or_none():
            return {"id": uid, "role": "approved_admin", "username": user.get("username")}

    raise HTTPException(status_code=403, detail="Access restricted to Group Owner and Approved Admins.")
