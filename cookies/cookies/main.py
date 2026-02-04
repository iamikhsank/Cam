"""
main.py

FastAPI application — REST API layer untuk sistem podcast highlight.

Endpoints:
  GET  /health                          — health check
  GET  /api/users/{deviceid}            — ambil user (auto-create kalau belum ada)
  POST /api/users/{deviceid}/topup      — tambah points ke user
  POST /api/jobs                        — buat job baru (deduct points, enqueue Celery)
  GET  /api/jobs/{job_id}               — status job + debug logs
  GET  /api/jobs/{job_id}/clips         — ambil semua clip dari satu job
  GET  /api/clips/{clip_id}             — detail satu clip

Cara jalankan:
  uvicorn main:app --host 0.0.0.0 --port 8000 --workers 2
"""

from datetime import datetime
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query, Request, Depends
from pydantic import BaseModel
from loguru import logger

from celery_app import celery_app, process_job
from config import settings
from database import get_db_session, init_db
from models import Clip, ClipStatus, Job, JobStatus, PointsLedger, PointsType, RefundStatus, User
from auth import get_current_user, login_user, logout_user, refresh_access_token
import re as _re


# ---------------------------------------------------------------------------
# Validation constants
# ---------------------------------------------------------------------------

MAX_DEVICEID_LENGTH  = 255
MAX_URL_LENGTH       = 2048    # standard max URL length


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Podcast Highlight System",
    description="API untuk sistem otomatis produksi highlight podcast → video vertikal.",
    version="1.0.0",
)


# ---------------------------------------------------------------------------
# Startup: init database tables
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def startup():
    logger.info("[FastAPI] Startup — inisialisi database…")
    init_db()
    logger.success("[FastAPI] Database siap")


# ---------------------------------------------------------------------------
# Pydantic schemas — request & response
# ---------------------------------------------------------------------------

# --- User ---

class UserResponse(BaseModel):
    id:           int
    deviceid:     str
    points:       int
    ip:           Optional[str]
    country:      Optional[str]
    created_date: str   # ISO format

class TopupRequest(BaseModel):
    amount: int   # jumlah points yang ditambahkan


# --- Job ---

class JobCreateRequest(BaseModel):
    video_source_type: str          # "youtube" atau "r2"
    video_source_url:  str          # URL YouTube atau R2 key
    ai_model:          Optional[str] = None   # override model AI (opsional)
    target_language:   Optional[str] = None   # target bahasa subtitle (misal "en", "id", "ja"). None = pakai bahasa original


class JobCreateResponse(BaseModel):
    job_id:       int
    status:       str
    points_used:  int
    celery_task_id: str   # ID task Celery untuk polling

class JobStatusResponse(BaseModel):
    job_id:          int
    status:          str
    refund_status:   str
    points_used:     int
    ai_model_used:   Optional[str]
    video_source_type: str
    video_source_url:  str
    created_at:      str
    started_at:      Optional[str]
    completed_at:    Optional[str]
    error_message:   Optional[str]
    debug_logs:      List[dict]


# --- Clip ---

class ClipResponse(BaseModel):
    id:                  int
    job_id:              int
    segment_id:          int
    score:               float
    category:            str
    duration_seconds:    int
    emotion:             Optional[str]
    hook_text:           Optional[str]
    suggested_title:     Optional[str]
    viral_subtitle_text: Optional[str]
    r2_url:              Optional[str]
    clip_status:         str
    created_at:          str
    uploaded_at:         Optional[str]


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _get_or_create_user(db, deviceid: str, ip: str | None = None) -> User:
    """
    Ambil user dari database berdasarkan deviceid.
    Kalau belum ada → buat baru dengan points = 0.
    """
    user = db.query(User).filter_by(deviceid=deviceid).first()
    if user is None:
        user = User(deviceid=deviceid, points=0, ip=ip)
        db.add(user)
        db.commit()
        db.refresh(user)
        logger.info(f"[FastAPI] User baru dibuat: deviceid={deviceid}, id={user.id}")
    return user


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# ---------------------------------------------------------------------------
# Endpoint: Health check
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    """Health check — juga cek koneksi Redis (Celery broker)."""
    try:
        # Ping broker via Celery
        celery_app.control.ping(timeout=2)
        broker_status = "ok"
    except Exception:
        broker_status = "unreachable"

    return {
        "status":        "ok",
        "broker_status": broker_status,
        "timestamp":     datetime.utcnow().isoformat(),
    }


