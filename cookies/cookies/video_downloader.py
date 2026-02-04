"""
video_downloader.py

Tanggung jawab:
  - Download video dari YouTube (yt-dlp)
  - Download / upload / delete video dari/ke Cloudflare R2 (boto3)
  - Download aset pendukung (logo, font) dari R2

Debug log yang dihasilkan modul ini:
  - "Video source loaded"
  - "Upload to R2 completed"
"""

import os
import time
from typing import Tuple

import boto3
import yt_dlp
from loguru import logger

from config import settings


# ---------------------------------------------------------------------------
# Helper — R2 client
# ---------------------------------------------------------------------------

def _build_r2_client():
    """Buat boto3 client untuk Cloudflare R2 (S3-compatible)."""
    return boto3.client(
        "s3",
        endpoint_url=settings.R2_ENDPOINT_URL,
        aws_access_key_id=settings.R2_ACCESS_KEY_ID,
        aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
        region_name="auto",
    )


def _resolve_cookies_dir() -> str | None:
    """
    Resolve path folder cookies dari settings.

    Aturan resolusi:
      - Kosong / None          → return None (tidak pakai cookies).
      - Sudah absolut          → gunakan langsung.
      - Relatif (misal "cookies") → resolve terhadap dirname(__file__) (project root).

    Validasi:
      - Folder harus ada dan berisi minimal 1 file .txt.
      - Kalau folder tidak ada atau kosong → warning + return None.

    Returns:
        Absolute path ke folder cookies, atau None.
    """
    raw = settings.YOUTUBE_COOKIES_DIR

    if not raw or not raw.strip():
        return None

    raw = raw.strip()

    if os.path.isabs(raw):
        resolved = raw
    else:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        resolved = os.path.join(script_dir, raw)

    if not os.path.isdir(resolved):
        logger.warning(
            f"[VideoDownloader] YOUTUBE_COOKIES_DIR='{raw}' "
            f"tetapi folder tidak ditemukan di '{resolved}'. "
            f"Download YouTube akan berjalan tanpa cookies."
        )
        return None

    # Cek ada file .txt di dalam folder
    txt_files = [f for f in os.listdir(resolved) if f.endswith(".txt")]
    if not txt_files:
        logger.warning(
            f"[VideoDownloader] Folder cookies '{resolved}' kosong "
            f"(tidak ada file .txt). Download YouTube tanpa cookies."
        )
        return None

    logger.debug(f"[VideoDownloader] Cookies dir ditemukan: {resolved} ({len(txt_files)} file)")
    return resolved


def _pick_random_cookie() -> str | None:
    """
    Dari folder cookies, pilih satu file .txt secara acak.

    Pola file yang diakui: c.txt, c1.txt, c2.txt, c3.txt, … atau
    nama apa pun yang berakhir .txt — tidak ada constraint nama.

    Kenapa acak?
      Supaya beban tidak bertumpuk di satu cookies file.
      Kalau satu file sudah expire atau diblokir YouTube, file lain
      masih bisa dipakai. Distribusi acak juga mengurangi pola yang
      mudah dideteksi YouTube sebagai abuse.

    Returns:
        Absolute path ke salah satu file cookies, atau None kalau
        folder tidak dikonfigurasi / kosong.
    """
    import random

    cookies_dir = _resolve_cookies_dir()
    if cookies_dir is None:
        return None

    txt_files = [
        os.path.join(cookies_dir, f)
        for f in os.listdir(cookies_dir)
        if f.endswith(".txt")
    ]

    if not txt_files:
        return None

    chosen = random.choice(txt_files)
    logger.debug(f"[VideoDownloader] Cookies dipilih secara acak: {os.path.basename(chosen)}")
    return chosen



# ---------------------------------------------------------------------------
# VideoDownloader
# ---------------------------------------------------------------------------

