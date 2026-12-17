from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Float, ForeignKey,
    Index, Integer, JSON, String, Text
)
from backend.db.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class Group(Base):
    __tablename__ = "groups"

    id = Column(BigInteger, primary_key=True)  # Telegram chat_id
    title = Column(String(255), nullable=False, default="Monitored Group")
    username = Column(String(128), nullable=True)
    health_score = Column(Float, default=100.0)
    health_delta_week = Column(Float, default=0.0)
    strictness_level = Column(String(32), default="balanced")  # relaxed, balanced, strict
    auto_mute_enabled = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Member(Base):
    __tablename__ = "members"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, nullable=False, index=True)
    group_id = Column(BigInteger, ForeignKey("groups.id", ondelete="CASCADE"), nullable=False, index=True)
    username = Column(String(128), nullable=True, index=True)
    full_name = Column(String(255), nullable=False, default="Unknown")

    risk_score = Column(Float, default=0.0, index=True)  # 0.00 to 1.00
    risk_tier = Column(String(32), default="SAFE", index=True)  # SAFE, WATCHING, ELEVATED, CRITICAL, BANNED
    risk_history_7d = Column(JSON, default=list)
    top_drivers = Column(JSON, default=list)

    warnings_count = Column(Integer, default=0)
    mutes_count = Column(Integer, default=0)
    total_messages = Column(Integer, default=0)
    flagged_messages = Column(Integer, default=0)
    is_muted = Column(Boolean, default=False)
    is_banned = Column(Boolean, default=False)

    # Behavioral fingerprinting for ban-evader detection
    active_hours_histogram = Column(JSON, default=dict)
    vocab_tokens = Column(JSON, default=dict)

    ai_review_summary = Column(Text, default="Clean behavioral profile.")
    first_seen_at = Column(DateTime(timezone=True), default=utcnow)
    last_active_at = Column(DateTime(timezone=True), default=utcnow, index=True)

    __table_args__ = (
        Index("ix_member_group_tg", "group_id", "telegram_id", unique=True),
        Index("ix_member_group_risk", "group_id", "risk_score"),
    )


class MessageLog(Base):
    __tablename__ = "message_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(BigInteger, index=True, nullable=False)
    telegram_user_id = Column(BigInteger, index=True, nullable=False)
    telegram_message_id = Column(BigInteger, nullable=True)
    text_snippet = Column(Text, nullable=False)
    detected_language = Column(String(32), default="unknown")
    violation_category = Column(String(64), default="none")
    severity = Column(Float, default=0.0)
    action_taken = Column(String(32), default="none")
    ai_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)


class Escalation(Base):
    __tablename__ = "escalations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(BigInteger, index=True, nullable=False)
    telegram_user_id = Column(BigInteger, index=True, nullable=False)
    username = Column(String(128), nullable=True)
    full_name = Column(String(255), nullable=False, default="Unknown")

    event_type = Column(String(64), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    proof_message = Column(Text, nullable=True)
    violation_category = Column(String(64), default="abuse")
    risk_score_at_event = Column(Float, default=0.0)

    status = Column(String(32), default="PENDING", index=True)
    resolved_by = Column(BigInteger, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class BanEvaderMatch(Base):
    __tablename__ = "ban_evader_matches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(BigInteger, index=True, nullable=False)
    suspect_user_id = Column(BigInteger, nullable=False)
    suspect_username = Column(String(128), nullable=True)
    banned_user_id = Column(BigInteger, nullable=False)
    banned_username = Column(String(128), nullable=True)
    similarity_score = Column(Float, nullable=False)
    match_signals = Column(JSON, default=list)
    status = Column(String(32), default="OPEN", index=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, index=True)


class ApprovedAdmin(Base):
    __tablename__ = "approved_admins"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, unique=True, nullable=False, index=True)
    username = Column(String(128), nullable=True)
    full_name = Column(String(255), nullable=True)
    approved_by = Column(BigInteger, nullable=False)
    notify_escalations = Column(Boolean, default=True)
    can_use_builder = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class CustomPlugin(Base):
    __tablename__ = "custom_plugins"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(128), nullable=False)
    description = Column(Text, nullable=False)
    group_id = Column(BigInteger, nullable=True)
    plugin_type = Column(String(32), nullable=False)
    config_json = Column(JSON, nullable=False)
    enabled = Column(Boolean, default=True)
    created_by = Column(BigInteger, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
