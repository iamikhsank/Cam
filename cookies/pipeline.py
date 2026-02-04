"""
pipeline.py

Orchestrator utama sistem podcast highlight.

Urutan tahap yang dijalankan:
  1.  Download video (YouTube / R2)
  2.  Probe metadata video
  3.  Ekstrak audio → WAV 16 kHz mono
  4.  Transkripsi (Whisper)
  5.  Word alignment (WhisperX)
  6.  Speaker diarization (pyannote)
  7.  Scene detection (PySceneDetect)
  8.  Generate candidate segments
  9.  AI highlight scoring (GPT-4o / Gemini)
  10. Per-clip: subtitle → logo → render → upload
  11. Update database (job + clips)
  12. Cleanup file sementara

Error recovery:
  - Kalau step mana pun gagal, exception ditangkap di sini.
  - Job status di-set ke "failed".
  - Refund point dikembalikan ke user (refund_status → "refunded").
  - Semua file temp di-cleanup.

Progress tracking:
  Setiap step menulis ke JobLogger yang:
    - Cetak ke stdout (live debug terminal)
    - Simpan ke tabel debug_logs di database
"""

import json
import os
import shutil
import time
import uuid
from datetime import datetime
from typing import Dict, List

from loguru import logger

from ai_analyzer import HighlightAnalyzer
from audio_processor import AudioProcessor
from config import settings
from database import get_db_session
from diarization import SpeakerDiarization
from logger_utils import JobLogger
from models import Clip, ClipStatus, Job, JobStatus, PointsLedger, PointsType, RefundStatus, User, VideoCache
from scene_detection import SceneDetector
from segmentation import SegmentGenerator
from subtitle_generator import SubtitleGenerator
from transcription import TranscriptionEngine
from video_downloader import VideoDownloader
from video_renderer import VideoRenderer


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_job_temp_dir(job_id: int) -> str:
    """Buat direktori temp khusus untuk satu job."""
    path = os.path.join(settings.TEMP_STORAGE_PATH, str(job_id))
    os.makedirs(path, exist_ok=True)
    return path


def _cleanup_temp_dir(temp_dir: str) -> None:
    """Hapus seluruh direktori temp job setelah selesai."""
    try:
        if os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)
            logger.debug(f"[Pipeline] Temp dir dihapus: {temp_dir}")
    except Exception as exc:
        logger.warning(f"[Pipeline] Gagal hapus temp dir {temp_dir}: {exc}")


# ---------------------------------------------------------------------------
# PodcastPipeline
# ---------------------------------------------------------------------------

