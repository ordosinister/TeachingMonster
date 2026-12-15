"""Renderer for SOP v2: full-screen slide images with subtitle overlays.

Builds an HTML player that auto-advances slides, displays subtitles at their
timestamps, and records the viewport to MP4 via Playwright + ffmpeg.
"""

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile

logger = logging.getLogger(__name__)

_PLAYER_TEMPLATE = """
<!DOCTYPE html>
<html lang="zh-TW">
<head>
<meta charset="UTF-8">
<title>SOP Player</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  html, body { width: 100%; height: 100%; overflow: hidden; background: #000; }
  #stage { position: relative; width: 100%; height: 100%; }
  .slide {
    position: absolute; top: 0; left: 0; width: 100%; height: 100%;
    opacity: 0; z-index: 0;
    display: flex; align-items: center; justify-content: center;
  }
  .slide.active { opacity: 1; z-index: 10; }
  .slide-bg {
    position: absolute; top: 0; left: 0; width: 100%; height: 100%;
    object-fit: contain;
    background: #000;
  }
  #subtitle-overlay {
    position: fixed;
    bottom: 0;
    left: 0;
    width: 100%;
    text-align: center;
    pointer-events: none;
    z-index: 100;
    background: rgba(0, 0, 0, 0.75);
    padding: 24px 40px;
  }
  .subtitle-text {
    display: inline-block;
    font-family: "Microsoft JhengHei", "PingFang TC", "Noto Sans TC", sans-serif;
    font-size: 36px;
    color: #fff;
    text-shadow: 0 2px 4px rgba(0,0,0,0.9);
    padding: 8px 16px;
    line-height: 1.5;
    opacity: 0;
    transition: opacity 0.2s ease;
  }
</style>
</head>
<body>
<div id="stage">
{{SLIDES_HTML}}
</div>
<div id="subtitle-overlay">
    <div class="subtitle-text"></div>
  </div>
<script>
const durations = {{DURATIONS_JS}};
const allSubtitles = {{SUBTITLES_JS}};
let current = 0;
const slides = document.querySelectorAll(".slide");
const subtitleText = document.querySelector(".subtitle-text");
let subtitleTimers = [];

function clearSubtitleTimers() {
  subtitleTimers.forEach(t => clearTimeout(t));
  subtitleTimers = [];
}

function updateSubtitle(slideIndex) {
  clearSubtitleTimers();
  if (!subtitleText) return;
  subtitleText.textContent = "";
  subtitleText.style.opacity = "0";

  const segments = allSubtitles[slideIndex] || [];
  segments.forEach(seg => {
    subtitleTimers.push(setTimeout(() => {
      subtitleText.textContent = seg.text;
      subtitleText.style.opacity = "1";
    }, seg.start * 1000));

    subtitleTimers.push(setTimeout(() => {
      subtitleText.style.opacity = "0";
    }, seg.end * 1000));
  });
}

function show(idx) {
  slides.forEach((s, i) => s.classList.toggle("active", i === idx));
  updateSubtitle(idx);
}

function next() {
  current++;
  if (current >= slides.length) return;
  show(current);
  setTimeout(next, durations[current] * 1000);
}

show(0);
setTimeout(next, durations[0] * 1000);
</script>
</body>
</html>
"""


def _get_audio_duration(audio_path: str) -> float:
    """Return MP3 duration in seconds, or 5.0 on failure."""
    from mutagen.mp3 import MP3
    if not os.path.isfile(audio_path):
        logger.warning("Audio file not found: %s", audio_path)
        return 5.0
    try:
        audio = MP3(audio_path)
        return float(audio.info.length)
    except Exception as e:
        logger.warning("Could not read duration from %s: %s", audio_path, e)
        return 5.0


def _read_subtitle_data(subtitle_path: str):
    """Read subtitle JSON and return list of segment dicts."""
    if not os.path.isfile(subtitle_path):
        return []
    try:
        with open(subtitle_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("segments", [])
    except Exception as e:
        logger.warning("Could not read subtitles from %s: %s", subtitle_path, e)
        return []


def _escape_html(text: str) -> str:
    """Basic HTML escaping."""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', '&quot;')
    )


