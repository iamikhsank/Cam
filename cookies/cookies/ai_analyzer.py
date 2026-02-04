"""
AI Highlight Analysis using GPT-4 or Gemini
"""
import openai
import google.genai as genai
from loguru import logger
from typing import List, Dict, Optional
import json
from config import settings


class HighlightAnalyzer:
    """Analyze segments and score them for highlight potential"""
    
    def __init__(self, model: str = None):
        """
        Initialize AI analyzer
        Args:
            model: Model to use ('gpt-4o' or 'gemini-2.5-flash')
        """
        self.model = model or settings.DEFAULT_AI_MODEL
        
        # Configure API clients
        if "gpt" in self.model.lower():
            openai.api_key = settings.OPENAI_API_KEY
        elif "gemini" in self.model.lower():
            pass  # Client dibuat di _call_gemini menggunakan google.genai.Client
    
    def analyze_segments(self, segments: List[Dict]) -> List[Dict]:
        """
        Analyze segments and return scored highlights
        Args:
            segments: List of candidate segments
        Returns: List of analyzed segments with scores
        """
        logger.info(f"Analyzing {len(segments)} segments with {self.model}")
        
        analyzed_segments = []
        
        for segment in segments:
            try:
                analysis = self._analyze_single_segment(segment)
                
                if analysis and analysis.get("score", 0) >= 7.0:
                    analyzed_segments.append(analysis)
            
            except Exception as e:
                logger.error(f"Error analyzing segment {segment['segment_id']}: {e}")
                continue
        
        # Sort by score descending
        analyzed_segments.sort(key=lambda x: x["score"], reverse=True)
        
        logger.success(f"Analysis complete: {len(analyzed_segments)} high-quality segments found")
        
        return analyzed_segments
    
    def _analyze_single_segment(self, segment: Dict) -> Optional[Dict]:
        """Analyze a single segment"""
        
        prompt = self._create_analysis_prompt(segment)
        
        if "gpt" in self.model.lower():
            response = self._call_gpt(prompt)
        elif "gemini" in self.model.lower():
            response = self._call_gemini(prompt)
        else:
            raise ValueError(f"Unknown model: {self.model}")
        
        # Parse response
        analysis = self._parse_analysis_response(response, segment)
        
        return analysis
    
    def _create_analysis_prompt(self, segment: Dict) -> str:
        """Create analysis prompt for AI"""
        
        prompt = f"""Analisis segmen podcast berikut untuk potensi viral di TikTok, Instagram Reels, dan YouTube Shorts.

TEKS SEGMEN:
{segment['text']}

DURASI: {segment['duration']:.1f} detik

KRITERIA PENILAIAN:
1. Hook Strength (0-10): Seberapa kuat 3-5 detik pertama menarik perhatian
2. Emotional Impact (0-10): Kekuatan emosi (inspiratif, lucu, kontroversial, mengejutkan)
3. Story Completeness (0-10): Apakah cerita utuh dan tidak menggantung
4. Viral Potential (0-10): Potensi dibagikan dan dikomentari
5. Duration Fit (0-10): Apakah durasi ideal untuk platform vertikal (90-180 detik)

Berikan output dalam format JSON:
{{
  "score": <skor total 0-10>,
  "category": "<HIGHLIGHT KUAT/SEDANG/LEMAH>",
  "emotion": "<emosi utama>",
  "hook_text": "<teks hook 3-5 detik awal>",
  "start_hint": "<petunjuk mulai potongan>",
  "end_hint": "<petunjuk akhir potongan>",
  "editing_style": {{
    "energy_level": "<tinggi/sedang/rendah>",
    "zoom_speaker": <true/false>,
    "subtitle_style": "karaoke"
  }},
  "suggested_title": "<judul menarik untuk video>",
  "viral_subtitle_text": "<teks subtitle yang catchy>",
  "analysis": "<penjelasan singkat kenapa segment ini bagus/tidak>"
}}

Berikan HANYA output JSON, tanpa teks tambahan."""
        
        return prompt
    
    def _call_gpt(self, prompt: str) -> str:
        """Call GPT-4 API"""
        try:
            response = openai.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": "Kamu adalah AI Video Editing Director ahli dalam membuat highlight podcast viral untuk platform vertikal."
                    },
                    {
                        "role": "user",
                        "content": prompt
                    }
                ],
                temperature=0.7,
                max_tokens=1000
            )
            
            return response.choices[0].message.content
            
        except Exception as e:
            logger.error(f"GPT API error: {e}")
            raise
    
    def _call_gemini(self, prompt: str) -> str:
        """Call Gemini API menggunakan google-genai"""
        try:
            client = genai.Client(api_key=settings.GOOGLE_API_KEY)

            response = client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=genai.types.GenerateContentConfig(
                    temperature=0.7,
                    max_output_tokens=1000,
                ),
            )

            return response.text

        except Exception as e:
            logger.error(f"Gemini API error: {e}")
            raise
    
    def _parse_analysis_response(self, response: str, segment: Dict) -> Optional[Dict]:
        """Parse AI response into structured format"""
        try:
            # Extract JSON from response
            json_start = response.find("{")
            json_end = response.rfind("}") + 1
            
            if json_start == -1 or json_end == 0:
                logger.error("No JSON found in response")
                return None
            
            json_str = response[json_start:json_end]
            analysis = json.loads(json_str)
            
            # Add segment info
            result = {
                "segment_id": segment["segment_id"],
                "start": segment["start"],
                "end": segment["end"],
                "duration_seconds": int(segment["duration"]),
                "score": analysis.get("score", 0),
                "category": analysis.get("category", "UNKNOWN"),
                "emotion": analysis.get("emotion", ""),
                "hook_text": analysis.get("hook_text", ""),
                "start_hint": analysis.get("start_hint", ""),
                "end_hint": analysis.get("end_hint", ""),
                "editing_style": analysis.get("editing_style", {}),
                "suggested_title": analysis.get("suggested_title", ""),
                "viral_subtitle_text": analysis.get("viral_subtitle_text", ""),
                "text": segment["text"]
            }
            
            return result
            
        except json.JSONDecodeError as e:
            logger.error(f"JSON parsing error: {e}")
            logger.error(f"Response: {response}")
            return None
        except Exception as e:
            logger.error(f"Error parsing analysis response: {e}")
            return None
    
    def select_best_clips(
        self,
        analyzed_segments: List[Dict],
        max_clips: int = 3
    ) -> List[Dict]:
        """
        Select the best clips from analyzed segments
        Args:
            analyzed_segments: List of analyzed segments
            max_clips: Maximum number of clips to select
        Returns: List of selected clips
        """
        # Already sorted by score in analyze_segments
        selected = analyzed_segments[:max_clips]
        
        logger.info(f"Selected {len(selected)} best clips")
        
        return selected