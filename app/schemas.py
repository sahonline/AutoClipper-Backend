"""Skema request/response API /api/v1 — dipakai ulang dari spek §5.3."""
from __future__ import annotations

from pydantic import BaseModel, Field

DURATION_PREFS = ("15s", "30s", "60s", "auto")


class JobCreate(BaseModel):
    source_url: str
    duration_pref: str = "30s"
    target_clip_count: str | int = "auto"
    transcript_language: str = "id"
    custom_prompt: str | None = None


class AgentRunOut(BaseModel):
    name: str
    role: str = ""
    status: str
    summary: str = ""


class JobOut(BaseModel):
    job_id: str
    source_url: str
    video_id: str | None = None
    video_title: str | None = None
    duration_pref: str
    status: str
    stage: str
    progress: int
    message: str = ""
    error: str | None = None
    agents: list[AgentRunOut] = []
    created_at: str
    updated_at: str


class CandidateOut(BaseModel):
    id: str
    title: str
    start_seconds: int
    end_seconds: int
    score: int
    quote: str = ""
    selected: bool = False
    is_sample: bool = True


class EditorSettings(BaseModel):
    hook_title: str = ""
    subtitle_style: str = "viral_pop"
    streamer_layout: str = "split_top_cam"
    watermark_enabled: bool = True
    title_font_size: str = "medium"


class JobSelect(BaseModel):
    selected_clip_ids: list[str] = Field(default_factory=list)
    editor_settings: EditorSettings | None = None


class TrimRequest(BaseModel):
    """Tahap 4 — geser start/end kandidat (Step 2)."""
    start_seconds: int
    end_seconds: int


class ThumbnailGenerateRequest(BaseModel):
    clip_id: str
    title: str | None = None


class ThumbnailOut(BaseModel):
    variant: str
    file: str
    score: float
    with_text: bool
    url: str


class ThumbnailSelectRequest(BaseModel):
    variant: str


class PublishRequest(BaseModel):
    platforms: list[str] = Field(default_factory=list)
    schedule_at: str | None = None
    thumbnail_variant: int | None = None
