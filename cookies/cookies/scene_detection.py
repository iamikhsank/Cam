"""
Scene detection using PySceneDetect
"""
from scenedetect import VideoManager, SceneManager
from scenedetect.detectors import ContentDetector
from loguru import logger
from typing import List, Dict


class SceneDetector:
    """Detect scene changes in video"""
    
    def __init__(self, threshold: float = 30.0):
        """
        Initialize scene detector
        Args:
            threshold: Content detection threshold (lower = more sensitive)
        """
        self.threshold = threshold
    
    def detect_scenes(self, video_path: str) -> List[Dict]:
        """
        Detect scene changes in video
        Returns: List of scene segments {start, end}
        """
        try:
            logger.info(f"Detecting scenes in video: {video_path}")
            
            # Create video manager and scene manager
            video_manager = VideoManager([video_path])
            scene_manager = SceneManager()
            
            # Add content detector
            scene_manager.add_detector(
                ContentDetector(threshold=self.threshold)
            )
            
            # Start video manager
            video_manager.start()
            
            # Detect scenes
            scene_manager.detect_scenes(video_manager)
            
            # Get scene list
            scene_list = scene_manager.get_scene_list()
            
            # Convert to list of dictionaries with timestamps
            scenes = []
            for i, scene in enumerate(scene_list):
                start_time = scene[0].get_seconds()
                end_time = scene[1].get_seconds()
                
                scenes.append({
                    "scene_id": i,
                    "start": start_time,
                    "end": end_time,
                    "duration": end_time - start_time
                })
            
            # Release video manager
            video_manager.release()
            
            logger.success(f"Scene detection complete: {len(scenes)} scenes detected")
            
            return scenes
            
        except Exception as e:
            logger.error(f"Error detecting scenes: {e}")
            raise
    
    @staticmethod
    def get_scene_changes(scenes: List[Dict]) -> List[float]:
        """
        Get timestamps where scene changes occur
        Args:
            scenes: List of scene segments
        Returns: List of timestamps
        """
        changes = [scene["start"] for scene in scenes]
        return changes
    
    @staticmethod
    def find_scene_at_time(scenes: List[Dict], time: float) -> int:
        """
        Find which scene contains the given time
        Args:
            scenes: List of scene segments
            time: Time in seconds
        Returns: Scene index or -1 if not found
        """
        for scene in scenes:
            if scene["start"] <= time <= scene["end"]:
                return scene["scene_id"]
        return -1
    
    @staticmethod
    def merge_short_scenes(scenes: List[Dict], min_duration: float = 2.0) -> List[Dict]:
        """
        Merge scenes shorter than min_duration with adjacent scenes
        Args:
            scenes: List of scene segments
            min_duration: Minimum scene duration in seconds
        Returns: List of merged scenes
        """
        if not scenes:
            return []
        
        merged = []
        current_scene = scenes[0].copy()
        
        for i in range(1, len(scenes)):
            scene = scenes[i]
            
            if current_scene["duration"] < min_duration:
                # Merge with next scene
                current_scene["end"] = scene["end"]
                current_scene["duration"] = current_scene["end"] - current_scene["start"]
            else:
                # Save current and start new
                merged.append(current_scene)
                current_scene = scene.copy()
        
        # Add last scene
        merged.append(current_scene)
        
        # Renumber scenes
        for i, scene in enumerate(merged):
            scene["scene_id"] = i
        
        logger.info(f"Merged {len(scenes)} scenes into {len(merged)} scenes (min duration: {min_duration}s)")
        
        return merged