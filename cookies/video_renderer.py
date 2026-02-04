"""
Video Renderer using FFmpeg
Combines video, audio, subtitles, logo, and zoom effects
"""
import ffmpeg
import os
from loguru import logger
from typing import Dict, Optional
from config import settings
import subprocess


def _sanitize_path(path: str, label: str) -> str:
    """
    Validasi path sebelum dipakai di subprocess / FFmpeg.

    Aturan:
      - Harus absolute path (realpath).
      - Harus ada di filesystem.
      - Tidak boleh mengandung null byte.
      - Harus di bawah TEMP_STORAGE_PATH (semua video, subtitle, logo
        sudah di-download ke sana oleh pipeline).

    Raises ValueError kalau tidak valid — pipeline akan catch dan set job failed.
    """
    if not path or "\x00" in path:
        raise ValueError(f"[Renderer] {label} mengandung karakter tidak valid")

    resolved = os.path.realpath(path)

    if not os.path.exists(resolved):
        raise ValueError(f"[Renderer] {label} tidak ditemukan: {resolved}")

    # Harus di bawah TEMP_STORAGE_PATH
    allowed_root = os.path.realpath(settings.TEMP_STORAGE_PATH)
    if not resolved.startswith(allowed_root + os.sep) and resolved != allowed_root:
        raise ValueError(
            f"[Renderer] {label} di luar allowed directory. "
            f"Path: {resolved}, Allowed: {allowed_root}"
        )

    return resolved


