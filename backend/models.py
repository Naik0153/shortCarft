from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class AnalyzeRequest(BaseModel):
    url: str
    clip_length_pref: Literal["60s", "auto", "short", "medium", "long"] = "60s"
    max_clips: int = Field(default=5, ge=1, le=10)
    clip_order: Literal["virality", "chronological", "sequential", "heatmap"] = "virality"
    ai_provider: Literal["auto", "gemini", "openai", "heuristic"] = "auto"
    api_key: Optional[str] = None
    topic_filter: Optional[str] = None


class WordTimestamp(BaseModel):
    word: str
    start: float
    end: float


class TranscriptSegment(BaseModel):
    start: float
    end: float
    text: str
    secondary_text: Optional[str] = None
    words: List[WordTimestamp] = Field(default_factory=list)


class ViralityBreakdown(BaseModel):
    hook: int
    flow: int
    engagement: int
    trend: int


class SocialKit(BaseModel):
    title_options: List[str] = Field(default_factory=list)
    description: str = ""
    hashtags: List[str] = Field(default_factory=list)
    pinned_comment: str = ""


class HeatmapPoint(BaseModel):
    start_time: float
    end_time: float
    value: float


class ClipCandidate(BaseModel):
    id: str
    title: str
    hook_line: str
    start: float
    end: float
    duration: float
    virality_score: int
    breakdown: ViralityBreakdown
    reason: str
    tags: List[str] = Field(default_factory=list)
    transcript: List[TranscriptSegment] = Field(default_factory=list)
    heatmap_peak: float = 0.0
    social_kit: SocialKit = Field(default_factory=SocialKit)


class AnalyzeResponse(BaseModel):
    video_id: str
    youtube_url: str
    title: str
    channel: str
    duration: float
    thumbnail: str
    license: str = "Standard YouTube License"
    is_creative_commons: bool = False
    source_language: str = "en"
    available_languages: List[Dict[str, str]] = Field(default_factory=list)
    analysis_mode: str
    has_transcript: bool
    has_heatmap: bool
    heatmap: List[HeatmapPoint] = Field(default_factory=list)
    clips: List[ClipCandidate] = Field(default_factory=list)
    notice: Optional[str] = None
    is_short: bool = False
    source_width: Optional[int] = None
    source_height: Optional[int] = None
    available_formats: List[Dict[str, Any]] = Field(default_factory=list)


class TranslateCaptionsRequest(BaseModel):
    target_lang: str
    bilingual: bool = False
    segments: List[TranscriptSegment]
    ai_provider: Literal["auto", "gemini", "openai", "heuristic"] = "auto"
    api_key: Optional[str] = None


class TranslateCaptionsResponse(BaseModel):
    target_lang: str
    bilingual: bool
    segments: List[TranscriptSegment]


class CaptionStyle(BaseModel):
    preset: Literal[
        "opus_classic",
        "hormozi_pop",
        "minimal_clean",
        "neon_cyber",
        "mrbeast_impact",
        "none",
    ] = "opus_classic"
    language: str = "en"
    bilingual: bool = False
    position: Literal["bottom", "center", "top"] = "bottom"
    font_size: int = Field(default=62, ge=28, le=110)
    primary_color: str = "#FFFFFF"
    highlight_color: str = "#22C55E"
    power_word_color: str = "#FACC15"
    power_word_highlight: bool = True
    uppercase: bool = True
    words_per_line: int = Field(default=3, ge=1, le=6)
    show_hook_banner: bool = False
    hook_banner_text: Optional[str] = None
    hook_banner_position: Literal["top", "center", "bottom"] = "top"
    hook_banner_scale: float = Field(default=1.0, ge=0.6, le=1.6)
    hook_banner_style: Literal["solid_card", "dark_glass", "accent_pill", "bold_outline"] = "solid_card"
    hook_banner_bg: str = "#FFFFFF"
    hook_banner_color: str = "#111111"
    watermark_text: Optional[str] = None
    watermark_position: Literal[
        "bottom_center", "top_left", "top_center", "top_right", "bottom_left", "bottom_right", "center"
    ] = "bottom_center"
    watermark_scale: float = Field(default=1.0, ge=0.6, le=2.0)
    watermark_style: Literal["clean", "pill", "neon", "bold_outline"] = "clean"
    watermark_color: str = "#FFFFFF"
    permanent_watermark_text: Optional[str] = None
    perm_watermark_position: Literal[
        "top_right", "top_left", "top_center", "bottom_left", "bottom_center", "bottom_right"
    ] = "top_right"
    perm_watermark_scale: float = Field(default=1.0, ge=0.6, le=2.0)
    perm_watermark_style: Literal["pill", "minimal", "outline", "accent"] = "pill"
    credit_text: Optional[str] = None


class RenderRequest(BaseModel):
    video_id: str
    youtube_url: str
    clip_id: str
    title: str = "viral_short"
    start: float
    end: float
    resolution: Literal["4k", "1080p"] = "4k"
    remove_watermark: bool = False
    virality_score: Optional[int] = None
    user_id: Optional[str] = None
    layout: Literal["crop_9_16", "blur_fit", "original"] = "crop_9_16"
    crop_x_offset: float = Field(default=0.5, ge=0.0, le=1.0)
    crop_y_offset: float = Field(default=0.5, ge=0.0, le=1.0)
    frame_zoom: float = Field(default=1.0, ge=0.6, le=2.2)
    retention_bar: Literal["none", "top", "bottom"] = "top"
    hook_zoom: bool = False
    loudnorm: bool = True
    color_polish: bool = True
    enhance_look: Literal["vivid_creator", "warm_cinema", "crisp_clean", "original"] = "vivid_creator"
    hd_sharpen: bool = True
    motion_pulse: bool = False
    studio_audio: bool = True
    mirror_video: bool = False
    pacing_speed: float = Field(default=1.0, ge=0.95, le=1.15)
    voice_clarity: bool = False
    commentary_audio_id: Optional[str] = None
    original_audio_duck: float = Field(default=0.3, ge=0.0, le=1.0)
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)
    transcript: List[TranscriptSegment] = Field(default_factory=list)


class BatchRenderRequest(BaseModel):
    clips: List[RenderRequest]


class PreviewRequest(BaseModel):
    video_id: str
    youtube_url: str
    start: float
    end: float


class JobStatusResponse(BaseModel):
    job_id: str
    clip_id: Optional[str] = None
    title: Optional[str] = None
    status: Literal["queued", "downloading", "rendering", "completed", "failed"]
    progress: int
    message: str
    resolution: str = "4k"
    output_url: Optional[str] = None
    thumbnail_url: Optional[str] = None
    filename: Optional[str] = None
    error: Optional[str] = None


class SignupRequest(BaseModel):
    email: str
    password: str
    full_name: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


class CheckoutRequest(BaseModel):
    target_id: Literal["pro", "team", "topup_250", "topup_1000"]


class DownloaderInspectRequest(BaseModel):
    url: str = Field(..., min_length=4, max_length=2000)
    platform: str = "auto"


class DownloaderPrepareRequest(BaseModel):
    url: str = Field(..., min_length=4, max_length=2000)
    format_id: str = "mp4_best"
    title: str = "shortcraft_media"
    direct_url: Optional[str] = None