def _build_slide_div(slide_index: int, image_path: str) -> str:
    """Build a single slide div HTML with base64-embedded image only."""
    if image_path and os.path.isfile(image_path):
        with open(image_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        img_src = f"data:image/png;base64,{b64}"
    else:
        logger.warning("Image not found for slide %d: %s", slide_index + 1, image_path)
        img_src = ""

    active_cls = " active" if slide_index == 0 else ""
    div = f'  <div class="slide{active_cls}">\n    <img src="{img_src}" class="slide-bg" alt="slide {slide_index + 1}">\n  </div>'
    return div


def _collect_subtitles(image_files: list, subtitle_dir: str) -> dict:
    """Collect subtitle data for all slides as {slide_index: [{text, start, end}]}"""
    subtitles = {}
    for img_file in image_files:
        match = re.search(r"slide_(\d+)_image", img_file)
        if not match:
            continue
        slide_num = int(match.group(1))
        subtitle_path = os.path.join(subtitle_dir, f"slide_{slide_num}_subtitles.json")
        segments = _read_subtitle_data(subtitle_path)
        slide_subs = []
        for seg in segments:
            text = seg.get("corrected_text") or seg.get("original_stt_text", "")
            if not text:
                continue
            slide_subs.append({
                "text": text,
                "start": round(float(seg.get("start_time", 0.0)), 3),
                "end": round(float(seg.get("end_time", 0.0)), 3),
            })
        subtitles[slide_num - 1] = slide_subs
    return subtitles


def _build_player_html(slide_divs: list, durations: list, subtitles: dict, output_path: str):
    """Build player HTML with auto-advancing slides and global subtitle overlay."""
    durations_js = json.dumps([round(d, 2) for d in durations])
    slides_html = "\n".join(slide_divs)
    subtitles_js = json.dumps(subtitles, ensure_ascii=False)

    html = _PLAYER_TEMPLATE.replace("{{SLIDES_HTML}}", slides_html)
    html = html.replace("{{DURATIONS_JS}}", durations_js)
    html = html.replace("{{SUBTITLES_JS}}", subtitles_js)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)

    logger.info("Player HTML saved to %s", output_path)
    return output_path


async def _record_video(player_html_path: str, output_dir: str, total_duration: float):
    """Record player HTML to silent video via Playwright."""
    from playwright.async_api import async_playwright

    video_dir = os.path.join(output_dir, "video_raw")
    os.makedirs(video_dir, exist_ok=True)

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        context = await browser.new_context(
            viewport={"width": 1920, "height": 1080},
            record_video_dir=video_dir,
            record_video_size={"width": 1920, "height": 1080},
        )
        page = await context.new_page()
        file_url = "file:///" + os.path.abspath(player_html_path).replace("\\", "/")
        await page.goto(file_url, wait_until="networkidle")
        await page.wait_for_timeout(1000)
        buffer_ms = 2000
        wait_ms = int(total_duration * 1000) + buffer_ms
        await page.wait_for_timeout(wait_ms)
        await context.close()
        await browser.close()

    video_files = [f for f in os.listdir(video_dir) if f.endswith(".webm")]
    if not video_files:
        raise RuntimeError("No video file generated by Playwright")
    video_files.sort(key=lambda fn: os.path.getmtime(os.path.join(video_dir, fn)), reverse=True)
    raw_video = os.path.join(video_dir, video_files[0])
    return raw_video


