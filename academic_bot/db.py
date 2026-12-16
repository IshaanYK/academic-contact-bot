from __future__ import annotations

from datetime import datetime, timezone
from typing import Generator

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, relationship, sessionmaker

from academic_bot.config import get_settings


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(255), default="", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)

    jobs = relationship("SearchJob", back_populates="user", cascade="all, delete-orphan")
    leads = relationship("SavedLead", back_populates="user", cascade="all, delete-orphan")


class SearchJob(Base):
    __tablename__ = "search_jobs"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    mode = Column(String(32), default="academic", nullable=False, index=True)
    summary = Column(String(500), default="", nullable=False)
    query_json = Column(Text, default="{}", nullable=False)
    status = Column(String(32), default="queued", nullable=False, index=True)
    progress_message = Column(String(500), default="", nullable=False)
    total_found = Column(Integer, default=0, nullable=False)
    with_email_count = Column(Integer, default=0, nullable=False)
    results_json = Column(Text, default="[]", nullable=False)
    error_message = Column(Text, default="", nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="jobs")


class SavedLead(Base):
    __tablename__ = "saved_leads"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    mode = Column(String(32), default="business", nullable=False, index=True)
    name = Column(String(255), nullable=False)
    designation = Column(String(255), default="", nullable=False)
    organization = Column(String(255), default="", nullable=False)
    category = Column(String(255), default="", nullable=False)
    email = Column(String(255), default="", nullable=False, index=True)
    email_status = Column(String(64), default="", nullable=False)
    profile_url = Column(String(1000), default="", nullable=False)
    website = Column(String(1000), default="", nullable=False)
    location = Column(String(255), default="", nullable=False)
    source_url = Column(String(1000), default="", nullable=False)
    confidence = Column(String(32), default="", nullable=False)
    confidence_score = Column(Float, default=0.0, nullable=False)
    notes = Column(Text, default="", nullable=False)
    raw_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)

    user = relationship("User", back_populates="leads")


_ENGINE = None
_SESSION_LOCAL = None


def get_engine():
    global _ENGINE
    if _ENGINE is None:
        url = get_settings().normalized_database_url
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        _ENGINE = create_engine(url, connect_args=connect_args, pool_pre_ping=True)
    return _ENGINE


def reset_engine() -> None:
    global _ENGINE, _SESSION_LOCAL
    if _ENGINE is not None:
        _ENGINE.dispose()
    _ENGINE = None
    _SESSION_LOCAL = None


def get_session_factory():
    global _SESSION_LOCAL
    if _SESSION_LOCAL is None:
        _SESSION_LOCAL = sessionmaker(autocommit=False, autoflush=False, bind=get_engine())
    return _SESSION_LOCAL


def init_db() -> None:
    Base.metadata.create_all(bind=get_engine())


def get_db() -> Generator[Session, None, None]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()
