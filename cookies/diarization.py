"""
Speaker diarization using pyannote.audio
"""
from pyannote.audio import Pipeline
from loguru import logger
from typing import List, Dict
import torch


class SpeakerDiarization:
    """Identify and separate speakers in audio"""
    
    def __init__(self, hf_token: str = None):
        """
        Initialize diarization pipeline
        Args:
            hf_token: HuggingFace token for accessing pyannote models
        """
        self.hf_token = hf_token
        self.pipeline = None
        
        from config import settings
        if settings.DEVICE == "auto":
             self.device = "cuda" if torch.cuda.is_available() else "cpu"
        else:
             self.device = settings.DEVICE
    
    def load_pipeline(self):
        """Load pyannote diarization pipeline"""
        if self.pipeline is None:
            logger.info("Loading pyannote diarization pipeline...")
            
            # Fix for PyTorch 2.6+ weights_only=True default
            try:
                import torch
                from pyannote.audio.core.task import Specifications, Problem, Resolution
                torch.serialization.add_safe_globals([torch.torch_version.TorchVersion, Specifications, Problem, Resolution])
            except AttributeError:
                pass  # Older torch versions don't have this
            except ImportError:
                 pass # In case import fails separate from the torch version issue

            
            # Note: You need to accept user agreement at:
            # https://huggingface.co/pyannote/speaker-diarization
            self.pipeline = Pipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                use_auth_token=self.hf_token
            )
            
            if self.device == "cuda":
                self.pipeline.to(torch.device("cuda"))
            
            logger.success("Diarization pipeline loaded")
    
    def diarize(self, audio_path: str) -> List[Dict]:
        """
        Perform speaker diarization
        Returns: List of speaker segments {speaker, start, end}
        """
        try:
            self.load_pipeline()
            
            if self.pipeline is None:
                raise ValueError(
                    "Diarization pipeline failed to load. "
                    "Please ensure you have set a valid HF_TOKEN in your .env file "
                    "and have accepted the user agreement on HuggingFace for 'pyannote/speaker-diarization-3.1'."
                )

            logger.info(f"Performing speaker diarization: {audio_path}")
            
            # Run diarization
            diarization = self.pipeline(audio_path)
            
            # Extract speaker segments
            segments = []
            speakers = set()
            
            for turn, _, speaker in diarization.itertracks(yield_label=True):
                segments.append({
                    "speaker": speaker,
                    "start": turn.start,
                    "end": turn.end
                })
                speakers.add(speaker)
            
            logger.success(f"Diarization complete: {len(speakers)} speakers, {len(segments)} segments")
            
            return segments
            
        except Exception as e:
            logger.error(f"Error in speaker diarization: {e}")
            raise
    
    def get_speaker_at_time(self, segments: List[Dict], time: float) -> str:
        """
        Get the speaker at a specific time
        Args:
            segments: List of diarization segments
            time: Time in seconds
        Returns: Speaker label or None
        """
        for segment in segments:
            if segment["start"] <= time <= segment["end"]:
                return segment["speaker"]
        return None
    
    def get_speaker_changes(self, segments: List[Dict]) -> List[float]:
        """
        Get timestamps where speaker changes occur
        Args:
            segments: List of diarization segments
        Returns: List of timestamps
        """
        changes = []
        
        for i in range(len(segments) - 1):
            if segments[i]["speaker"] != segments[i + 1]["speaker"]:
                changes.append(segments[i]["end"])
        
        return changes
    
    def get_speaker_statistics(self, segments: List[Dict]) -> Dict:
        """
        Get statistics about speakers
        Returns: Dictionary with speaker info
        """
        speaker_times = {}
        
        for segment in segments:
            speaker = segment["speaker"]
            duration = segment["end"] - segment["start"]
            
            if speaker not in speaker_times:
                speaker_times[speaker] = {
                    "total_time": 0,
                    "segment_count": 0
                }
            
            speaker_times[speaker]["total_time"] += duration
            speaker_times[speaker]["segment_count"] += 1
        
        return {
            "speaker_count": len(speaker_times),
            "speakers": speaker_times,
            "total_segments": len(segments)
        }