# ---------------------------------------------------------------------------
# Endpoint: Authentication (JWT)
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    deviceid: str

class RefreshRequest(BaseModel):
    refresh_token: str


@app.post("/api/auth/login")
async def login(body: LoginRequest, request: Request):
    """
    Login user dengan deviceid → dapat JWT tokens.
    
    Auto-create user kalau belum ada.
    
    Response:
      {
        "access_token": str (short-lived, 15 menit),
        "refresh_token": str (long-lived, 7 hari),
        "token_type": "bearer",
        "user": { id, deviceid, points, ... }
      }
    
    Client flow:
    1. Kirim POST /api/auth/login dengan deviceid
    2. Store access_token dan refresh_token
    3. Setiap API request: kirim Authorization: Bearer <access_token>
    4. Baca X-New-Token dari response header → store sebagai access_token baru
    5. Kalau access_token expired (401) → POST /api/auth/refresh dengan refresh_token
    """
    deviceid = body.deviceid.strip()
    if not deviceid or len(deviceid) > MAX_DEVICEID_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"deviceid tidak boleh kosong dan max {MAX_DEVICEID_LENGTH} karakter",
        )
    
    ip = request.client.host if request.client else None
    
    with get_db_session() as db:
        user = _get_or_create_user(db, deviceid, ip=ip)
    
    # Generate tokens
    tokens = login_user(user)
    
    return {
        **tokens,
        "user": {
            "id":           user.id,
            "deviceid":     user.deviceid,
            "points":       user.points,
            "ip":           user.ip,
            "country":      user.country,
            "created_date": _iso(user.created_date),
        },
    }


@app.post("/api/auth/refresh")
async def refresh(body: RefreshRequest):
    """
    Refresh access token pakai refresh token.
    
    Kalau access_token expired → gunakan endpoint ini untuk dapat pair baru.
    
    Response:
      {
        "access_token": str,
        "refresh_token": str,
        "token_type": "bearer"
      }
    """
    return refresh_access_token(body.refresh_token)


@app.post("/api/auth/logout")
async def logout(user: User = Depends(get_current_user)):
    """
    Logout user → invalidate semua token lama (access + refresh).
    
    Butuh Authorization: Bearer <access_token> di header.
    
    Setelah logout, semua token lama tidak bisa dipakai lagi.
    User harus login ulang untuk dapat token baru.
    """
    logout_user(user.id)
    return {"message": "Logged out successfully"}


# ---------------------------------------------------------------------------
# Endpoint: User management
# ---------------------------------------------------------------------------

@app.get("/api/users/{deviceid}", response_model=UserResponse)
async def get_user(deviceid: str, request: Request):
    """
    Ambil user berdasarkan deviceid.
    Kalau belum ada, auto-create dengan points = 0.
    """
    # Validasi deviceid — cegah flood database dengan string sembarang
    deviceid = deviceid.strip()
    if not deviceid or len(deviceid) > MAX_DEVICEID_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"deviceid tidak boleh kosong dan max {MAX_DEVICEID_LENGTH} karakter",
        )

    ip = request.client.host if request.client else None

    with get_db_session() as db:
        user = _get_or_create_user(db, deviceid, ip=ip)
        return UserResponse(
            id=user.id,
            deviceid=user.deviceid,
            points=user.points,
            ip=user.ip,
            country=user.country,
            created_date=_iso(user.created_date),
        )


