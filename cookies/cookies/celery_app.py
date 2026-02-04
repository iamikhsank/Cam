"""
celery_app.py

Definisi Celery application dan semua task.

Task yang tersedia:
  1. process_job(job_id)         — jalankan full pipeline untuk satu job
  2. cleanup_old_clips()         — hapus clip dari R2 yang sudah > 21 hari
  3. refund_failed_jobs()        — refund point untuk job yang failed & belum di-refund

Routing:
  - "process_job"       → queue "processing"   (worker CPU-heavy)
  - "cleanup_old_clips" → queue "maintenance"   (worker ringan, bisa cron)
  - "refund_failed_jobs"→ queue "maintenance"

Cara jalankan worker:
  celery -A celery_app worker -l info -Q processing,maintenance --concurrency=2

Cara jalankan beat (scheduler untuk cleanup & refund):
  celery -A celery_app beat -l info
"""

import time as _time
from datetime import datetime, timedelta

import redis as _redis
from celery import Celery
from loguru import logger

from config import settings
from cpu_monitor import CPUMonitor
from database import get_db_session
from models import Clip, ClipStatus, Job, JobStatus, PointsLedger, PointsType, RefundStatus, User
from video_downloader import VideoDownloader


# ---------------------------------------------------------------------------
# Redis client — untuk job-rest counter
# ---------------------------------------------------------------------------

_redis_client = _redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)

# Key di Redis yang menyimpan jumlah job yang sudah selesai sejak rest terakhir.
_REST_COUNTER_KEY = "podcast:worker:jobs_since_last_rest"


def _increment_and_maybe_rest():
    """
    Increment counter job di Redis.  Kalau sudah tembus threshold
    JOB_REST_EVERY_N_JOBS → tidur JOB_REST_INTERVAL_SECONDS detik,
    lalu reset counter ke 0.

    Kenapa Redis dan bukan variable in-memory?
      Worker bisa restart kapan saja (OOM-killer, deploy ulang, crash).
      Kalau counter di-simpan di memory, setiap restart counter kembali
      ke 0 dan istirahat tidak pernah terjadi.  Redis persisten selama
      service-nya hidup — counter tetap akurat lintas restart worker.

    Kenapa incr + get di dua langkah?
      INCR atomik di Redis — aman kalau ada beberapa worker concurrency.
      Setiap worker increment sendiri dan cek sendiri.  Kalau dua worker
      selesai hampir bersamaan di counter 100 & 101, keduanya akan tidur,
      tapi itu fine — semua worker memang seharusnya istirahat serentak.
    """
    threshold = settings.JOB_REST_EVERY_N_JOBS
    rest_secs = settings.JOB_REST_INTERVAL_SECONDS

    # Increment atomik, ambil nilai setelah increment
    current = _redis_client.incr(_REST_COUNTER_KEY)

    logger.debug(
        f"[Celery] Job rest counter: {current}/{threshold}"
    )

    if current >= threshold:
        logger.info(
            f"[Celery] Counter tembus {threshold} job. "
            f"Worker istirahat {rest_secs}s…"
        )
        _time.sleep(rest_secs)

        # Reset counter setelah bangun
        _redis_client.set(_REST_COUNTER_KEY, 0)
        logger.info("[Celery] Istirahat selesai. Counter direset ke 0.")


# ---------------------------------------------------------------------------
# Celery app — inisializasi
# ---------------------------------------------------------------------------

celery_app = Celery(
    "podcast_highlight",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
)

celery_app.conf.update(
    # Serialisasi
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Jakarta",
    enable_utc=False,

    # Routing
    task_routes={
        "celery_app.process_job":        {"queue": "processing"},
        "celery_app.cleanup_old_clips":  {"queue": "maintenance"},
        "celery_app.refund_failed_jobs": {"queue": "maintenance"},
    },
    task_default_queue="processing",

    # Retry
    task_acks_late=True,                  # ack setelah task selesai (bukan saat di-consume)
    task_reject_on_worker_lost=True,      # re-queue kalau worker mati

    # Beat schedule — cleanup & refund jalankan setiap 1 jam
    beat_schedule={
        "cleanup-old-clips-every-hour": {
            "task":     "celery_app.cleanup_old_clips",
            "schedule": 3600,            # detik
        },
        "refund-failed-jobs-every-hour": {
            "task":     "celery_app.refund_failed_jobs",
            "schedule": 3600,
        },
    },
)


# ---------------------------------------------------------------------------
# Task 1: process_job
# ---------------------------------------------------------------------------