class VideoRenderer:
    """Render final video clips with all effects"""
    
    def __init__(self):
        self.output_width = settings.OUTPUT_WIDTH
        self.output_height = settings.OUTPUT_HEIGHT
    
    def render_clip(
        self,
        video_path: str,
        output_path: str,
        start_time: float,
        end_time: float,
        subtitle_path: Optional[str] = None,
        logo_config: Optional[Dict] = None,
        zoom_config: Optional[Dict] = None
    ) -> str:
        """
        Render a video clip with all effects
        Args:
            video_path: Input video path
            output_path: Output video path
            start_time: Start time in seconds
            end_time: End time in seconds
            subtitle_path: Path to ASS subtitle file
            logo_config: Logo configuration dict
            zoom_config: Zoom configuration dict
        Returns: Path to rendered video
        """
        try:
            logger.info(f"Rendering clip: {start_time:.2f}s to {end_time:.2f}s")
            
            duration = end_time - start_time
            
            # Build FFmpeg filter complex
            filters = []
            
            # 1. Extract segment and convert to vertical format
            input_stream = ffmpeg.input(video_path, ss=start_time, t=duration)
            
            # 2. Scale and crop to 9:16
            video = input_stream.video
            video = self._apply_vertical_format(video)
            
            # 3. Apply zoom if configured
            if zoom_config and zoom_config.get("enabled", False):
                video = self._apply_zoom(video, zoom_config)
            
            # 4. Add logo if configured
            if logo_config and logo_config.get("enabled", False):
                video = self._add_logo(video, logo_config)
            
            # 5. Add subtitles if provided
            if subtitle_path and os.path.exists(subtitle_path):
                video = self._add_subtitles(video, subtitle_path)
            
            # Output settings
            output = ffmpeg.output(
                video,
                input_stream.audio,
                output_path,
                vcodec='libx264',
                acodec='aac',
                video_bitrate='4M',
                audio_bitrate='192k',
                preset='medium',
                pix_fmt='yuv420p',
                **{'b:a': '192k'}
            )
            
            # Run FFmpeg
            logger.info("Starting FFmpeg render...")
            ffmpeg.run(output, overwrite_output=True, quiet=False)
            
            logger.success(f"Clip rendered: {output_path}")
            return output_path
            
        except ffmpeg.Error as e:
            logger.error(f"FFmpeg error: {e.stderr.decode() if e.stderr else str(e)}")
            raise
        except Exception as e:
            logger.error(f"Error rendering clip: {e}")
            raise
    
    def _apply_vertical_format(self, video):
        """Convert video to vertical 9:16 format (1080x1920)"""
        # Scale to fit height, then crop width
        video = ffmpeg.filter(video, 'scale', self.output_width, self.output_height, force_original_aspect_ratio='increase')
        video = ffmpeg.filter(video, 'crop', self.output_width, self.output_height)
        
        return video
    
    def _apply_zoom(self, video, zoom_config: Dict):
        """Apply zoom effect based on speaker or configuration"""
        zoom_level = zoom_config.get("level", 1.2)  # Default 1.2x zoom
        
        # Simple zoom using scale filter
        # For more advanced zoom that follows speaker, you would need face detection
        if zoom_level > 1.0:
            zoomed_width = int(self.output_width / zoom_level)
            zoomed_height = int(self.output_height / zoom_level)
            
            video = ffmpeg.filter(video, 'zoompan', 
                                z=f'{zoom_level}',
                                d=1,
                                s=f'{self.output_width}x{self.output_height}')
        
        return video
    
    def _add_logo(self, video, logo_config: Dict):
        """Overlay logo on video"""
        logo_path = logo_config.get("logo_path")
        
        if not logo_path or not os.path.exists(logo_path):
            logger.warning(f"Logo file not found: {logo_path}")
            return video
        
        # Load logo
        logo = ffmpeg.input(logo_path)
        
        # Scale logo
        logo_width = logo_config.get("logo_width_px", 180)
        logo_height = logo_config.get("logo_height_px", 180)
        logo = ffmpeg.filter(logo, 'scale', logo_width, logo_height)
        
        # Apply opacity
        opacity = logo_config.get("opacity", 0.85)
        logo = ffmpeg.filter(logo, 'format', 'rgba')
        logo = ffmpeg.filter(logo, 'colorchannelmixer', aa=opacity)
        
        # Position
        x = logo_config.get("position_x", 880)
        y = logo_config.get("position_y", 60)
        
        # Overlay
        video = ffmpeg.overlay(video, logo, x=x, y=y)
        
        return video
    
    def _add_subtitles(self, video, subtitle_path: str):
        """Add ASS subtitles to video"""
        # Use subtitles filter with ASS file
        # Note: Path must be properly escaped for FFmpeg
        subtitle_path_escaped = subtitle_path.replace('\\', '/').replace(':', '\\:')
        
        video = ffmpeg.filter(video, 'ass', subtitle_path_escaped)
        
        return video
    
    def render_with_custom_command(
        self,
        video_path: str,
        output_path: str,
        start_time: float,
        end_time: float,
        subtitle_path: Optional[str] = None,
        logo_path: Optional[str] = None,
        logo_config: Optional[Dict] = None
    ) -> str:
        """
        Alternative rendering using direct FFmpeg command
        More control over complex filter chains
        """
        try:
            duration = end_time - start_time

            # --- sanitize semua path sebelum masuk ke subprocess ---
            video_path     = _sanitize_path(video_path,     "video_path")
            output_path    = _sanitize_path(
                os.path.dirname(output_path), "output_dir"
            ) + os.sep + os.path.basename(output_path)

            if subtitle_path:
                subtitle_path = _sanitize_path(subtitle_path, "subtitle_path")
            if logo_path:
                logo_path     = _sanitize_path(logo_path,     "logo_path")
            
            # Build FFmpeg command
            cmd = ['ffmpeg', '-y']
            
            # Input video
            cmd.extend(['-ss', str(start_time), '-t', str(duration), '-i', video_path])
            
            # Input logo if provided
            if logo_path and os.path.exists(logo_path):
                cmd.extend(['-i', logo_path])
            
            # Filter complex
            filters = []
            
            # Scale to vertical
            filters.append(f'[0:v]scale={self.output_width}:{self.output_height}:force_original_aspect_ratio=increase,crop={self.output_width}:{self.output_height}[v0]')
            
            current_video = 'v0'
            
            # Add logo overlay
            if logo_path and logo_config:
                logo_w = logo_config.get('logo_width_px', 180)
                logo_h = logo_config.get('logo_height_px', 180)
                logo_x = logo_config.get('position_x', 880)
                logo_y = logo_config.get('position_y', 60)
                opacity = logo_config.get('opacity', 0.85)
                
                filters.append(f'[1:v]scale={logo_w}:{logo_h},format=rgba,colorchannelmixer=aa={opacity}[logo]')
                filters.append(f'[{current_video}][logo]overlay={logo_x}:{logo_y}[v1]')
                current_video = 'v1'
            
            # Add subtitles
            if subtitle_path and os.path.exists(subtitle_path):
                subtitle_escaped = subtitle_path.replace('\\', '\\\\').replace(':', '\\:')
                filters.append(f'[{current_video}]ass={subtitle_escaped}[vout]')
                current_video = 'vout'
            
            # Combine filters
            if filters:
                cmd.extend(['-filter_complex', ';'.join(filters)])
                cmd.extend(['-map', f'[{current_video}]'])
            
            # Map audio
            cmd.extend(['-map', '0:a'])
            
            # Output settings
            cmd.extend([
                '-c:v', 'libx264',
                '-preset', 'medium',
                '-crf', '23',
                '-c:a', 'aac',
                '-b:a', '192k',
                '-movflags', '+faststart',
                output_path
            ])
            
            # Run command
            logger.info(f"Running FFmpeg command: {' '.join(cmd)}")
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode != 0:
                logger.error(f"FFmpeg error: {result.stderr}")
                raise Exception(f"FFmpeg failed with code {result.returncode}")
            
            logger.success(f"Clip rendered: {output_path}")
            return output_path
            
        except Exception as e:
            logger.error(f"Error in custom render: {e}")
            raise