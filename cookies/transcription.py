"""
transcription.py

Tanggung jawab:
  - Transkripsi audio menggunakan Whisper
  - Word-level timestamp alignment menggunakan WhisperX
  - Ekstrak batas kalimat (sentence boundaries) dari hasil transkripsi

Urutan pipeline di modul ini:
  1. load_models()          — lazy-load Whisper + WhisperX alignment model
  2. transcribe()           — Whisper → segments + full text
  3. align_words()          — WhisperX → word-level timestamps
  4. get_word_timestamps()  — parse output alignment → [{word, start, end}]
  5. get_sentence_boundaries() — parse segments → [{text, start, end}]

Lazy loading:
  Model Whisper dan alignment model berat (ratusan MB – beberapa GB).
  Keduanya baru di-load saat pertama kali dibutuhkan, bukan di __init__.
  Ini penting agar import modul ini tidak langsung menguras RAM.

Debug log yang dihasilkan modul ini:
  - "Transcription completed (jumlah kata)"
  - "Word alignment completed"
"""

import time
from typing import Dict, List, Tuple

import torch
import whisper
import whisperx
from loguru import logger


class TranscriptionEngine:
    """
    Transkripsi + alignment audio.

    Penggunaan:
        engine = TranscriptionEngine(model_size="base", language="id")
        transcription, words = engine.transcribe_with_alignment("audio.wav")
    """

    # ------------------------------------------------------------------
    # Init — simpan parameter, jangan load model dulu
    # ------------------------------------------------------------------

    def __init__(self, model_size: str = "base", language: str = "id", device: str | None = None):
        """
        Args:
            model_size: Ukuran model Whisper.
                        Pilihan: tiny | base | small | medium | large
                        Rekomendasi untuk server tanpa GPU: base atau small.
            language:   Kode bahasa audio (default "id" = Indonesia).
                        Ubah ke "en" jika audio Inggris, dst.
            device:     "cuda" atau "cpu".  None = auto-detect.
        """
        self.model_size = model_size
        self.language = language
        
        # Resolve device
        from config import settings
        if device:
            self.device = device
        elif settings.DEVICE == "auto":
            self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
            self.device = settings.DEVICE

        # Placeholder — model baru di-load saat pertama dipakai
        self._whisper_model = None
        self._whisperx_model = None
        self._alignment_model = None
        self._alignment_metadata = None

        logger.info(
            f"[Transcription] Engine siap — model_size={model_size}, "
            f"language={language}, device={self.device} "
            f"(model belum di-load, akan lazy-load)"
        )

    # ------------------------------------------------------------------
    # Lazy model loading
    # ------------------------------------------------------------------

    def _ensure_whisper(self):
        """Load model Whisper jika belum ada."""
        if self._whisper_model is None:
            logger.info(f"[Transcription] Loading Whisper model '{self.model_size}' …")
            self._whisper_model = whisper.load_model(self.model_size, device=self.device)
            logger.success("[Transcription] Whisper model loaded")

    def _ensure_alignment(self):
        """Load WhisperX alignment model + metadata jika belum ada."""
        if self._alignment_model is None:
            logger.info(
                f"[Transcription] Loading WhisperX alignment model "
                f"(language={self.language}) …"
            )
            # Handle specific languages that lack default alignment models in WhisperX
            align_model = None
            if self.language == "id":
                # Use a specific HuggingFace model for Indonesian alignment
                align_model = "indonesian-nlp/wav2vec2-large-xlsr-indonesian"

            self._alignment_model, self._alignment_metadata = whisperx.load_align_model(
                language_code=self.language,
                device=self.device,
                model_name=align_model
            )
            logger.success("[Transcription] WhisperX alignment model loaded")

    # ------------------------------------------------------------------
    # Transkripsi
    # ------------------------------------------------------------------

    def transcribe(self, audio_path: str) -> Dict:
        """
        Transkripsi audio menggunakan Whisper.

        Args:
            audio_path: Path file audio (WAV 16 kHz mono, output dari AudioProcessor).

        Returns:
            Dict standar Whisper: {"text": str, "segments": [...], "language": str}
            Setiap segment berisi: text, start, end, ...
        """
        self._ensure_whisper()

        logger.info(f"[Transcription] Mulai transkripsi: {audio_path}")
        start = time.time()

        try:
            result = self._whisper_model.transcribe(
                audio_path,
                language=self.language,
                verbose=False,  # Whisper verbose bisa sangat ramai; log kita pakai loguru
                fp16=(self.device == "cuda"),
            )

            word_count = len(result["text"].split())
            elapsed = time.time() - start

            logger.success(
                f"[Transcription] Transcription completed — {word_count} kata, "
                f"{elapsed:.1f}s"
            )
            return result

        except Exception as exc:
            logger.error(f"[Transcription] transcribe error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Word alignment
    # ------------------------------------------------------------------

    def align_words(self, audio_path: str, transcription: Dict) -> Dict:
        """
        Align kata-kata dari hasil transkripsi Whisper dengan timestamp
        yang lebih presisi menggunakan WhisperX.

        Args:
            audio_path:     Path audio yang sama yang digunakan untuk transcribe.
            transcription:  Output dari transcribe() (dict Whisper standar).

        Returns:
            Dict yang sama dengan transcription, ditambah field 'words'
            di setiap segment yang berisi timestamp per kata.
        """
        self._ensure_alignment()

        logger.info("[Transcription] Mulai word alignment (WhisperX) …")
        start = time.time()

        try:
            # WhisperX butuh audio dalam bentuk numpy array
            audio_array = whisperx.load_audio(audio_path)

            aligned = whisperx.align(
                transcription["segments"],
                self._alignment_model,
                self._alignment_metadata,
                audio_array,
                self.device,
                return_char_alignments=False,
            )

            elapsed = time.time() - start
            logger.success(
                f"[Transcription] Word alignment completed ({elapsed:.1f}s)"
            )
            return aligned

        except Exception as exc:
            logger.error(f"[Transcription] align_words error: {exc}")
            raise

    # ------------------------------------------------------------------
    # Parsing helpers
    # ------------------------------------------------------------------

    @staticmethod
    def get_word_timestamps(aligned_result: Dict) -> List[Dict]:
        """
        Ekstrak word-level timestamps dari hasil alignment.

        Args:
            aligned_result: Output dari align_words().

        Returns:
            List of {"word": str, "start": float, "end": float}

        Notes:
            Beberapa kata mungkin tidak mendapat timestamp dari WhisperX
            (misal kata yang sangat pendek atau tidak terucap jelas).
            Kata-kata tersebut dilewati.
        """
        words: List[Dict] = []

        for segment in aligned_result.get("segments", []):
            for w in segment.get("words", []):
                # Lewati kata yang tidak punya start/end (alignment gagal)
                if "start" not in w or "end" not in w:
                    continue
                words.append({
                    "word":  w["word"],
                    "start": w["start"],
                    "end":   w["end"],
                })

        return words

    @staticmethod
    def get_sentence_boundaries(transcription: Dict) -> List[Dict]:
        """
        Ekstrak batas kalimat dari output Whisper.

        Setiap "segment" dari Whisper kira-kira setara satu kalimat.
        Hasil ini digunakan oleh SegmentGenerator sebagai salah satu
        boundary point untuk membuat candidate segments.

        Args:
            transcription: Output dari transcribe() (dict Whisper standar).

        Returns:
            List of {"text": str, "start": float, "end": float}
        """
        return [
            {
                "text":  seg["text"].strip(),
                "start": seg["start"],
                "end":   seg["end"],
            }
            for seg in transcription.get("segments", [])
        ]

    # ------------------------------------------------------------------
    # Convenience: full pipeline dalam satu call
    # ------------------------------------------------------------------

    def transcribe_with_alignment(self, audio_path: str) -> Tuple[Dict, List[Dict]]:
        """
        Jalankan transkripsi + alignment sekaligus.

        Ini entry-point utama yang dipakai oleh pipeline.

        Args:
            audio_path: Path audio WAV.

        Returns:
            (transcription_result, word_timestamps)
            - transcription_result : output Whisper (untuk sentence boundaries)
            - word_timestamps      : [{word, start, end}] (untuk subtitle karaoke)
        """
        # Step 1 — transkripsi
        transcription = self.transcribe(audio_path)

        # Step 2 — alignment
        aligned = self.align_words(audio_path, transcription)

        # Step 3 — parsing
        word_timestamps = self.get_word_timestamps(aligned)

        return transcription, word_timestamps