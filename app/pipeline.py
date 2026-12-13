"""Tahap 2b — adapter pipeline Cheat Clip PRO (versi backend).

Yang dipakai ulang dari source Cheat Clip PRO (lihat spek §2):
- yt-dlp untuk metadata + download segmen (format batas 1080p,
  --download-sections + --force-keyframes-at-cuts, validasi range).
- Caption YouTube dulu, Whisper belakangan (§2.4) — di backend ini
  Whisper belum terpasang (butuh torch, berat di VM), jadi bila
  caption tidak ada, transkrip kosong dan analisis memakai fallback.
- Fallback deterministik ala synthesize_fallback_clips (§2.5):
  kandidat dari puncak kepadatan transkrip, BUKAN dari LLM.
  Score di sini 0-100 dari kepadatan kata + panjang, bukan
  virality_score LLM — diberi label jelas di hasil.

Yang TIDAK dipakai ulang mentah di sini (tetap di Cheat Clip PRO
Windows / Tahap 2b lanjutan):
- Render FFmpeg lengkap (ASS karaoke per kata, face tracking,
  encoder NVENC/AMF/QSV, judul PNG emoji). Render di sini hanya
  potong segmen + kanvas 1080x1920 sederhana via FFmpeg CLI.
- LLM Gemini / OpenRouter (Tahap 3, 5 agent).
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass


def _nocert() -> bool:
    """Hanya untuk VM sandbox ini yang jaringannya lewat proxy dengan
    sertifikat self-signed (yt-dlp gagal SSL). Default MATI — di
    server/Windows Rizki nanti verifikasi sertifikat tetap jalan.
    Nyalakan hanya dengan env AUTOCLIPPER_YTDLP_NOCERT=1."""
    return os.environ.get("AUTOCLIPPER_YTDLP_NOCERT") == "1"


@dataclass
class TranscriptLine:
    start: float
    end: float
    text: str


@dataclass
class VideoMeta:
    video_id: str
    title: str
    channel: str | None
    duration: float


def extract_video_id(url: str) -> str | None:
    m = re.search(r"(?:v=|/shorts/|/live/|youtu\.be/)([A-Za-z0-9_-]{6,})", url)
    return m.group(1) if m else None


def fetch_metadata(url: str) -> VideoMeta:
    """Metadata via yt-dlp, tanpa download (skip_download)."""
    import yt_dlp

    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": 15,
        "retries": 1,
        "nocheckcertificate": _nocert(),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return VideoMeta(
        video_id=info.get("id", "") or "",
        title=info.get("title", "") or "",
        channel=info.get("channel") or info.get("uploader"),
        duration=float(info.get("duration") or 0),
    )


def fetch_transcript(video_id: str, languages=("id", "en")) -> list[TranscriptLine]:
    """Caption YouTube via youtube-transcript-api (tier caption, §2.4)."""
    from youtube_transcript_api import YouTubeTranscriptApi

    try:
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=list(languages))
    except Exception:
        return []
    lines: list[TranscriptLine] = []
    for seg in fetched:
        lines.append(TranscriptLine(
            start=float(seg.start), end=float(seg.start + seg.duration), text=seg.text.strip(),
        ))
    return [ln for ln in lines if ln.text]


CLIP_RANGES = {
    "15s": (12, 25, 15),
    "30s": (20, 48, 30),
    "60s": (40, 85, 60),
    "auto": (18, 90, 30),
}


def synthesize_candidates(
    lines: list[TranscriptLine], duration_pref: str, target_count: int = 6,
) -> list[dict]:
    """Fallback deterministik: bagi transkrip jadi jendela, skor dari
    kepadatan kata. Judul dari kata-kata pertama baris, maks ~6 kata.
    Bila tidak ada transkrip sama sekali, kembalikan [] (bukan mengarang)."""
    if not lines:
        return []
    min_s, max_s, target_s = CLIP_RANGES.get(duration_pref, CLIP_RANGES["30s"])
    # Jendela berurutan sepanjang target_s, geser setengah jendela.
    step = max(target_s // 2, 10)
    windows: list[dict] = []
    start = int(lines[0].start)
    end_limit = int(lines[-1].end)
    while start < end_limit and len(windows) < target_count * 3:
        window_lines = [ln for ln in lines if start <= ln.start < start + target_s]
        if window_lines:
            words = sum(len(ln.text.split()) for ln in window_lines)
            dur = min(target_s, end_limit - start)
            if dur >= min_s:
                # Score: kepadatan kata per detik, dinormalisasi kasar ke 40-95.
                density = words / max(dur, 1)
                score = int(min(95, max(40, 40 + density * 18)))
                first_text = window_lines[0].text
                title_words = first_text.split()[:6]
                title = " ".join(title_words).upper()
                windows.append({
                    "title": title or "MOMEN MENARIK",
                    "start_seconds": start,
                    "end_seconds": start + dur,
                    "score": score,
                    "quote": window_lines[len(window_lines) // 2].text,
                })
        start += step
    windows.sort(key=lambda w: w["score"], reverse=True)
    # Dedup: buang bila overlap / durasi terpendek >= 0,5 (aturan spek §2.5).
    kept: list[dict] = []
    for w in windows:
        overlap = False
        for k in kept:
            inter = min(w["end_seconds"], k["end_seconds"]) - max(w["start_seconds"], k["start_seconds"])
            if inter > 0 and inter / min(w["end_seconds"] - w["start_seconds"],
                                         k["end_seconds"] - k["start_seconds"]) >= 0.5:
                overlap = True
                break
        if not overlap:
            kept.append(w)
        if len(kept) >= target_count:
            break
    kept.sort(key=lambda w: w["start_seconds"])
    return kept


def render_clip_simple(source_url: str, start: float, end: float, output_path: str) -> str:
    """Render sederhana: unduh segmen via yt-dlp lalu FFmpeg ke 1080x1920.
    Bukan render lengkap Cheat Clip PRO (tanpa ASS/face tracking)."""
    import yt_dlp

    section = f"*{int(start)}-{int(end)}"
    opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "outtmpl": output_path.replace(".mp4", ".raw.%(ext)s"),
        "download_sections": [section],
        "force_keyframes_at_cuts": True,
        "merge_output_format": "mp4",
        "nocheckcertificate": _nocert(),
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([source_url])
    import glob
    import os
    raw = glob.glob(output_path.replace(".mp4", ".raw.*"))
    if not raw:
        raise RuntimeError("Segmen gagal diunduh")
    raw_file = raw[0]
    tmp_path = output_path + ".tmp.mp4"
    try:
        cmd = [
            "ffmpeg", "-y", "-i", raw_file,
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,"
                   "crop=1080:1920,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            tmp_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg gagal: {proc.stderr[-500:]}")
        # Pindah atomik — file hasil hanya muncul bila render benar-benar selesai.
        os.replace(tmp_path, output_path)
    finally:
        if os.path.exists(raw_file):
            os.remove(raw_file)
        if os.path.exists(tmp_path) and not os.path.exists(output_path):
            os.remove(tmp_path)
    return output_path