class VideoDownloader:
    """
    Menangani semua operasi download dan upload video serta aset.

    Penggunaan:
        dl = VideoDownloader()
        path, meta = dl.download_video("youtube", "https://youtube.com/watch?v=xxx")
        url        = dl.upload_to_r2(path, "clips/output.mp4")
    """

    def __init__(self):
        self._r2 = _build_r2_client()

    # ------------------------------------------------------------------
    # YouTube
    # ------------------------------------------------------------------

    def _youtube_opts(self, output_dir: str) -> dict:
        """
        Opsi yt-dlp yang digunakan secara konsisten.

        Cookies diinject di sini kalau cookies.txt ada dan valid.
        Kalau tidak ada → download tetap jalan, tapi video yang butuh
        login (age-restricted, private, dll) akan gagal.
        """
        opts = {
            # video+audio terbaik; fallback ke single-stream mp4
            # video+audio terbaik; fallback ke single-stream mp4
            # Target: Minimal 720p, Prefer H.264 (avc1) for compatibility, avoid AV1
            "format": "bestvideo[height>=720][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/bestvideo[vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/best[height>=720][ext=mp4]/best",
            # nama file: <video_id>.<ext>
            "outtmpl": os.path.join(output_dir, "%(id)s.%(ext)s"),
            # unduh fragment secara berurutan (lebih stabil di server)
            "concurrent_fragment_downloads": 8,
            "retries": 10,
            "fragment_retries": 10,
            "http_chunk_size": 10485760,
            "skip_unavailable_fragments": True,
            "merge_output_format": "mp4",
            # progress tetap tampil di stdout untuk live debug terminal
            "quiet": False,
            "no_warnings": True,
        }

        # --- inject cookies: pilih acak dari folder ---
        cookies_path = _pick_random_cookie()
        if cookies_path:
            opts["cookiefile"] = cookies_path
            logger.debug(f"[VideoDownloader] yt-dlp pakai cookies: {os.path.basename(cookies_path)}")
        else:
            logger.debug("[VideoDownloader] yt-dlp jalan tanpa cookies")

        return opts

    def download_from_youtube(self, url: str, output_dir: str) -> Tuple[str, dict]:
        """
        Download video dari YouTube.

        Args:
            url:        URL YouTube.
            output_dir: Direktori lokal tujuan.

        Returns:
            (file_path, metadata)
            metadata: title, duration (detik), uploader, upload_date
        """
        os.makedirs(output_dir, exist_ok=True)
        logger.info(f"[VideoDownloader] Mulai download YouTube: {url}")
        start = time.time()

        try:
            opts = self._youtube_opts(output_dir)
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                file_path = ydl.prepare_filename(info)

            elapsed = time.time() - start
            logger.success(
                f"[VideoDownloader] Video source loaded — YouTube "
                f"({elapsed:.1f}s) → {file_path}"
            )

            metadata = {
                "title":       info.get("title", "Unknown"),
                "duration":    info.get("duration", 0),
                "uploader":    info.get("uploader", "Unknown"),
                "upload_date": info.get("upload_date", "Unknown"),
            }
            return file_path, metadata

        except yt_dlp.utils.DownloadError as exc:
            logger.error(f"[VideoDownloader] YouTube download failed: {exc}")
            raise
        except Exception as exc:
            logger.error(f"[VideoDownloader] YouTube download error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Cloudflare R2 — download video
    # ------------------------------------------------------------------

    def download_from_r2(self, r2_key: str, output_dir: str) -> str:
        """
        Download video dari Cloudflare R2.

        Args:
            r2_key:     Object key di R2 (misal: "videos/podcast_123.mp4").
            output_dir: Direktori lokal tujuan.

        Returns:
            Absolute path file yang diunduh.
        """
        os.makedirs(output_dir, exist_ok=True)
        local_path = os.path.join(output_dir, os.path.basename(r2_key))

        logger.info(f"[VideoDownloader] Mulai download dari R2: {r2_key}")
        start = time.time()

        try:
            self._r2.download_file(
                Bucket=settings.R2_BUCKET_NAME,
                Key=r2_key,
                Filename=local_path,
            )
            elapsed = time.time() - start
            logger.success(
                f"[VideoDownloader] Video source loaded — R2 "
                f"({elapsed:.1f}s) → {local_path}"
            )
            return local_path

        except Exception as exc:
            logger.error(f"[VideoDownloader] R2 download error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Unified entry-point
    # ------------------------------------------------------------------

    def download_video(
        self,
        source_type: str,
        source_url: str,
        output_dir: str | None = None,
    ) -> Tuple[str, dict]:
        """
        Download video dari YouTube atau R2.

        Args:
            source_type: "youtube" atau "r2".
            source_url:  URL YouTube atau R2 object-key.
            output_dir:  Direktori lokal (default: TEMP_STORAGE_PATH).

        Returns:
            (file_path, metadata)
        """
        if output_dir is None:
            output_dir = settings.TEMP_STORAGE_PATH

        source_type = source_type.strip().lower()

        if source_type == "youtube":
            return self.download_from_youtube(source_url, output_dir)

        elif source_type == "r2":
            file_path = self.download_from_r2(source_url, output_dir)
            metadata = {
                "title":    os.path.basename(file_path),
                "duration": 0,   # diisi oleh audio_processor setelahnya
                "source":   "r2",
            }
            return file_path, metadata

        else:
            raise ValueError(
                f"[VideoDownloader] source_type tidak dikenal: '{source_type}'. "
                f"Gunakan 'youtube' atau 'r2'."
            )

    # ------------------------------------------------------------------
    # Cloudflare R2 — upload
    # ------------------------------------------------------------------

    def upload_to_r2(self, local_file: str, r2_key: str) -> str:
        """
        Upload file lokal ke Cloudflare R2.

        Args:
            local_file: Path file lokal.
            r2_key:     Object key tujuan di R2.

        Returns:
            Public URL file di R2.
        """
        logger.info(f"[VideoDownloader] Mulai upload ke R2: {r2_key}")
        start = time.time()

        try:
            self._r2.upload_file(
                Filename=local_file,
                Bucket=settings.R2_BUCKET_NAME,
                Key=r2_key,
                ExtraArgs={"ContentType": "video/mp4"},
            )

            public_url = f"{settings.R2_PUBLIC_DOMAIN}/{r2_key}"
            elapsed = time.time() - start
            logger.success(
                f"[VideoDownloader] Upload to R2 completed ({elapsed:.1f}s) → {public_url}"
            )
            return public_url

        except Exception as exc:
            logger.error(f"[VideoDownloader] R2 upload error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Cloudflare R2 — delete
    # ------------------------------------------------------------------

    def delete_from_r2(self, r2_key: str) -> None:
        """
        Hapus object dari R2.  Digunakan oleh retention-policy cleanup.

        Args:
            r2_key: Object key yang dihapus.
        """
        logger.info(f"[VideoDownloader] Menghapus dari R2: {r2_key}")
        try:
            self._r2.delete_object(
                Bucket=settings.R2_BUCKET_NAME,
                Key=r2_key,
            )
            logger.success(f"[VideoDownloader] Dihapus dari R2: {r2_key}")
        except Exception as exc:
            logger.error(f"[VideoDownloader] R2 delete error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Download aset (logo / font) dari R2
    # ------------------------------------------------------------------

    def download_asset(self, asset_url: str, local_path: str) -> str:
        """
        Download aset dari R2 berdasarkan public URL.

        Ekstrak R2 key dari URL publik, download ke local_path.

        Args:
            asset_url:  Public URL aset
                        (misal: "https://domain.com/assets/logo.png").
            local_path: Path lokal tujuan.

        Returns:
            local_path (sama seperti argument).
        """
        prefix = settings.R2_PUBLIC_DOMAIN.rstrip("/") + "/"
        r2_key = asset_url[len(prefix):] if asset_url.startswith(prefix) else asset_url

        os.makedirs(os.path.dirname(local_path) or ".", exist_ok=True)

        logger.info(f"[VideoDownloader] Download asset dari R2: {r2_key}")
        try:
            self._r2.download_file(
                Bucket=settings.R2_BUCKET_NAME,
                Key=r2_key,
                Filename=local_path,
            )
            logger.success(f"[VideoDownloader] Asset downloaded: {local_path}")
            return local_path
        except Exception as exc:
            logger.error(f"[VideoDownloader] Download asset error: {exc}")
            raise