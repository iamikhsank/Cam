"""
Logging utility with debug tracking for jobs
"""
from loguru import logger
from datetime import datetime
from typing import Optional
import sys
import json


def setup_logger():
    """Setup loguru logger with custom format"""
    logger.remove()  # Remove default handler
    
    # Console handler with colors
    logger.add(
        sys.stdout,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>",
        level="DEBUG",
        colorize=True
    )
    
    # File handlers - wrapped in try-except to prevent crash on permission error
    try:
        # File handler for all logs
        logger.add(
            "logs/app_{time:YYYY-MM-DD}.log",
            rotation="00:00",
            retention="30 days",
            level="DEBUG",
            format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}"
        )
        
        # File handler for errors only
        logger.add(
            "logs/errors_{time:YYYY-MM-DD}.log",
            rotation="00:00",
            retention="90 days",
            level="ERROR",
            format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {name}:{function}:{line} - {message}"
        )
    except Exception as e:
        # Fallback if logs dir is not writable
        print(f"Warning: Could not set up file logging (Permission Error): {e}", file=sys.stderr)
    
    return logger


class JobLogger:
    """Logger for tracking job processing stages"""
    
    def __init__(self, job_id: int, db_session=None):
        self.job_id = job_id
        self.db_session = db_session
        self.logs = []
    
    def log(self, stage: str, message: str, metadata: Optional[dict] = None):
        """Log a processing stage"""
        log_entry = {
            "job_id": self.job_id,
            "stage": stage,
            "message": message,
            "timestamp": datetime.utcnow().isoformat(),
            "metadata": metadata or {}
        }
        
        self.logs.append(log_entry)
        logger.info(f"[Job {self.job_id}] [{stage}] {message}")
        
        # Save to database if session provided
        if self.db_session:
            try:
                from models import DebugLog
                debug_log = DebugLog(
                    job_id=self.job_id,
                    stage=stage,
                    message=message,
                    extra_data=json.dumps(metadata) if metadata else None  # renamed: metadata → extra_data
                )
                self.db_session.add(debug_log)
                self.db_session.commit()
            except Exception as e:
                logger.error(f"Failed to save debug log to database: {e}")
    
    def get_logs(self) -> list:
        """Get all logs for this job"""
        return self.logs
    
    def video_loaded(self, source: str):
        self.log("VIDEO_SOURCE", f"Video source loaded: {source}")
    
    def audio_extracted(self, duration: float):
        self.log("AUDIO_EXTRACTION", f"Audio extraction complete ({duration:.2f}s)")
    
    def transcription_complete(self, word_count: int):
        self.log("TRANSCRIPTION", f"Transcription completed ({word_count} words)")
    
    def alignment_complete(self):
        self.log("WORD_ALIGNMENT", "Word alignment completed")
    
    def diarization_complete(self, speaker_count: int):
        self.log("SPEAKER_DIARIZATION", f"Speaker diarization completed ({speaker_count} speakers)")
    
    def scene_detection_complete(self, scene_count: int):
        self.log("SCENE_DETECTION", f"Scene detection completed ({scene_count} scenes)")
    
    def segments_generated(self, segment_count: int):
        self.log("SEGMENTATION", f"Segment candidates generated ({segment_count} segments)")
    
    def ai_analysis_complete(self, model: str, clip_count: int):
        self.log("AI_ANALYSIS", f"AI highlight scoring completed with {model} ({clip_count} clips selected)")
    
    def subtitle_generated(self):
        self.log("SUBTITLE_GENERATION", "ASS subtitle generated")
    
    def font_loaded(self, source: str, font_name: str):
        self.log("FONT_MANAGEMENT", f"Font loaded: {font_name} from {source}")
    
    def logo_downloaded(self, url: str):
        self.log("LOGO_MANAGEMENT", f"Logo downloaded from R2: {url}")
    
    def zoom_applied(self):
        self.log("AUTO_ZOOM", "Auto zoom applied based on speaker")
    
    def rendering_started(self):
        self.log("RENDERING", "Rendering started (FFmpeg)")
    
    def rendering_finished(self, duration: float):
        self.log("RENDERING", f"Rendering finished ({duration:.2f}s)")
    
    def upload_complete(self, url: str):
        self.log("R2_UPLOAD", f"Upload to R2 completed: {url}")
    
    def database_updated(self):
        self.log("DATABASE", "Database updated")
    
    def points_deducted(self, points: int, user_id: int):
        self.log("POINTS", f"Points deducted: {points} from user {user_id}")
    
    def refund_processed(self, points: int, user_id: int):
        self.log("REFUND", f"Refund processed: {points} points to user {user_id}")
    
    def error(self, stage: str, error: str):
        self.log("ERROR", f"[{stage}] {error}")
        logger.error(f"[Job {self.job_id}] [{stage}] ERROR: {error}")


# Initialize logger on module import
setup_logger()