class PodcastPipeline:
    """
    Jalankan full processing pipeline untuk satu job.

    Penggunaan (biasanya dipanggil dari Celery task):
        pipeline = PodcastPipeline(job_id=42)
        result   = pipeline.run()
    """

    def __init__(
        self,
        job_id: int,
        ai_model: str | None = None,
        hf_token: str | None = None,
        target_language: str | None = None,
    ):
        """
        Args:
            job_id:          ID job di database.
            ai_model:        Override model AI ("gpt-4o" / "gemini-2.5-flash").
                             None → pakai DEFAULT_AI_MODEL dari config.
            hf_token:        HuggingFace token untuk pyannote.
                             None → coba dari env HF_TOKEN.
            target_language: Target bahasa subtitle (misal "en", "id", "ja").
                             None → pakai bahasa original dari transkrip.
        """
        self.job_id          = job_id
        self.ai_model        = ai_model or settings.DEFAULT_AI_MODEL
        self.hf_token        = hf_token or settings.HF_TOKEN or os.environ.get("HF_TOKEN", None)
        self.target_language = target_language
        self.temp_dir: str | None = None
        self.job_logger: JobLogger | None = None

    # ------------------------------------------------------------------
    # Main entry-point
    # ------------------------------------------------------------------

    def run(self) -> Dict:
        """
        Jalankan seluruh pipeline.

        Returns:
            Dict berformat output JSON sesuai spec:
            {
                "selected_clips": [...],
                "ai_model_used": str,
                "points_cost": int,
                "refund_if_failed": bool,
                "debug_log": [...]
            }
        """
        self.temp_dir = _make_job_temp_dir(self.job_id)

        # --- ambil data job dari database ---
        with get_db_session() as db:
            job = db.query(Job).filter_by(id=self.job_id).first()
            if job is None:
                raise ValueError(
                    f"[Pipeline] Job id={self.job_id} tidak ditemukan di database."
                )

            self.job_logger = JobLogger(job_id=self.job_id, db_session=db)

            # Status → processing
            job.status = JobStatus.PROCESSING
            job.started_at = datetime.utcnow()
            db.commit()

            # Simpan ke local var supaya bisa dipakai di luar `with` block
            source_type = job.video_source_type
            source_url  = job.video_source_url
            points_used = job.points_used
            user_id     = job.user_id

        try:
            # ----------------------------------------------------------
            # Cache lookup — kalau video ini sudah pernah diproses,
            # skip step 1–9 dan langsung ke render.
            # ----------------------------------------------------------
            cached = self._load_cache(source_url)

            if cached:
                logger.info(
                    f"[Pipeline] Cache HIT untuk url={source_url}. "
                    f"Skip step 1–9, langsung ke render."
                )
                self.job_logger.log("CACHE", "Cache hit — skip transkrip & AI scoring")

                # Tetap butuh download video untuk render
                video_path       = self._step_download(source_type, source_url)
                word_timestamps  = cached["word_timestamps"]
                selected_clips   = cached["selected_clips"]
                detected_lang    = cached.get("language")

            else:
                logger.info("[Pipeline] Cache MISS — jalankan full pipeline.")
                self.job_logger.log("CACHE", "Cache miss — full processing")

                # --- full pipeline: step 1–9 ---
                video_path                        = self._step_download(source_type, source_url)
                video_info                        = self._step_probe(video_path)
                audio_path                        = self._step_extract_audio(video_path)
                transcription, word_timestamps    = self._step_transcribe(audio_path)
                speaker_segments                  = self._step_diarize(audio_path)
                scenes                            = self._step_detect_scenes(video_path)
                segments                          = self._step_segment(
                                                        transcription, speaker_segments,
                                                        scenes, video_info
                                                    )
                selected_clips                    = self._step_ai_analyze(segments)

                # Detect language dari transkrip (Whisper output)
                detected_lang = None
                if transcription:
                    detected_lang = transcription.get("language") if isinstance(transcription, dict) else None

                # --- simpan ke cache ---
                self._save_cache(
                    video_url=source_url,
                    transcription=transcription,
                    word_timestamps=word_timestamps,
                    selected_clips=selected_clips,
                    language=detected_lang,
                )
                self.job_logger.log("CACHE", "Hasil disimpan ke cache")

            # ----------------------------------------------------------
            # Tidak ada clip layak → job selesai tapi kosong
            # ----------------------------------------------------------
            if not selected_clips:
                self._finalize_job_success(db_clips=[])
                return self._build_output(selected_clips=[], refund=False)

            # ----------------------------------------------------------
            # Translate subtitle per segment kalau target_language
            # berbeda dari bahasa original.
            # ----------------------------------------------------------
            if self.target_language and self.target_language != detected_lang:
                logger.info(
                    f"[Pipeline] Translate subtitle: {detected_lang} → {self.target_language}"
                )
                self.job_logger.log(
                    "TRANSLATION",
                    f"Translate subtitle dari '{detected_lang}' ke '{self.target_language}'"
                )
                word_timestamps = self._step_translate(word_timestamps, detected_lang)

            # ----------------------------------------------------------
            # Per-clip: subtitle + logo + render + upload
            # ----------------------------------------------------------
            rendered_clips = self._step_render_all_clips(
                video_path, selected_clips, word_timestamps
            )

            # Simpan ke database & finalize
            self._finalize_job_success(db_clips=rendered_clips)
            return self._build_output(rendered_clips, refund=False)

        except Exception as exc:
            logger.error(f"[Pipeline] Job {self.job_id} FAILED: {exc}")
            self.job_logger.error("PIPELINE", str(exc))
            self._finalize_job_failed(str(exc), user_id, points_used)
            raise

        finally:
            _cleanup_temp_dir(self.temp_dir)

    # ------------------------------------------------------------------
    # Step 1 — Download
    # ------------------------------------------------------------------

    def _step_download(self, source_type: str, source_url: str) -> str:
        logger.info("[Pipeline] Step 1/12 — Download video")
        dl = VideoDownloader()
        video_path, _metadata = dl.download_video(source_type, source_url, self.temp_dir)
        self.job_logger.video_loaded(f"{source_type}: {source_url}")
        return video_path

    # ------------------------------------------------------------------
    # Step 2 — Probe metadata
    # ------------------------------------------------------------------

    def _step_probe(self, video_path: str) -> Dict:
        logger.info("[Pipeline] Step 2/12 — Probe video metadata")
        info = AudioProcessor.get_video_info(video_path)
        logger.debug(f"[Pipeline] Video info: {info}")
        return info

    # ------------------------------------------------------------------
    # Step 3 — Ekstrak audio
    # ------------------------------------------------------------------

    def _step_extract_audio(self, video_path: str) -> str:
        logger.info("[Pipeline] Step 3/12 — Ekstrak audio")
        audio_path, duration = AudioProcessor.extract_audio(video_path)
        self.job_logger.audio_extracted(duration)
        return audio_path

    # ------------------------------------------------------------------
    # Step 4 & 5 — Transkripsi + word alignment
    # ------------------------------------------------------------------

    def _step_transcribe(self, audio_path: str):
        logger.info("[Pipeline] Step 4-5/12 — Transkripsi + alignment")
        engine = TranscriptionEngine(model_size="base", language="id")
        transcription, word_timestamps = engine.transcribe_with_alignment(audio_path)

        word_count = len(transcription["text"].split())
        self.job_logger.transcription_complete(word_count)
        self.job_logger.alignment_complete()

        return transcription, word_timestamps

    # ------------------------------------------------------------------
    # Step 6 — Speaker diarization
    # ------------------------------------------------------------------

    def _step_diarize(self, audio_path: str) -> List[Dict]:
        logger.info("[Pipeline] Step 6/12 — Speaker diarization")
        diarizer = SpeakerDiarization(hf_token=self.hf_token)
        segments = diarizer.diarize(audio_path)

        speakers = set(s["speaker"] for s in segments)
        self.job_logger.diarization_complete(len(speakers))
        return segments

    # ------------------------------------------------------------------
    # Step 7 — Scene detection
    # ------------------------------------------------------------------

    def _step_detect_scenes(self, video_path: str) -> List[Dict]:
        logger.info("[Pipeline] Step 7/12 — Scene detection")
        detector = SceneDetector(threshold=30.0)
        scenes = detector.detect_scenes(video_path)
        scenes = detector.merge_short_scenes(scenes, min_duration=2.0)

        self.job_logger.scene_detection_complete(len(scenes))
        return scenes

    # ------------------------------------------------------------------
    # Step 8 — Segmentation
    # ------------------------------------------------------------------

    def _step_segment(
        self,
        transcription: Dict,
        speaker_segments: List[Dict],
        scenes: List[Dict],
        video_info: Dict,
    ) -> List[Dict]:
        logger.info("[Pipeline] Step 8/12 — Generate candidate segments")

        sentences     = TranscriptionEngine.get_sentence_boundaries(transcription)
        scene_changes = SceneDetector.get_scene_changes(scenes)
        duration      = video_info["duration"]

        generator = SegmentGenerator()
        segments = generator.generate_segments(
            sentences=sentences,
            speaker_segments=speaker_segments,
            scene_changes=scene_changes,
            video_duration=duration,
        )

        self.job_logger.segments_generated(len(segments))
        return segments

    # ------------------------------------------------------------------
    # Step 9 — AI highlight scoring
    # ------------------------------------------------------------------

    def _step_ai_analyze(self, segments: List[Dict]) -> List[Dict]:
        logger.info(f"[Pipeline] Step 9/12 — AI highlight scoring ({self.ai_model})")

        if not segments:
            logger.warning("[Pipeline] Tidak ada candidate segment untuk dianalisis.")
            self.job_logger.ai_analysis_complete(self.ai_model, 0)
            return []

        analyzer = HighlightAnalyzer(model=self.ai_model)
        analyzed = analyzer.analyze_segments(segments)
        selected = analyzer.select_best_clips(analyzed, max_clips=3)

        self.job_logger.ai_analysis_complete(self.ai_model, len(selected))
        return selected

    # ------------------------------------------------------------------
    # Step 10 — Render semua clip
    # ------------------------------------------------------------------

    def _step_render_all_clips(
        self,
        video_path: str,
        clips: List[Dict],
        word_timestamps: List[Dict],
    ) -> List[Dict]:
        """
        Per clip yang dipilih AI:
          1. Generate subtitle ASS
          2. Download logo dari R2 (kalau enabled)
          3. Render video vertikal
          4. Upload ke R2
        """
        logger.info(f"[Pipeline] Step 10/12 — Render {len(clips)} clip")
        dl       = VideoDownloader()
        renderer = VideoRenderer()
        rendered: List[Dict] = []

        for clip in clips:
            clip_id  = clip["segment_id"]
            clip_uuid = uuid.uuid4().hex                                          # satu UUID per clip — dipakai di local path dan R2 key
            clip_dir = os.path.join(self.temp_dir, clip_uuid)
            os.makedirs(clip_dir, exist_ok=True)

            # --- 10a: subtitle ---
            subtitle_config = clip.get("subtitle_config", {})
            subtitle_path   = None

            if subtitle_config.get("enabled", True):
                subtitle_path = os.path.join(clip_dir, "subtitle.ass")
                SubtitleGenerator().generate_subtitle(
                    words=word_timestamps,
                    config=subtitle_config,
                    output_path=subtitle_path,
                    segment_start=clip["start"],
                )
                self.job_logger.subtitle_generated()

                # Font log
                font_source = subtitle_config.get("font_source", "default")
                font_name   = subtitle_config.get("font_name", "Arial")
                if font_source == "r2":
                    font_url = subtitle_config.get("font_url", "")
                    if font_url:
                        dl.download_asset(font_url, os.path.join(clip_dir, f"{font_name}.ttf"))
                self.job_logger.font_loaded(font_source, font_name)

            # --- 10b: logo ---
            logo_config      = clip.get("logo_config", {})
            local_logo_config = None

            if logo_config.get("enabled", False):
                logo_url = logo_config.get("logo_path", "")
                if logo_url:
                    local_logo_path = os.path.join(clip_dir, "logo.png")
                    dl.download_asset(logo_url, local_logo_path)
                    self.job_logger.logo_downloaded(logo_url)
                    # Override logo_path ke path lokal untuk FFmpeg
                    local_logo_config = {**logo_config, "logo_path": local_logo_path}

            # --- 10c: zoom ---
            editing_style = clip.get("editing_style", {})
            if editing_style.get("zoom_speaker", False):
                self.job_logger.zoom_applied()

            # --- 10d: render ---
            self.job_logger.rendering_started()
            render_start  = time.time()
            output_video  = os.path.join(clip_dir, f"{clip_uuid}.mp4")

            renderer.render_with_custom_command(
                video_path    = video_path,
                output_path   = output_video,
                start_time    = clip["start"],
                end_time      = clip["end"],
                subtitle_path = subtitle_path,
                logo_path     = local_logo_config.get("logo_path") if local_logo_config else None,
                logo_config   = local_logo_config,
            )

            self.job_logger.rendering_finished(time.time() - render_start)

            # --- 10e: upload ke R2 ---
            r2_key = f"clips/{clip_uuid}.mp4"
            r2_url = dl.upload_to_r2(output_video, r2_key)
            self.job_logger.upload_complete(r2_url)

            rendered.append({**clip, "r2_url": r2_url, "local_path": output_video})

        return rendered

    # ------------------------------------------------------------------
    # Finalize — sukses
    # ------------------------------------------------------------------

    def _finalize_job_success(self, db_clips: List[Dict]):
        """
        Update job → done, insert rows ke tabel clips.

        Points:
          - job.points_used sudah final sejak awal (flat JOB_CREATION_COST).
          - Tidak ada refund/hold di sini.
          - Clip download cost dihitung terpisah di GET /api/clips/{clip_id}.
        """
        now = datetime.utcnow()

        with get_db_session() as db:
            job = db.query(Job).filter_by(id=self.job_id).first()
            job.status         = JobStatus.DONE
            job.completed_at   = now
            job.ai_model_used  = self.ai_model
            db.commit()

            for c in db_clips:
                db.add(Clip(
                    job_id               = self.job_id,
                    segment_id           = c["segment_id"],
                    score                = c["score"],
                    category             = c.get("category", ""),
                    duration_seconds     = c.get("duration_seconds", 0),
                    emotion              = c.get("emotion"),
                    hook_text            = c.get("hook_text"),
                    start_hint           = c.get("start_hint"),
                    end_hint             = c.get("end_hint"),
                    suggested_title      = c.get("suggested_title"),
                    viral_subtitle_text  = c.get("viral_subtitle_text"),
                    r2_url               = c.get("r2_url"),
                    local_path           = c.get("local_path"),
                    clip_status          = ClipStatus.ACTIVE,
                    downloaded           = False,
                    uploaded_at          = now,
                ))
            db.commit()

        self.job_logger.database_updated()

    # ------------------------------------------------------------------
    # Finalize — gagal + refund
    # ------------------------------------------------------------------

    def _finalize_job_failed(self, error_msg: str, user_id: int, points_used: int):
        """Set job → failed, refund points ke user kalau belum di-refund."""
        now = datetime.utcnow()

        with get_db_session() as db:
            job = db.query(Job).filter_by(id=self.job_id).first()
            job.status        = JobStatus.FAILED
            job.completed_at  = now
            job.error_message = error_msg
            db.commit()

            # Refund hanya kalau belum pernah di-refund
            if job.refund_status == RefundStatus.NONE:
                user = db.query(User).filter_by(id=user_id).first()
                if user:
                    user.points            += points_used
                    job.refund_status       = RefundStatus.REFUNDED
                    db.flush()

                    db.add(PointsLedger(
                        user_id       = user.id,
                        points_type   = PointsType.REFUND_JOB,
                        amount        = points_used,
                        balance_after = user.points,
                        job_id        = job.id,
                    ))
                    db.commit()
                    self.job_logger.refund_processed(points_used, user_id)

    # ------------------------------------------------------------------
    # Build output JSON
    # ------------------------------------------------------------------

    def _build_output(self, selected_clips: List[Dict], refund: bool) -> Dict:
        """
        Bangun output JSON sesuai format spec.
        """
        with get_db_session() as db:
            job         = db.query(Job).filter_by(id=self.job_id).first()
            points_cost = job.points_used if job else settings.JOB_CREATION_COST

        output_clips = []
        for clip in selected_clips:
            output_clips.append({
                "segment_id":          clip.get("segment_id"),
                "score":               clip.get("score"),
                "category":            clip.get("category"),
                "duration_seconds":    clip.get("duration_seconds"),
                "emotion":             clip.get("emotion"),
                "hook_text":           clip.get("hook_text"),
                "start_hint":          clip.get("start_hint"),
                "end_hint":            clip.get("end_hint"),
                "editing_style":       clip.get("editing_style", {}),
                "subtitle_config":     clip.get("subtitle_config", {}),
                "logo_config":         clip.get("logo_config", {}),
                "video_output": {
                    "resolution":      f"{settings.OUTPUT_WIDTH}x{settings.OUTPUT_HEIGHT}",
                    "aspect_ratio":    "9:16",
                    "render_engine":   "FFmpeg",
                },
                "suggested_title":     clip.get("suggested_title"),
                "viral_subtitle_text": clip.get("viral_subtitle_text"),
                "r2_url":              clip.get("r2_url"),
            })

        return {
            "selected_clips":   output_clips,
            "ai_model_used":    self.ai_model,
            "points_cost":      points_cost if output_clips else 0,
            "refund_if_failed": True,
            "debug_log":        self.job_logger.get_logs() if self.job_logger else [],
        }

    # ------------------------------------------------------------------
    # Cache — load & save
    # ------------------------------------------------------------------

    def _load_cache(self, video_url: str) -> Dict | None:
        """
        Cek apakah video ini pernah diproses sebelumnya.
        """
        if not settings.USE_VIDEO_CACHE:
            logger.debug(f"[Pipeline] Cache disabled via config (USE_VIDEO_CACHE=False)")
            return None

        with get_db_session() as db:
            cache = db.query(VideoCache).filter_by(video_url=video_url).first()
            if cache is None:
                return None

            # Pastikan semua field yang dibutuhkan ada
            if not cache.word_timestamps or not cache.selected_clips:
                logger.warning(
                    f"[Pipeline] Cache ditemukan untuk {video_url} "
                    f"tapi data tidak lengkap. Akan proses ulang."
                )
                return None

            return {
                "word_timestamps": json.loads(cache.word_timestamps),
                "selected_clips":  json.loads(cache.selected_clips),
                "language":        cache.language,
            }

    def _save_cache(
        self,
        video_url: str,
        transcription: List[Dict],
        word_timestamps: List[Dict],
        selected_clips: List[Dict],
        language: str | None = None,
    ) -> None:
        """
        Simpan hasil processing ke cache.
        """
        if not settings.USE_VIDEO_CACHE:
            logger.debug(f"[Pipeline] Cache save disabled via config")
            return

        with get_db_session() as db:
            cache = db.query(VideoCache).filter_by(video_url=video_url).first()

            if cache:
                # Update existing
                cache.transcription   = json.dumps(transcription)
                cache.word_timestamps = json.dumps(word_timestamps)
                cache.selected_clips  = json.dumps(selected_clips)
                cache.language        = language
                logger.debug(f"[Pipeline] Cache updated: {video_url}")
            else:
                # Insert baru
                db.add(VideoCache(
                    video_url       = video_url,
                    source_job_id   = self.job_id,
                    transcription   = json.dumps(transcription),
                    word_timestamps = json.dumps(word_timestamps),
                    selected_clips  = json.dumps(selected_clips),
                    language        = language,
                ))
                logger.debug(f"[Pipeline] Cache saved: {video_url}")

            db.commit()

    # ------------------------------------------------------------------
    # Translation — per segment via AI
    # ------------------------------------------------------------------

    def _step_translate(
        self,
        word_timestamps: List[Dict],
        source_language: str | None,
    ) -> List[Dict]:
        """
        Translate word_timestamps ke target_language.

        Cara kerja:
          1. Gabungkan semua kata menjadi kalimat per segment
             (grouping berdasarkan gap waktu > 1 detik = boundary).
          2. Kirim semua segment ke AI dalam SATU request (bukan per-kata).
          3. AI kembalikan terjemahan per segment.
          4. Distribute kata-kata terjemahan kembali ke word_timestamps,
             pertahankan timestamps original (start/end tidak berubah).

        Kenapa satu request?
          Kalau per-kata atau per-sentence → banyak request, mahal, dan
          kehilangan konteks. Satu request dengan semua segment sekaligus
          lebih akurat dan hemat.

        Returns:
            word_timestamps baru dengan `word` field sudah diterjemahkan.
        """
        import openai
        from config import settings

        if not word_timestamps:
            return word_timestamps

        # --- Step 1: grouping kata ke segments berdasarkan gap > 1s ---
        segments: List[Dict] = []   # [{start, end, words: [str], indices: [int]}]
        current_segment: Dict | None = None

        for i, wt in enumerate(word_timestamps):
            if current_segment is None:
                current_segment = {
                    "start":   wt["start"],
                    "end":     wt["end"],
                    "words":   [wt["word"]],
                    "indices": [i],
                }
            else:
                gap = wt["start"] - current_segment["end"]
                if gap > 1.0:
                    # Gap besar → flush segment, mulai baru
                    segments.append(current_segment)
                    current_segment = {
                        "start":   wt["start"],
                        "end":     wt["end"],
                        "words":   [wt["word"]],
                        "indices": [i],
                    }
                else:
                    current_segment["end"]     = wt["end"]
                    current_segment["words"].append(wt["word"])
                    current_segment["indices"].append(i)

        if current_segment:
            segments.append(current_segment)

        if not segments:
            return word_timestamps

        # --- Step 2: build prompt — semua segment dalam satu request ---
        segments_text = "\n".join(
            f"[{idx+1}] {' '.join(seg['words'])}"
            for idx, seg in enumerate(segments)
        )

        prompt = f"""Terjemahkan setiap segmen berikut dari bahasa {source_language or 'original'} ke bahasa {self.target_language}.

Aturan:
- Terjemahkan HANYA teks, jangan ubah nomornya.
- Pertahankan urutan dan jumlah segmen.
- Output format: satu baris per segmen, dimulai dengan [nomor] diikuti terjemahan.
- Jangan tambahkan penjelasan atau teks tambahan.

SEGMEN ORIGINAL:
{segments_text}

TERJEMAHAN:"""

        # --- Step 3: kirim ke AI (pakai GPT untuk konsistensi) ---
        try:
            openai.api_key = settings.OPENAI_API_KEY
            response = openai.chat.completions.create(
                model="gpt-4o",
                messages=[
                    {
                        "role": "system",
                        "content": "Kamu adalah penerjemah profesional. Ikuti instruksi format dengan persis.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
                max_tokens=2000,
            )
            raw_output = response.choices[0].message.content
        except Exception as exc:
            logger.error(f"[Pipeline] Translation API error: {exc}")
            logger.warning("[Pipeline] Fallback: gunakan word_timestamps original (tanpa terjemahan)")
            return word_timestamps

        # --- Step 4: parse output dan distribute kembali ke word_timestamps ---
        translated_segments = self._parse_translation_output(raw_output, len(segments))

        # Buat copy word_timestamps dan replace kata-kata
        new_wt = [wt.copy() for wt in word_timestamps]

        for seg_idx, seg in enumerate(segments):
            if seg_idx >= len(translated_segments):
                break

            translated_words = translated_segments[seg_idx].split()
            original_indices = seg["indices"]

            # Distribute kata terjemahan ke indices original.
            # Kalau jumlah kata tidak match (terjemahan lebih panjang/pendek),
            # distribute rata dan kata terakhir dapat sisa.
            if not translated_words:
                continue

            if len(translated_words) <= len(original_indices):
                # Lebih sedikit atau sama — satu kata per slot, slot kosong dikosongkan
                for i, idx in enumerate(original_indices):
                    if i < len(translated_words):
                        new_wt[idx]["word"] = translated_words[i]
                    else:
                        new_wt[idx]["word"] = ""   # slot kosong
            else:
                # Lebih banyak kata — gabungkan overflow ke slot terakhir
                for i, idx in enumerate(original_indices):
                    if i < len(original_indices) - 1:
                        new_wt[idx]["word"] = translated_words[i] if i < len(translated_words) else ""
                    else:
                        # Slot terakhir dapat sisa semua kata
                        new_wt[idx]["word"] = " ".join(translated_words[i:])

        logger.info(
            f"[Pipeline] Translation selesai: {len(segments)} segment "
            f"({source_language} → {self.target_language})"
        )
        return new_wt

    def _parse_translation_output(self, raw: str, expected_count: int) -> List[str]:
        """
        Parse output AI yang format [1] teks\\n[2] teks\\n…

        Returns:
            List of translated text per segment, ordered by index.
        """
        import re

        results = [""] * expected_count
        # Match pola [angka] diikuti teks
        pattern = re.compile(r"\[(\d+)\]\s*(.*)")

        for line in raw.strip().split("\n"):
            match = pattern.match(line.strip())
            if match:
                idx  = int(match.group(1)) - 1   # 1-based → 0-based
                text = match.group(2).strip()
                if 0 <= idx < expected_count:
                    results[idx] = text

        return results