@app.post("/api/users/{deviceid}/topup")
async def topup_points(deviceid: str, body: TopupRequest, request: Request):
    """
    Tambahkan points ke user.

    Admin-only — wajib kirim header:
        X-Admin-Key: <ADMIN_SECRET_KEY dari .env>

    Tanpa header yang valid → 403.

    Args (body JSON):
        amount: Jumlah points yang ditambahkan (harus > 0).
    """
    # --- guard: admin-only ---
    admin_key = request.headers.get("X-Admin-Key")
    if not admin_key or admin_key != settings.ADMIN_SECRET_KEY:
        raise HTTPException(status_code=403, detail="Forbidden")

    if body.amount <= 0:
        raise HTTPException(status_code=400, detail="amount harus lebih dari 0")

    if body.amount > settings.MAX_TOPUP_AMOUNT:
        raise HTTPException(
            status_code=400,
            detail=f"amount tidak boleh lebih dari {settings.MAX_TOPUP_AMOUNT}",
        )

    with get_db_session() as db:
        # FOR UPDATE: lock row supaya concurrent topup tidak race di balance
        user = (
            db.query(User)
            .filter_by(deviceid=deviceid)
            .with_for_update()
            .first()
        )
        if user is None:
            raise HTTPException(status_code=404, detail=f"User '{deviceid}' tidak ditemukan")

        user.points += body.amount
        db.flush()   # flush supaya user.points sudah updated sebelum insert ledger

        db.add(PointsLedger(
            user_id       = user.id,
            points_type   = PointsType.TOPUP,
            amount        = body.amount,
            balance_after = user.points,
        ))
        db.commit()
        db.refresh(user)

        logger.info(
            f"[FastAPI] Topup: deviceid={deviceid}, +{body.amount} points, "
            f"total={user.points}"
        )

        return {"deviceid": user.deviceid, "points": user.points, "added": body.amount}


# ---------------------------------------------------------------------------
# Endpoint: Ad reward
# ---------------------------------------------------------------------------

@app.post("/api/users/{deviceid}/ad-reward")
async def claim_ad_reward(deviceid: str):
    """
    Claim reward points setelah user menonton rewarded ad sampai selesai.

    Perlindungan anti-abuse:
      - Cooldown: min AD_REWARD_COOLDOWN_SECONDS detik antar claim.
      - Daily limit: max AD_REWARD_DAILY_LIMIT claim per hari per user.

    Cooldown dan daily limit dihitung dari PointsLedger (type = ad_reward),
    bukan dari state terpisah — jadi tidak butuh tambah column di User.
    """
    # --- validasi deviceid ---
    deviceid = deviceid.strip()
    if not deviceid or len(deviceid) > MAX_DEVICEID_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"deviceid tidak boleh kosong dan max {MAX_DEVICEID_LENGTH} karakter",
        )

    with get_db_session() as db:
        # FOR UPDATE: lock row supaya concurrent claim tidak race
        user = (
            db.query(User)
            .filter_by(deviceid=deviceid)
            .with_for_update()
            .first()
        )
        if user is None:
            raise HTTPException(status_code=404, detail=f"User '{deviceid}' tidak ditemukan")

        now = datetime.utcnow()

        # --- ambil semua ledger ad_reward untuk user ini ---
        ad_ledger = (
            db.query(PointsLedger)
            .filter_by(user_id=user.id, points_type=PointsType.AD_REWARD)
            .order_by(PointsLedger.created_at.desc())
            .all()
        )

        # --- cek cooldown: last claim harus > COOLDOWN detik yang lalu ---
        if ad_ledger:
            last_claim = ad_ledger[0].created_at
            elapsed = (now - last_claim).total_seconds()
            if elapsed < settings.AD_REWARD_COOLDOWN_SECONDS:
                wait = int(settings.AD_REWARD_COOLDOWN_SECONDS - elapsed)
                raise HTTPException(
                    status_code=429,
                    detail=f"Tunggu {wait} detik sebelum claim ulang",
                )

        # --- cek daily limit: hitung claim hari ini ---
        start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        claims_today = sum(1 for entry in ad_ledger if entry.created_at >= start_of_day)

        if claims_today >= settings.AD_REWARD_DAILY_LIMIT:
            raise HTTPException(
                status_code=429,
                detail=f"Limit harian tercapai ({settings.AD_REWARD_DAILY_LIMIT} claim/hari). Coba lagi besok.",
            )

        # --- semua cek lolos → tambah points ---
        reward = settings.AD_REWARD_POINTS
        user.points += reward
        db.flush()

        db.add(PointsLedger(
            user_id       = user.id,
            points_type   = PointsType.AD_REWARD,
            amount        = reward,
            balance_after = user.points,
        ))
        db.commit()
        db.refresh(user)

        logger.info(
            f"[FastAPI] Ad reward: deviceid={deviceid}, "
            f"+{reward} points, total={user.points}, "
            f"claims_today={claims_today + 1}/{settings.AD_REWARD_DAILY_LIMIT}"
        )

        return {
            "deviceid":       user.deviceid,
            "points":         user.points,
            "reward_given":   reward,
            "claims_today":   claims_today + 1,
            "daily_limit":    settings.AD_REWARD_DAILY_LIMIT,
        }


