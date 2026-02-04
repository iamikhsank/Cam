"""
Database models untuk Podcast Highlight System.

Semua enum menggunakan lowercase string values untuk match dengan PostgreSQL enums.
"""

from sqlalchemy import Column, Integer, String, DateTime, Float, Boolean, ForeignKey, Enum, Text, UniqueConstraint
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
from datetime import datetime
import enum

Base = declarative_base()


# ==============================================================================
# ENUMS - Semua menggunakan lowercase values untuk match PostgreSQL
# ==============================================================================

class RefundStatus(str, enum.Enum):
    """Status refund untuk job yang failed."""
    NONE = "none"
    REFUNDED = "refunded"


class JobStatus(str, enum.Enum):
    """Status processing job."""
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class ClipStatus(str, enum.Enum):
    """Status clip video."""
    ACTIVE = "active"
    RENDERED = "rendered"
    UPLOADED = "uploaded"
    DELETED = "deleted"


class PointsType(str, enum.Enum):
    """Tipe transaksi points."""
    TOPUP = "topup"
    JOB_CREATION = "job_creation"
    CLIP_DOWNLOAD = "clip_download"
    REFUND_JOB = "refund_job"
    AD_REWARD = "ad_reward"


# ==============================================================================
# MODELS
# ==============================================================================

class User(Base):
    """User model - identified by deviceid."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    deviceid = Column(String(255), unique=True, nullable=False, index=True)
    points = Column(Integer, nullable=False, default=0)
    token_version = Column(Integer, nullable=False, default=0)
    ip = Column(String(45), nullable=True)
    country = Column(String(2), nullable=True)
    created_date = Column(DateTime, nullable=False, default=datetime.utcnow)

    # Relationships
    jobs = relationship("Job", back_populates="user", cascade="all, delete-orphan")
    points_history = relationship("PointsLedger", back_populates="user", cascade="all, delete-orphan")


class Job(Base):
    """Job untuk processing video menjadi clips."""
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status = Column(Enum(JobStatus, values_callable=lambda x: [e.value for e in x]), nullable=False, default=JobStatus.PENDING)
    refund_status = Column(Enum(RefundStatus, values_callable=lambda x: [e.value for e in x]), nullable=False, default=RefundStatus.NONE)
    points_used = Column(Integer, nullable=False)
    ai_model_used = Column(String(50), nullable=True)
    video_source_type = Column(String(20), nullable=False)
    video_source_url = Column(Text, nullable=False)
    target_language = Column(String(10), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    error_message = Column(Text, nullable=True)

    # Relationships
    user = relationship("User", back_populates="jobs")
    clips = relationship("Clip", back_populates="job", cascade="all, delete-orphan")
    debug_logs = relationship("DebugLog", back_populates="job", cascade="all, delete-orphan")
    points_ledger = relationship("PointsLedger", back_populates="job")


class Clip(Base):
    """Viral clip hasil processing."""
    __tablename__ = "clips"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    segment_id = Column(Integer, nullable=False)
    score = Column(Float, nullable=False)
    category = Column(String(100), nullable=True)
    duration_seconds = Column(Integer, nullable=False)
    emotion = Column(String(100), nullable=True)
    hook_text = Column(Text, nullable=True)
    start_hint = Column(Text, nullable=True)
    end_hint = Column(Text, nullable=True)
    suggested_title = Column(Text, nullable=True)
    viral_subtitle_text = Column(Text, nullable=True)
    r2_url = Column(Text, nullable=True)
    local_path = Column(Text, nullable=True)
    clip_status = Column(Enum(ClipStatus, values_callable=lambda x: [e.value for e in x]), nullable=False, default=ClipStatus.ACTIVE)
    downloaded = Column(Boolean, nullable=False, default=False)
    downloaded_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    uploaded_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)

    # Relationships
    job = relationship("Job", back_populates="clips")
    points_ledger = relationship("PointsLedger", back_populates="clip")


class DebugLog(Base):
    """Debug logs untuk tracking job processing."""
    __tablename__ = "debug_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    stage = Column(String(100), nullable=False)
    message = Column(Text, nullable=False)
    extra_data = Column(Text, nullable=True)  # JSON string
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow)

    # Relationships
    job = relationship("Job", back_populates="debug_logs")


class PointsLedger(Base):
    """Audit trail untuk semua transaksi points."""
    __tablename__ = "points_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    points_type = Column(Enum(PointsType, values_callable=lambda x: [e.value for e in x]), nullable=False)
    amount = Column(Integer, nullable=False)
    balance_after = Column(Integer, nullable=False)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    clip_id = Column(Integer, ForeignKey("clips.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="points_history")
    job = relationship("Job", back_populates="points_ledger")
    clip = relationship("Clip", back_populates="points_ledger")


class VideoCache(Base):
    """
    Cache untuk processed video transcription dan clips.

    Menyimpan hasil processing mahal (transcription, AI analysis) agar
    re-processing video yang sama bisa skip step 1-9.
    """
    __tablename__ = "video_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    video_url = Column(Text, nullable=False, unique=True, index=True)
    source_job_id = Column(Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    transcription = Column(Text, nullable=True)
    word_timestamps = Column(Text, nullable=True)
    selected_clips = Column(Text, nullable=True)
    language = Column(String(10), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=True, onupdate=datetime.utcnow)