@celery_app.task(
    name="celery_app.process_job",
    bind=True,
    max_retries=0,       # tidak auto-retry — pipeline punya error recovery sendiri
    acks_late=True,
)
def process_job(self, job_id: int, ai_model: str | None = None, target_language: str | None = None):
    """
    Jalankan full processing pipeline untuk satu job.

    Alur:
      1. Cek CPU — kalau ≥ 50% tunggu sampai di bawah threshold.
      2. Import PodcastPipeline (lazy import supaya Celery worker
         tidak load semua model Whisper / pyannote di startup).
      3. Jalankan pipeline.run().
      4. Return output JSON.

    Args:
        job_id:          ID job di database.
        ai_model:        Override model AI (opsional).
        target_language: Target bahasa subtitle (opsional). None = bahasa original.

    Returns:
        Dict output JSON dari pipeline.
    """
    logger.info(f"[Celery] process_job dimulai — job_id={job_id}")

    # --- CPU gate: tunggu sampai CPU tersedia ---
    if not CPUMonitor.can_add_task():
        logger.info("[Celery] CPU tinggi, menunggu ketersediaan…")
        available = CPUMonitor.wait_for_cpu_availability(max_wait=600, check_interval=10)
        if not available:
            logger.error(
                f"[Celery] Timeout menunggu CPU untuk job_id={job_id}. "
                f"Task akan di-reject."
            )
            # Set job failed di database
            with get_db_session() as db:
                job = db.query(Job).filter_by(id=job_id).first()
                if job:
                    job.status        = JobStatus.FAILED
                    job.error_message = "CPU availability timeout (600s)"
                    db.commit()
            raise RuntimeError("CPU availability timeout")

    # --- lazy import: hindari load model berat di worker startup ---
    from pipeline import PodcastPipeline

    pipeline = PodcastPipeline(job_id=job_id, ai_model=ai_model, target_language=target_language)
    result   = pipeline.run()

    logger.success(
        f"[Celery] process_job selesai — job_id={job_id}, "
        f"clips={len(result.get('selected_clips', []))}"
    )

    # --- istirahat kalau sudah tembus threshold ---
    _increment_and_maybe_rest()

    return result


# ---------------------------------------------------------------------------
# Task 2: cleanup_old_clips
# ---------------------------------------------------------------------------

@celery_app.task(
    name="celery_app.cleanup_old_clips",
    bind=True,
)
def cleanup_old_clips(self):
    """
    Hapus clip dari R2 yang sudah melewati retention policy (21 hari).

    Kriteria clip yang dihapus:
      - clip_status = ACTIVE
      - job terkait status = DONE
      - uploaded_at < (sekarang - CLIP_RETENTION_DAYS)

    Setelah hapus dari R2:
      - clip_status di-set ke DELETED
      - deleted_at di-isi timestamp
      - Metadata di database tetap ada (untuk histori)
    """
    logger.info("[Celery] cleanup_old_clips dimulai")

    cutoff = datetime.utcnow() - timedelta(days=settings.CLIP_RETENTION_DAYS)
    dl     = VideoDownloader()
    deleted_count = 0

    with get_db_session() as db:
        # Cari semua clip yang memenuhi kriteria
        old_clips = (
            db.query(Clip)
            .join(Job, Clip.job_id == Job.id)
            .filter(
                Clip.clip_status == ClipStatus.ACTIVE,
                Job.status       == JobStatus.DONE,
                Clip.uploaded_at <= cutoff,
            )
            .all()
        )

        for clip in old_clips:
            if not clip.r2_url:
                continue

            try:
                # Ekstrak R2 key dari public URL
                prefix = settings.R2_PUBLIC_DOMAIN.rstrip("/") + "/"
                r2_key = (
                    clip.r2_url[len(prefix):]
                    if clip.r2_url.startswith(prefix)
                    else clip.r2_url
                )

                dl.delete_from_r2(r2_key)

                # Update status di database
                clip.clip_status = ClipStatus.DELETED
                clip.deleted_at  = datetime.utcnow()
                deleted_count   += 1

            except Exception as exc:
                logger.error(
                    f"[Celery] Gagal hapus clip id={clip.id} dari R2: {exc}"
                )
                continue

        db.commit()

    logger.success(f"[Celery] cleanup_old_clips selesai — {deleted_count} clip dihapus")
    return {"deleted_count": deleted_count}


# ---------------------------------------------------------------------------
# Task 3: refund_failed_jobs
# ---------------------------------------------------------------------------

@celery_app.task(
    name="celery_app.refund_failed_jobs",
    bind=True,
)
def refund_failed_jobs(self):
    """
    Refund point untuk job yang status=failed dan refund_status=none.

    Biasanya pipeline sudah handle refund di _finalize_job_failed(),
    tapi task ini sebagai safety-net — misalnya kalau worker mati
    sebelum sempat refund.

    Alur per job:
      1. Tambahkan points_used kembali ke user.points
      2. Set job.refund_status = REFUNDED
    """
    logger.info("[Celery] refund_failed_jobs dimulai")
    refunded_count = 0

    with get_db_session() as db:
        failed_jobs = (
            db.query(Job)
            .filter(
                Job.status        == JobStatus.FAILED,
                Job.refund_status == RefundStatus.NONE,
            )
            .all()
        )

        for job in failed_jobs:
            try:
                user = db.query(User).filter_by(id=job.user_id).first()
                if user is None:
                    logger.warning(
                        f"[Celery] User id={job.user_id} tidak ditemukan "
                        f"untuk refund job id={job.id}"
                    )
                    continue

                user.points           += job.points_used
                job.refund_status      = RefundStatus.REFUNDED
                refunded_count        += 1

                db.add(PointsLedger(
                    user_id       = user.id,
                    points_type   = PointsType.REFUND_JOB,
                    amount        = job.points_used,
                    balance_after = user.points,
                    job_id        = job.id,
                ))

                logger.info(
                    f"[Celery] Refund: job_id={job.id}, "
                    f"user_id={job.user_id}, points={job.points_used}"
                )

            except Exception as exc:
                logger.error(
                    f"[Celery] Gagal refund job id={job.id}: {exc}"
                )
                continue

        db.commit()

    logger.success(
        f"[Celery] refund_failed_jobs selesai — {refunded_count} job di-refund"
    )
    return {"refunded_count": refunded_count}