"""
ASS Karaoke Subtitle Generator
Generates Advanced SubStation Alpha subtitles with karaoke effects
"""
from typing import List, Dict
from loguru import logger
import os


class SubtitleGenerator:
    """Generate ASS format subtitles with karaoke effects"""
    
    def __init__(self):
        self.ass_header = """[Script Info]
Title: Podcast Highlight Subtitle
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
"""
    
    def create_style(self, config: Dict) -> str:
        """
        Create ASS style definition from config
        Args:
            config: Subtitle configuration dictionary
        Returns: Style definition string
        """
        # Parse colors
        text_color = self._hex_to_ass_color(config.get("text_color", "#FFFFFF"))
        bg_color = self._parse_bg_color(config.get("background_color", "rgba(0,0,0,0.65)"))
        
        # Font settings
        font_name = config.get("font_name", "Arial")
        font_size = config.get("font_size", 46)
        
        # Position
        alignment = 2  # Bottom center
        margin_v = 1920 - config.get("position_y", 1700)
        
        style = f"Style: Default,{font_name},{font_size},{text_color},&H000000FF,&H00000000,{bg_color},-1,0,0,0,100,100,0,0,1,2,0,{alignment},10,10,{margin_v},1\n"
        
        return style
    
    def generate_subtitle(
        self,
        words: List[Dict],
        config: Dict,
        output_path: str,
        segment_start: float = 0
    ) -> str:
        """
        Generate ASS subtitle file with karaoke effects
        Args:
            words: List of word timestamps {word, start, end}
            config: Subtitle configuration
            output_path: Output file path
            segment_start: Segment start time offset
        Returns: Path to generated subtitle file
        """
        try:
            logger.info(f"Generating ASS subtitle: {output_path}")
            
            # Filter words to only those in the segment
            if segment_start > 0:
                words = [w for w in words if w["start"] >= segment_start]
            
            # Create subtitle content
            content = self.ass_header
            content += self.create_style(config)
            content += "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            
            if config.get("word_highlight", True):
                # Karaoke mode - one line per word with \k timing
                content += self._generate_karaoke_events(words, segment_start)
            else:
                # Simple mode - full sentences
                content += self._generate_simple_events(words, segment_start)
            
            # Write to file
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(content)
            
            logger.success(f"Subtitle generated: {output_path}")
            return output_path
            
        except Exception as e:
            logger.error(f"Error generating subtitle: {e}")
            raise
    
    def _generate_karaoke_events(self, words: List[Dict], offset: float) -> str:
        """Generate karaoke-style events with per-word highlighting"""
        events = ""
        
        # Group words into lines (max ~40 chars per line)
        lines = self._group_words_into_lines(words, max_chars=40)
        
        for line_words in lines:
            if not line_words:
                continue
            
            # Get line timing
            line_start = line_words[0]["start"] - offset
            line_end = line_words[-1]["end"] - offset
            
            # Build karaoke text
            karaoke_text = ""
            for word in line_words:
                word_duration = (word["end"] - word["start"]) * 100  # Convert to centiseconds
                karaoke_text += f"{{\\k{int(word_duration)}}}{word['word']} "
            
            # Format timestamps
            start_time = self._format_timestamp(line_start)
            end_time = self._format_timestamp(line_end)
            
            # Add event
            events += f"Dialogue: 0,{start_time},{end_time},Default,,0,0,0,,{karaoke_text.strip()}\n"
        
        return events
    
    def _generate_simple_events(self, words: List[Dict], offset: float) -> str:
        """Generate simple subtitle events without karaoke"""
        events = ""
        
        lines = self._group_words_into_lines(words, max_chars=50)
        
        for line_words in lines:
            if not line_words:
                continue
            
            line_start = line_words[0]["start"] - offset
            line_end = line_words[-1]["end"] - offset
            
            text = " ".join([w["word"] for w in line_words])
            
            start_time = self._format_timestamp(line_start)
            end_time = self._format_timestamp(line_end)
            
            events += f"Dialogue: 0,{start_time},{end_time},Default,,0,0,0,,{text}\n"
        
        return events
    
    def _group_words_into_lines(self, words: List[Dict], max_chars: int = 40) -> List[List[Dict]]:
        """Group words into lines based on character limit"""
        lines = []
        current_line = []
        current_length = 0
        
        for word in words:
            word_len = len(word["word"]) + 1  # +1 for space
            
            if current_length + word_len > max_chars and current_line:
                lines.append(current_line)
                current_line = [word]
                current_length = word_len
            else:
                current_line.append(word)
                current_length += word_len
        
        if current_line:
            lines.append(current_line)
        
        return lines
    
    def _format_timestamp(self, seconds: float) -> str:
        """Format timestamp for ASS format (H:MM:SS.CS)"""
        if seconds < 0:
            seconds = 0
        
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        centiseconds = int((seconds % 1) * 100)
        
        return f"{hours}:{minutes:02d}:{secs:02d}.{centiseconds:02d}"
    
    def _hex_to_ass_color(self, hex_color: str) -> str:
        """Convert hex color to ASS color format (&HAABBGGRR)"""
        hex_color = hex_color.lstrip('#')
        
        r = hex_color[0:2]
        g = hex_color[2:4]
        b = hex_color[4:6]
        
        # ASS uses BGR format
        return f"&H00{b}{g}{r}"
    
    def _parse_bg_color(self, bg_color: str) -> str:
        """Parse background color from rgba string"""
        if bg_color.startswith("rgba"):
            # Extract values from rgba(r,g,b,a)
            values = bg_color.replace("rgba(", "").replace(")", "").split(",")
            r, g, b = [int(v.strip()) for v in values[:3]]
            a = float(values[3].strip())
            
            # Convert alpha to hex (0-255)
            alpha_hex = format(int((1 - a) * 255), '02x')
            
            # ASS format: &HAABBGGRR
            return f"&H{alpha_hex}{b:02x}{g:02x}{r:02x}"
        else:
            # Assume hex color
            return self._hex_to_ass_color(bg_color)