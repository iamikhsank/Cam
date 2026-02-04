"""
audio_processor.py

Tanggung jawab:
  - Ekstrak audio dari video → WAV 16 kHz mono (format yang dibutuhkan Whisper)
  - Probe metadata video (durasi, resolusi, fps, codec)
  - Ekstrak audio untuk segmen tertentu (start–end)

Kenapa WAV 16 kHz mono?
  Whisper dan WhisperX mensyaratkan audio 16 kHz single-channel.
  Mengekstrak langsung ke format ini menghemat satu langkah konversi.

Debug log yang dihasilkan modul ini:
  - "Audio extraction complete"
"""

import os
import time
from typing import Tuple

import ffmpeg
from loguru import logger


class AudioProcessor:
    """
    Ekstrak dan proses audio dari file video menggunakan FFmpeg.

    Penggunaan:
        ap = AudioProcessor()
        audio_path, duration = ap.extract_audio("video.mp4")
        info = ap.get_video_info("video.mp4")
    """

    # ------------------------------------------------------------------
    # Ekstraksi audio penuh
    # ------------------------------------------------------------------

    @staticmethod
    def extract_audio(
        video_path: str,
        output_path: str | None = None,
    ) -> Tuple[str, float]:
        """
        Ekstrak audio dari video menjadi WAV 16 kHz mono.

        Jika output_path tidak diberikan, file output akan ditulis di
        direktori yang sama dengan video, dengan suffix '_audio.wav'.

        Args:
            video_path:  Path file video input.
            output_path: Path file audio output (opsional).

        Returns:
            (audio_file_path, duration_seconds)
        """
        # --- tentukan path output ---
        if output_path is None:
            base, _ = os.path.splitext(video_path)
            output_path = f"{base}_audio.wav"

        logger.info(f"[AudioProcessor] Mulai ekstraksi audio: {video_path}")
        start = time.time()

        try:
            # --- probe durasi video ---
            probe = ffmpeg.probe(video_path)
            duration = float(probe["format"]["duration"])

            # --- jalankan FFmpeg: extract → WAV 16 kHz mono ---
            (
                ffmpeg.input(video_path)
                .output(
                    output_path,
                    acodec="pcm_s16le",   # 16-bit PCM
                    ac=1,                  # mono
                    ar="16000",            # 16 kHz
                )
                .run(overwrite_output=True, quiet=True)
            )

            elapsed = time.time() - start
            logger.success(
                f"[AudioProcessor] Audio extraction complete "
                f"— durasi {duration:.2f}s, waktu {elapsed:.1f}s → {output_path}"
            )
            return output_path, duration

        except ffmpeg.Error as exc:
            stderr = exc.stderr.decode() if exc.stderr else str(exc)
            logger.error(f"[AudioProcessor] FFmpeg error saat extract_audio: {stderr}")
            raise
        except Exception as exc:
            logger.error(f"[AudioProcessor] extract_audio error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Probe metadata video
    # ------------------------------------------------------------------

    @staticmethod
    def get_video_info(video_path: str) -> dict:
        """
        Ambil metadata video menggunakan ffprobe.

        Returns:
            dict berisi:
                duration (float), size (int, bytes), bitrate (int),
                width, height, fps, codec (jika ada video stream),
                audio_codec, sample_rate, channels (jika ada audio stream).
        """
        try:
            probe = ffmpeg.probe(video_path)

            # Cari stream video dan audio pertama
            video_stream = next(
                (s for s in probe["streams"] if s["codec_type"] == "video"), None
            )
            audio_stream = next(
                (s for s in probe["streams"] if s["codec_type"] == "audio"), None
            )

            info: dict = {
                "duration": float(probe["format"]["duration"]),
                "size":     int(probe["format"]["size"]),
                "bitrate":  int(probe["format"].get("bit_rate", 0)),
            }

            if video_stream:
                # r_frame_rate bisa "30/1" atau "30000/1001" — eval aman di sini
                # karena nilai datang dari ffprobe (bukan user input)
                fps_raw = video_stream.get("r_frame_rate", "0/1")
                num, den = fps_raw.split("/")
                fps = float(num) / float(den) if int(den) != 0 else 0.0

                info.update({
                    "width":  int(video_stream["width"]),
                    "height": int(video_stream["height"]),
                    "fps":    fps,
                    "codec":  video_stream["codec_name"],
                })

            if audio_stream:
                info.update({
                    "audio_codec": audio_stream["codec_name"],
                    "sample_rate": int(audio_stream.get("sample_rate", 0)),
                    "channels":    int(audio_stream.get("channels", 0)),
                })

            logger.debug(
                f"[AudioProcessor] Video info: {info['duration']:.1f}s, "
                f"{info.get('width', '?')}x{info.get('height', '?')}, "
                f"{info.get('fps', '?')} fps"
            )
            return info

        except Exception as exc:
            logger.error(f"[AudioProcessor] get_video_info error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Ekstraksi audio per-segmen
    # ------------------------------------------------------------------

    @staticmethod
    def extract_segment_audio(
        video_path: str,
        start_time: float,
        end_time: float,
        output_path: str,
    ) -> str:
        """
        Ekstrak audio untuk satu segmen spesifik dari video.

        Digunakan ketika pipeline membutuhkan audio potongan tertentu
        (misal untuk transkrip ulang segmen saja).

        Args:
            video_path:  Path video sumber.
            start_time:  Waktu mulai segmen (detik).
            end_time:    Waktu akhir segmen (detik).
            output_path: Path audio output.

        Returns:
            output_path
        """
        duration = end_time - start_time
        if duration <= 0:
            raise ValueError(
                f"[AudioProcessor] end_time ({end_time}) harus lebih besar dari "
                f"start_time ({start_time})."
            )

        logger.info(
            f"[AudioProcessor] Ekstrak audio segmen: {start_time:.2f}s – {end_time:.2f}s"
        )

        try:
            (
                ffmpeg.input(video_path, ss=start_time, t=duration)
                .output(
                    output_path,
                    acodec="pcm_s16le",
                    ac=1,
                    ar="16000",
                )
                .run(overwrite_output=True, quiet=True)
            )

            logger.success(
                f"[AudioProcessor] Audio segmen berhasil: {output_path} "
                f"({duration:.2f}s)"
            )
            return output_path

        except ffmpeg.Error as exc:
            stderr = exc.stderr.decode() if exc.stderr else str(exc)
            logger.error(
                f"[AudioProcessor] FFmpeg error saat extract_segment_audio: {stderr}"
            )
            raise
        except Exception as exc:
            logger.error(f"[AudioProcessor] extract_segment_audio error: {exc}")
            raise