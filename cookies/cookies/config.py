"""
Configuration management using pydantic-settings
"""
from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    # Database
    DATABASE_URL: str
    DATABASE_HOST: str = "localhost"
    DATABASE_PORT: int = 5432
    DATABASE_NAME: str = "podcast_highlights"
    DATABASE_USER: str                    # required — tidak boleh default
    DATABASE_PASSWORD: str                # required — tidak boleh default
    
    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB: int = 0
    
    # Celery
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"
    
    # AI Models
    OPENAI_API_KEY: str
    GOOGLE_API_KEY: str
    DEFAULT_AI_MODEL: str = "gpt-4o"
    ALLOWED_AI_MODELS: list = ["gpt-4o", "gemini-2.5-flash"]
    DEVICE: str = "auto"  # auto, cuda, cpu
    HF_TOKEN: Optional[str] = None
    
    # Cloudflare R2
    R2_ENDPOINT_URL: str
    R2_ACCESS_KEY_ID: str
    R2_SECRET_ACCESS_KEY: str
    R2_BUCKET_NAME: str = "podcast-highlights"
    R2_PUBLIC_DOMAIN: str
    
    # System Configuration
    MAX_CPU_THRESHOLD: int = 80
    MIN_CPU_THRESHOLD: int = 50
    TEMP_STORAGE_PATH: str = "./temp_storage"
    MAX_WORKERS: int = 4
    
    # Point System
    JOB_CREATION_COST: int = 2        # flat cost setiap buat job
    CLIP_DOWNLOAD_COST: int = 1       # 1 point per clip yang di-download
    MAX_TOPUP_AMOUNT: int = 10000     # max points yang bisa di-topup dalam satu request
    REFUND_ON_FAILURE: bool = True

    # Ad Reward
    AD_REWARD_POINTS: int = 2                # points yang didapat per rewarded ad
    AD_REWARD_DAILY_LIMIT: int = 5           # max berapa kali per hari per user
    AD_REWARD_COOLDOWN_SECONDS: int = 30     # min gap antar claim (anti-spam)
    
    # YouTube Cookies
    # Path ke FOLDER yang berisi file cookies (c.txt, c1.txt, c2.txt, …).
    # Setiap download YouTube akan pilih satu file secara acak dari folder ini.
    # Relatif = resolve terhadap project root.  Kosongkan jika tidak pakai cookies.
    YOUTUBE_COOKIES_DIR: Optional[str] = None

    # Worker Rest (istirahat setelah N job)
    # Setiap JOB_REST_EVERY_N_JOBS job yang selesai, worker tidur selama
    # JOB_REST_INTERVAL_SECONDS detik sebelum mengambil job berikutnya.
    JOB_REST_EVERY_N_JOBS: int = 100
    JOB_REST_INTERVAL_SECONDS: int = 120   # 2 menit

    # Video Configuration
    OUTPUT_WIDTH: int = 1080
    OUTPUT_HEIGHT: int = 1920
    MIN_CLIP_DURATION: int = 30
    MAX_CLIP_DURATION: int = 90
    
    # Retention Policy
    CLIP_RETENTION_DAYS: int = 21
    
    # API Configuration
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    DEBUG: bool = False
    ADMIN_SECRET_KEY: str              # required — dipakai untuk guard /topup
    
    # JWT Authentication (token rotation setiap request)
    JWT_SECRET_KEY: str                # required — untuk access token (short-lived)
    JWT_REFRESH_SECRET_KEY: str        # required — untuk refresh token (long-lived)
    
    # Database Pooling
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # Cache Control
    USE_VIDEO_CACHE: bool = True       # Set to False to disable cache (useful for demo/debugging)
    
    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()