def _mix_audio_to_video(video_path: str, audio_paths: list, audio_durations: list, output_path: str):
    """Mix audio tracks into video using ffmpeg concat."""
    concat_lines = []
    for ap, dur in zip(audio_paths, audio_durations):
        if ap and os.path.isfile(ap):
            abs_path = os.path.abspath(ap).replace("\\", "/")
            concat_lines.append(f"file '{abs_path}'")
            concat_lines.append(f"duration {round(dur, 2)}")

    if not concat_lines:
        logger.warning("No valid audio files, copying video without audio")
        shutil.copy(video_path, output_path)
        return output_path

    with tempfile.TemporaryDirectory() as tmpdir:
        concat_file = os.path.join(tmpdir, "audio_concat.txt")
        with open(concat_file, "w", encoding="utf-8") as f:
            f.write("\n".join(concat_lines) + "\n")

        merged_audio = os.path.join(tmpdir, "merged_audio.mp3")
        cmd_concat = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", concat_file,
            "-c", "copy", merged_audio,
        ]
        logger.info("Merging audio: %s", " ".join(cmd_concat))
        subprocess.run(cmd_concat, check=True, capture_output=True)

        cmd_mix = [
            "ffmpeg", "-y",
            "-i", video_path,
            "-i", merged_audio,
            "-c:v", "libx264", "-preset", "medium", "-crf", "23",
            "-c:a", "aac", "-b:a", "192k",
            "-pix_fmt", "yuv420p",
            "-shortest", output_path,
        ]
        logger.info("Mixing audio into video: %s", " ".join(cmd_mix))
        subprocess.run(cmd_mix, check=True, capture_output=True)

    logger.info("Final video saved to %s", output_path)
    return output_path


def render(source_dir: str, output_dir: str = None):
    """Full render pipeline for SOP v2.

    Args:
        source_dir: Directory containing image/, audio/, subtitle/ folders.
        output_dir: Where to write player.html and output.mp4.
                    Defaults to source_dir/video.

    Returns:
        dict with keys: player_path, raw_video_path, final_video_path.
    """
    if output_dir is None:
        output_dir = os.path.join(source_dir, "video")
    os.makedirs(output_dir, exist_ok=True)

    image_dir = os.path.join(source_dir, "image")
    audio_dir = os.path.join(source_dir, "audio")
    subtitle_dir = os.path.join(source_dir, "subtitle")

    if not os.path.isdir(image_dir):
        raise ValueError(f"Image directory not found: {image_dir}")

    image_files = sorted(
        [f for f in os.listdir(image_dir) if f.startswith("slide_") and f.endswith("_image.png")],
        key=lambda x: int(re.search(r"slide_(\d+)_image", x).group(1)),
    )

    if not image_files:
        raise ValueError(f"No slide images found in {image_dir}")

    slide_divs = []
    durations = []
    audio_paths = []

    for img_file in image_files:
        match = re.search(r"slide_(\d+)_image", img_file)
        if not match:
            continue
        slide_num = int(match.group(1))

        image_path = os.path.join(image_dir, img_file)
        audio_path = os.path.join(audio_dir, f"slide_{slide_num}_audio.mp3")

        audio_paths.append(audio_path)
        duration = _get_audio_duration(audio_path)
        durations.append(duration)

        slide_divs.append(_build_slide_div(slide_num - 1, image_path))
        logger.info(
            "Prepared slide %d (duration=%.2fs)",
            slide_num,
            duration,
        )

    subtitles = _collect_subtitles(image_files, subtitle_dir)

    player_path = os.path.join(output_dir, "player.html")
    _build_player_html(slide_divs, durations, subtitles, player_path)

    total_duration = sum(durations)
    logger.info("Recording video with Playwright (total_duration=%.2fs)", total_duration)
    raw_video = asyncio.run(_record_video(player_path, output_dir, total_duration))

    final_video = os.path.join(output_dir, "output.mp4")
    logger.info("Mixing audio into video")
    _mix_audio_to_video(raw_video, audio_paths, durations, final_video)

    return {
        "player_path": player_path,
        "raw_video_path": raw_video,
        "final_video_path": final_video,
    }


def main(source_dir: str, output_dir: str = None):
    """CLI-friendly entry point."""
    result = render(source_dir, output_dir)
    logger.info("Rendering complete: %s", result["final_video_path"])
    return result
