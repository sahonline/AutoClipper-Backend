"""Tahap 4 — Thumbnail AI Fase 1 Hybrid untuk Auto Clipper Backend.

Arsitektur yang dipakai: Ruang Thumbnail Shorts sebagai UTAMA
(keputusan Rizki 13 Des 2026) — 3 varian 9:16 dari FRAME ASLI
hasil render, orang/adegan 100% asli, hanya teks komik/panah/
garis kecepatan yang ditambah. Teks utama dari judul final.
Thumbnail Hybrid Cheat Clip PRO Fase 1 hanya cadangan pilih frame.

Alur: ambil N frame dari MP4 hasil render → skor deterministik
(terang + detail, lihat score_frame) → 2 frame terbaik →
V1 frame terbaik tanpa teks, V2 frame terbaik + teks,
V3 frame kedua + teks. Frame TIDAK pernah diambil dari sumber
YouTube — hanya dari MP4 hasil render.

Batasan v1 (jujur): skor wajah belum ada (butuh OpenCV/YuNet,
belum terpasang) — skor hanya terang + detail + posisi tengah.
Font: DejaVuSans-Bold (sistem), bukan font komik khusus.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageStat

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FRAME_COUNT = 9
W, H = 1080, 1920


def _font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except Exception:
        return ImageFont.load_default()


def score_frame(img: Image.Image) -> float:
    """Skor frame 0-1: terang ideal ~0,55 (0,5 bobot) + detail
    (stddev grayscale, 0,5 bobot). Tanpa deteksi wajah di v1."""
    gray = img.convert("L")
    stat = ImageStat.Stat(gray)
    mean = stat.mean[0] / 255.0
    brightness = max(0.0, 1.0 - abs(mean - 0.55) * 2.0)
    detail = min(1.0, (stat.stddev[0] or 0) / 64.0)
    return round(brightness * 0.5 + detail * 0.5, 3)


def video_duration(path: str) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True, timeout=30,
    )
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def extract_frames(video_path: str, count: int = FRAME_COUNT) -> list[tuple[float, Path]]:
    """Ambil `count` frame merata sepanjang video, kembalikan
    (timestamp, path jpg) di temp dir. Frame dipotong ke 1080x1920."""
    duration = video_duration(video_path)
    if duration <= 0:
        raise RuntimeError("Durasi video tidak bisa dibaca")
    tmp = Path(tempfile.mkdtemp(prefix="autoclipper_frames_"))
    out = []
    for i in range(count):
        # Hindari detik 0 dan detik akhir (biasanya hitam/transisi).
        t = duration * (i + 1) / (count + 1)
        frame_path = tmp / f"frame_{i:02d}.jpg"
        proc = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", video_path,
             "-frames:v", "1",
             "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
             str(frame_path)],
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode == 0 and frame_path.exists():
            out.append((t, frame_path))
    if not out:
        raise RuntimeError("Tidak ada frame yang berhasil diekstrak")
    return out


def _wrap_title(title: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    words = title.split()
    lines, cur = [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if font.getlength(trial) <= max_width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:3]


def _draw_comic_text(img: Image.Image, title: str) -> Image.Image:
    """Teks komik gaya FRUNSKY GG: kuning-putih, outline hitam tebal,
    2-3 baris di area atas. Hanya teks + garis kecepatan, gambar
    di bawahnya tetap frame asli."""
    draw = ImageDraw.Draw(img)
    font = _font(110)
    lines = _wrap_title(title, font, W - 120)
    # Kecilkan font bila 3 baris tidak muat.
    while len(lines) > 3 and font.size > 60:
        font = _font(font.size - 10)
        lines = _wrap_title(title, font, W - 120)
    y = 140
    for i, line in enumerate(lines):
        color = "#FFD500" if i == 0 else "#FFFFFF"
        w_text = font.getlength(line)
        x = (W - w_text) / 2
        draw.text((x, y), line, font=font, fill=color,
                  stroke_width=10, stroke_fill="#000000")
        y += font.size + 16
    # Garis kecepatan kuning di tepi bawah.
    for i in range(5):
        x0 = 60 + i * 180
        draw.line([(x0, H - 120), (x0 + 90, H - 220)], fill="#FFD500", width=14)
    return img


def generate_thumbnails(video_path: str, title: str, out_dir: str | Path) -> list[dict]:
    """Buat 3 varian thumbnail dari MP4 hasil render. Kembalikan
    daftar varian + tulis manifest thumbnails.json di out_dir."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = extract_frames(video_path)
    scored = []
    for t, path in frames:
        with Image.open(path) as im:
            scored.append((score_frame(im.copy()), t, path))
    # Bonus posisi: frame tengah sedikit diutamakan.
    scored.sort(key=lambda s: s[0] + 0.05 * (1 - abs(s[1] / (video_duration(video_path) or 1) - 0.5) * 2),
                reverse=True)
    best, second = scored[0], scored[1] if len(scored) > 1 else scored[0]

    variants = []
    for variant, (score, _t, frame_path), with_text in [
        ("v1", best, False),
        ("v2", best, True),
        ("v3", second, True),
    ]:
        with Image.open(frame_path) as im:
            canvas = im.convert("RGB").copy()
        if with_text:
            canvas = _draw_comic_text(canvas, title)
        out_path = out_dir / f"thumb-{variant}.png"
        canvas.save(out_path, "PNG")
        variants.append({
            "variant": variant,
            "file": out_path.name,
            "score": score,
            "with_text": with_text,
        })
    manifest = {"video": os.path.basename(video_path), "title": title, "variants": variants,
                "selected": "v2"}
    (out_dir / "thumbnails.json").write_text(json.dumps(manifest, indent=2))
    return variants


def read_manifest(out_dir: str | Path) -> dict | None:
    p = Path(out_dir) / "thumbnails.json"
    if not p.exists():
        return None
    return json.loads(p.read_text())