# ---------------------------------------------------------------------------
# Endpoint: Job creation
# ---------------------------------------------------------------------------

@app.post("/api/jobs", response_model=JobCreateResponse)
async def create_job(
    body: JobCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
):
    """
    Buat job baru (protected endpoint — butuh JWT auth).

    Alur:
      1. Validasi source_type ("youtube" / "r2").
      2. User sudah di-authenticate via JWT (get_current_user dependency).
      3. Cek user punya cukup points (≥ JOB_CREATION_COST).
      4. Deduct points dari user.
      5. Insert row Job ke database (status = pending).
      6. Enqueue Celery task process_job.
      7. Return job_id + celery task_id.
    """
    # User sudah validated via get_current_user dependency — tidak perlu validasi deviceid lagi

    # --- validasi source_type ---
    source_type = body.video_source_type.strip().lower()
    if source_type not in ("youtube", "r2"):
        raise HTTPException(
            status_code=400,
            detail="video_source_type harus 'youtube' atau 'r2'",
        )

    # --- validasi video_source_url ---
    source_url = body.video_source_url.strip()
    if not source_url:
        raise HTTPException(status_code=400, detail="video_source_url tidak boleh kosong")
    if len(source_url) > MAX_URL_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"video_source_url max {MAX_URL_LENGTH} karakter",
        )
    if source_type == "youtube":
        # Basic check: harus ada youtube.com atau youtu.be
        if not _re.search(r"(youtube\.com|youtu\.be)", source_url):
            raise HTTPException(
                status_code=400,
                detail="video_source_url untuk type 'youtube' harus mengandung youtube.com atau youtu.be",
            )

    # --- validasi ai_model ---
    ai_model = body.ai_model.strip().lower() if body.ai_model else None
    if ai_model and ai_model not in settings.ALLOWED_AI_MODELS:
        raise HTTPException(
            status_code=400,
            detail=f"ai_model tidak valid. Allowed: {settings.ALLOWED_AI_MODELS}",
        )

    # --- validasi target_language ---
    target_language = body.target_language.strip().lower() if body.target_language else None
    if target_language and not _re.match(r"^[a-z]{2,3}$", target_language):
        raise HTTPException(
            status_code=400,
            detail="target_language harus 2–3 huruf (misal 'en', 'id', 'ja')",
        )

    # Flat cost per job creation. Clip download dihitung terpisah
    # saat user GET /api/clips/{clip_id}.
    points_cost = settings.JOB_CREATION_COST

    with get_db_session() as db:
        # Re-fetch user dengan FOR UPDATE lock untuk concurrent safety
        db_user = (
            db.query(User)
            .filter_by(id=user.id)
            .with_for_update()
            .first()
        )
        if db_user is None:
            raise HTTPException(status_code=404, detail="User not found")
        
        # --- cek points ---
        if db_user.points < points_cost:
            raise HTTPException(
                status_code=402,   # Payment Required
                detail=(
                    f"Insufficient points. Butuh {points_cost}, "
                    f"tersedia {db_user.points}."
                ),
            )

        # --- deduct points ---
        db_user.points -= points_cost
        db.flush()

        # --- buat job ---
        job = Job(
            user_id            = db_user.id,
            points_used        = points_cost,
            refund_status      = RefundStatus.NONE,
            status             = JobStatus.PENDING,
            video_source_type  = source_type,
            video_source_url   = source_url,
            target_language    = target_language,
        )
        db.add(job)
        db.flush()   # flush supaya job.id tersedia

        # --- ledger: job creation ---
        db.add(PointsLedger(
            user_id       = db_user.id,
            points_type   = PointsType.JOB_CREATION,
            amount        = -points_cost,
            balance_after = db_user.points,
            job_id        = job.id,
        ))
        db.commit()
        db.refresh(job)

        logger.info(
            f"[FastAPI] Job dibuat: job_id={job.id}, "
            f"source={job.video_source_type}, url={job.video_source_url}, "
            f"target_lang={job.target_language}"
        )

    # --- enqueue Celery task ---
    try:
        celery_task = process_job.delay(
            job_id=job.id,
            ai_model=ai_model,
            target_language=target_language,
        )
    except Exception as enqueue_exc:
        # Redis down atau broker tidak reachable → job tidak bisa diproses.
        # Set job ke FAILED dan refund points supaya user tidak rugi.
        logger.error(
            f"[FastAPI] Gagal enqueue Celery task untuk job_id={job.id}: {enqueue_exc}"
        )
        with get_db_session() as db:
            job_row = db.query(Job).filter_by(id=job.id).first()
            if job_row:
                job_row.status        = JobStatus.FAILED
                job_row.error_message = f"Enqueue failed: {enqueue_exc}"

                # Refund points — FOR UPDATE supaya tidak race
                # dengan Celery safety-net refund task.
                user_row = (
                    db.query(User)
                    .filter_by(id=job_row.user_id)
                    .with_for_update()
                    .first()
                )
                if user_row and job_row.refund_status == RefundStatus.NONE:
                    user_row.points         += job_row.points_used
                    job_row.refund_status    = RefundStatus.REFUNDED
                    db.add(PointsLedger(
                        user_id       = user_row.id,
                        points_type   = PointsType.REFUND_JOB,
                        amount        = job_row.points_used,
                        balance_after = user_row.points,
                        job_id        = job_row.id,
                    ))
                db.commit()

        raise HTTPException(
            status_code=503,
            detail="Sistem sedang tidak tersedia. Job tidak berhasil di-enqueue. Points sudah di-refund.",
        )

    logger.info(
        f"[FastAPI] Celery task enqueued: task_id={celery_task.id} "
        f"untuk job_id={job.id}"
    )

    return JobCreateResponse(
        job_id          = job.id,
        status          = JobStatus.PENDING.value,
        points_used     = points_cost,
        celery_task_id  = celery_task.id,
    )


