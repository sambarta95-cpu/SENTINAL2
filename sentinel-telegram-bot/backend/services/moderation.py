import math
import re
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.models import BanEvaderMatch, Member

# Fast Stage-1 pre-filter patterns (sub-millisecond) for 30,000+ member scale.
FAST_TRIGGER_REGEX = re.compile(
    r"(https?://|t\.me/|@\w+|18\+|xxx|porn|nude|escort|betting|crypto\s*signal|"
    r"mc|bc|bkl|madarchod|behenchod|chutiya|gandu|harami|kutta|kamina|saala|randi|"
    r"fuck|shit|bitch|bastard|asshole|slut|whore|kill\s+yourself)",
    re.IGNORECASE,
)


def needs_ai_evaluation(text: str, member: Member, strictness: str = "balanced") -> bool:
    """Smart gating so Sentinel scales smoothly to 30k+ members."""
    clean = (text or "").strip()
    if len(clean) < 3:
        return False
    if FAST_TRIGGER_REGEX.search(clean):
        return True
    if member.risk_tier in ("WATCHING", "ELEVATED", "CRITICAL"):
        return True
    if strictness == "strict" and len(clean) >= 15:
        return True
    upper_ratio = sum(1 for c in clean if c.isupper()) / max(len(clean), 1)
    if upper_ratio > 0.65 and len(clean) >= 12:
        return True
    if len(clean) >= 55:
        return True
    return False


def compute_risk_tier(risk_score: float, is_banned: bool = False) -> str:
    if is_banned:
        return "BANNED"
    if risk_score >= 0.75:
        return "CRITICAL"
    if risk_score >= 0.50:
        return "ELEVATED"
    if risk_score >= 0.25:
        return "WATCHING"
    return "SAFE"


def update_member_fingerprint(member: Member, text: str) -> None:
    """Updates active-hour histogram and top vocabulary fingerprint for Ban Evader detection."""
    hour_key = str(datetime.now(timezone.utc).hour)
    hist = dict(member.active_hours_histogram or {})
    hist[hour_key] = hist.get(hour_key, 0) + 1
    member.active_hours_histogram = hist

    tokens = re.findall(r"[a-zA-Z0-9\u0900-\u097F]{3,}", (text or "").lower())
    vocab = dict(member.vocab_tokens or {})
    for tok in tokens[:25]:
        vocab[tok] = vocab.get(tok, 0) + 1
    if len(vocab) > 80:
        vocab = dict(sorted(vocab.items(), key=lambda kv: kv[1], reverse=True)[:80])
    member.vocab_tokens = vocab


def _cosine_similarity(d1: Dict[str, int], d2: Dict[str, int]) -> float:
    if not d1 or not d2:
        return 0.0
    common = set(d1.keys()) & set(d2.keys())
    if not common:
        return 0.0
    dot = sum(d1[k] * d2[k] for k in common)
    mag1 = math.sqrt(sum(v * v for v in d1.values()))
    mag2 = math.sqrt(sum(v * v for v in d2.values()))
    if mag1 == 0 or mag2 == 0:
        return 0.0
    return dot / (mag1 * mag2)


async def check_ban_evader(
    db: AsyncSession,
    group_id: int,
    member: Member,
) -> Optional[BanEvaderMatch]:
    """Compares a user's time & vocab signature against banned users."""
    if member.is_banned or member.total_messages < 8 or member.total_messages > 120:
        return None
    if member.total_messages % 5 != 0:
        return None

    banned_res = await db.execute(
        select(Member).where(Member.group_id == group_id, Member.is_banned == True).limit(50)
    )
    banned_users = banned_res.scalars().all()
    best_match: Tuple[Optional[Member], float, float, float] = (None, 0.0, 0.0, 0.0)

    for b_user in banned_users:
        if b_user.telegram_id == member.telegram_id:
            continue
        time_sim = _cosine_similarity(member.active_hours_histogram or {}, b_user.active_hours_histogram or {})
        vocab_sim = _cosine_similarity(member.vocab_tokens or {}, b_user.vocab_tokens or {})
        combined = (0.45 * time_sim + 0.55 * vocab_sim) * 100.0
        if combined > best_match[1]:
            best_match = (b_user, combined, time_sim * 100.0, vocab_sim * 100.0)

    matched_user, score, t_sim, v_sim = best_match
    if matched_user and score >= 76.0:
        existing = await db.execute(
            select(BanEvaderMatch).where(
                BanEvaderMatch.group_id == group_id,
                BanEvaderMatch.suspect_user_id == member.telegram_id,
                BanEvaderMatch.banned_user_id == matched_user.telegram_id,
                BanEvaderMatch.status == "OPEN",
            )
        )
        if existing.scalar_one_or_none():
            return None

        match = BanEvaderMatch(
            group_id=group_id,
            suspect_user_id=member.telegram_id,
            suspect_username=member.username or member.full_name,
            banned_user_id=matched_user.telegram_id,
            banned_username=matched_user.username or matched_user.full_name,
            similarity_score=round(score, 1),
            match_signals=[
                f"Time signature {t_sim:.0f}%",
                f"Vocabulary fingerprint {v_sim:.0f}%",
            ],
            status="OPEN",
        )
        db.add(match)
        return match
    return None
