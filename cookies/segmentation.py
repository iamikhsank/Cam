"""
Segment generation engine - creates candidate segments for highlighting
"""
from typing import List, Dict, Tuple
from loguru import logger
from config import settings


class SegmentGenerator:
    """Generate candidate segments for highlight analysis"""
    
    def __init__(self, min_duration: int = None, max_duration: int = None):
        """
        Initialize segment generator
        Args:
            min_duration: Minimum segment duration in seconds
            max_duration: Maximum segment duration in seconds
        """
        self.min_duration = min_duration or settings.MIN_CLIP_DURATION
        self.max_duration = max_duration or settings.MAX_CLIP_DURATION
    
    def generate_segments(
        self,
        sentences: List[Dict],
        speaker_segments: List[Dict],
        scene_changes: List[float],
        video_duration: float
    ) -> List[Dict]:
        """
        Generate candidate segments using specific logic:
        1. Iterate through sentences.
        2. Create windows starting from each sentence.
        3. Extend window until min_duration is met.
        4. Keep extending until max_duration is exceeded.
        5. Store valid windows as candidates.
        """
        logger.info(f"Generating candidate segments (min={self.min_duration}s, max={self.max_duration}s)...")
        
        candidates = []
        
        # Sort sentences by start time just in case
        sentences = sorted(sentences, key=lambda x: x["start"])
        
        # Iterate through sentences as start points
        # To avoid too many overlapping segments, we can skip some start points
        # e.g., every 2nd sentence or based on time stride.
        # For now, let's try every sentence to be thorough, 
        # but if we get too many, we can optimize later.
        
        for i in range(len(sentences)):
            start_sentence = sentences[i]
            current_duration = 0
            current_text_list = []
            
            start_time = start_sentence["start"]
            
            # Extend forward
            for j in range(i, len(sentences)):
                end_sentence = sentences[j]
                end_time = end_sentence["end"]
                
                duration = end_time - start_time
                current_text_list.append(end_sentence["text"])
                
                # Check constraints
                if duration < self.min_duration:
                    continue  # Needs more content
                
                if duration > self.max_duration:
                    break  # Too long, stop extending this window
                
                # Valid candidate found
                candidates.append({
                    "segment_id": len(candidates),
                    "start": start_time,
                    "end": end_time,
                    "duration": duration,
                    "text": " ".join(current_text_list)
                })
        
        logger.success(f"Generated {len(candidates)} raw candidate segments")
        
        # Optional: Deduplicate or filter if too many
        # e.g., if we have segments [0-30], [2-32], [5-35]... they are very similar.
        # We might want to keep only those that don't overlap significantly 
        # OR let the AI pick the best one.
        # Given we send to AI, reducing redundancy saves cost.
        
        # Simple heuristic: Only keep segments that start at least 15 seconds apart?
        # OR: Just top-limit them?
        
        # For now, let's just return them all and let AI decide, 
        # unless it's huge (> 50).
        if len(candidates) > 50:
             logger.info("Too many candidates, filtering by stride...")
             # Simple stride filter: keep only if start time is > 10s from previous kept
             filtered = []
             last_start = -999
             for c in candidates:
                 if c["start"] - last_start >= 10:
                     filtered.append(c)
                     last_start = c["start"]
             candidates = filtered
             logger.info(f"Filtered down to {len(candidates)} segments")

        return candidates

    def _get_text_for_segment(
        self,
        start: float,
        end: float,
        sentences: List[Dict]
    ) -> str:
        """Get transcription text for a segment"""
        texts = []
        
        for sentence in sentences:
            # Check if sentence overlaps with segment
            if sentence["end"] >= start and sentence["start"] <= end:
                texts.append(sentence["text"])
        
        return " ".join(texts)