# ---------------------------------------------------------------------------
# Endpoint: Job status
# ---------------------------------------------------------------------------

@app.get("/api/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: int):
    """
    Ambil status job + semua debug logs.
    """
    with get_db_session() as db:
        job = db.query(Job).filter_by(id=job_id).first()
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job id={job_id} tidak ditemukan")

        # Ambil debug logs
        debug_logs = [
            {
                "stage":     log.stage,
                "message":   log.message,
                "timestamp": _iso(log.timestamp),
                "extra_data":  log.extra_data,
            }
            for log in job.debug_logs
        ]

        return JobStatusResponse(
            job_id             = job.id,
            status             = job.status.value,
            refund_status      = job.refund_status.value,
            points_used        = job.points_used,
            ai_model_used      = job.ai_model_used,
            video_source_type  = job.video_source_type,
            video_source_url   = job.video_source_url,
            created_at         = _iso(job.created_at),
            started_at         = _iso(job.started_at),
            completed_at       = _iso(job.completed_at),
            error_message      = job.error_message,
            debug_logs         = debug_logs,
        )


# ---------------------------------------------------------------------------
# Endpoint: Clips dari satu job
# ---------------------------------------------------------------------------

@app.get("/api/jobs/{job_id}/clips", response_model=List[ClipResponse])
async def get_job_clips(job_id: int):
    """
    Ambil semua clip yang dihasilkan oleh satu job.
    """
    with get_db_session() as db:
        job = db.query(Job).filter_by(id=job_id).first()
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job id={job_id} tidak ditemukan")

        clips = db.query(Clip).filter_by(job_id=job_id).all()

        return [
            ClipResponse(
                id                  = c.id,
                job_id              = c.job_id,
                segment_id          = c.segment_id,
                score               = c.score,
                category            = c.category,
                duration_seconds    = c.duration_seconds,
                emotion             = c.emotion,
                hook_text           = c.hook_text,
                suggested_title     = c.suggested_title,
                viral_subtitle_text = c.viral_subtitle_text,
                r2_url              = c.r2_url,
                clip_status         = c.clip_status.value,
                created_at          = _iso(c.created_at),
                uploaded_at         = _iso(c.uploaded_at),
            )
            for c in clips
        ]


# ---------------------------------------------------------------------------
# Endpoint: Detail satu clip
# ---------------------------------------------------------------------------

@app.get("/api/clips/{clip_id}", response_model=ClipResponse)
async def get_clip(clip_id: int, deviceid: str = Query(...), request: Request = None):
    """
    Ambil detail satu clip berdasarkan ID-nya.

    Points logic:
      - Pertama kali clip ini di-download → deduct CLIP_DOWNLOAD_COST (1 point).
      - Sudah pernah di-download sebelumnya → gratis (tidak di-charge ulang).
      - Kalau user tidak punya cukup points → 402.

    Args:
        clip_id:  ID clip.
        deviceid: Identifikasi user (wajib, untuk deduct points).
    """
    with get_db_session() as db:
        # FOR UPDATE di clip row: cegah dua user concurrent download clip yang sama
        # sebelum downloaded=True di-commit.
        clip = (
            db.query(Clip)
            .filter_by(id=clip_id)
            .with_for_update()
            .first()
        )
        if clip is None:
            raise HTTPException(status_code=404, detail=f"Clip id={clip_id} tidak ditemukan")

        # Kalau belum pernah di-download → charge points
        if not clip.downloaded:
            # FOR UPDATE: lock row user supaya concurrent download clip tidak race
            user = (
                db.query(User)
                .filter_by(deviceid=deviceid)
                .with_for_update()
                .first()
            )
            if user is None:
                user = User(deviceid=deviceid, points=0)
                db.add(user)
                db.flush()

            if user.points < settings.CLIP_DOWNLOAD_COST:
                raise HTTPException(
                    status_code=402,
                    detail=(
                        f"Insufficient points untuk download clip. "
                        f"Butuh {settings.CLIP_DOWNLOAD_COST}, "
                        f"tersedia {user.points}."
                    ),
                )

            # Deduct points
            user.points -= settings.CLIP_DOWNLOAD_COST
            clip.downloaded    = True
            clip.downloaded_at = datetime.utcnow()
            db.flush()

            # Ledger: clip download
            db.add(PointsLedger(
                user_id       = user.id,
                points_type   = PointsType.CLIP_DOWNLOAD,
                amount        = -settings.CLIP_DOWNLOAD_COST,
                balance_after = user.points,
                job_id        = clip.job_id,
                clip_id       = clip.id,
            ))
            db.commit()

            logger.info(
                f"[FastAPI] Clip download: clip_id={clip_id}, "
                f"user_id={user.id}, -{settings.CLIP_DOWNLOAD_COST} points, "
                f"sisa={user.points}"
            )

        return ClipResponse(
            id                  = clip.id,
            job_id              = clip.job_id,
            segment_id          = clip.segment_id,
            score               = clip.score,
            category            = clip.category,
            duration_seconds    = clip.duration_seconds,
            emotion             = clip.emotion,
            hook_text           = clip.hook_text,
            suggested_title     = clip.suggested_title,
            viral_subtitle_text = clip.viral_subtitle_text,
            r2_url              = clip.r2_url,
            clip_status         = clip.clip_status.value,
            created_at          = _iso(clip.created_at),
            uploaded_at         = _iso(clip.uploaded_at),
        )


# ---------------------------------------------------------------------------
# Endpoint: Points history
# ---------------------------------------------------------------------------

@app.get("/api/users/{deviceid}/points-history")
async def get_points_history(
    deviceid: str,
    limit:  int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0,  ge=0),
):
    """
    Ambil history points untuk satu user, urutan terbaru di atas.

    Pagination:
      - limit:  jumlah entry per halaman (default 50, max 200).
      - offset: skip berapa entry dari awal.

    Response per entry:
      - id, points_type, amount, balance_after
      - job_id / clip_id (kalau ada)
      - created_at
    """
    with get_db_session() as db:
        user = db.query(User).filter_by(deviceid=deviceid).first()
        if user is None:
            raise HTTPException(status_code=404, detail=f"User '{deviceid}' tidak ditemukan")

        # Total count — untuk client tahu berapa halaman yang ada
        total = (
            db.query(PointsLedger)
            .filter_by(user_id=user.id)
            .count()
        )

        ledger = (
            db.query(PointsLedger)
            .filter_by(user_id=user.id)
            .order_by(PointsLedger.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        return {
            "deviceid":      user.deviceid,
            "balance_now":   user.points,
            "total":         total,
            "limit":         limit,
            "offset":        offset,
            "history": [
                {
                    "id":            entry.id,
                    "type":          entry.points_type.value,
                    "amount":        entry.amount,
                    "balance_after": entry.balance_after,
                    "job_id":        entry.job_id,
                    "clip_id":       entry.clip_id,
                    "created_at":    _iso(entry.created_at),
                }
                for entry in ledger
            ],
        }