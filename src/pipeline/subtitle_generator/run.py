"""Subtitle generation: Whisper STT + LLM correction for src/pipeline."""

import json
import logging
import os
from typing import List, Optional

from faster_whisper import WhisperModel

from model_orchestration import get_model_config
from src.path.path_definition import get_project_dir
from src.pipeline.subtitle_generator.correction_pipeline import create_pipeline
from src.pipeline.subtitle_generator.structured_output import CorrectedSubtitles

logger = logging.getLogger("subtitle_generator")

WHISPER_LANGUAGE_CODES = {
    "en": "en",
    "de": "de",
    "vi": "vi",
    "zh-tw": "zh",
    "zh-ch": "zh",
}


def _load_whisper_model() -> WhisperModel:
    """Load the faster-whisper small model once using CPU int8 inference."""
    download_root = os.path.join(get_project_dir(), "faster-whisper")
    return WhisperModel(
        "small",
        device="cpu",
        compute_type="int8",
        download_root=download_root,
    )


def _transcribe_audio(
    whisper_model: WhisperModel, audio_path: str, language: str
) -> dict:
    """Transcribe audio with word-level timestamps."""
    language_code = WHISPER_LANGUAGE_CODES.get(language.lower())
    if language_code is None:
        supported = ", ".join(WHISPER_LANGUAGE_CODES)
        raise ValueError(f"Unsupported language {language!r}. Choose from: {supported}")

    segments, _ = whisper_model.transcribe(
        audio_path,
        word_timestamps=True,
        language=language_code,
    )
    return {
        "segments": [
            {"start": segment.start, "end": segment.end, "text": segment.text}
            for segment in segments
        ]
    }


def _build_stt_segments_str(result: dict) -> str:
    """Convert Whisper result segments to a formatted string for LLM prompt."""
    lines = []
    for idx, seg in enumerate(result["segments"], start=1):
        lines.append(
            f"Segment {idx}: start={seg['start']:.2f}s end={seg['end']:.2f}s text=\"{seg['text'].strip()}\""
        )
    return "\n".join(lines)


def _generate_one_subtitle(
    whisper_model,
    correction_pipeline,
    slide_idx: int,
    audio_path: str,
    ground_truth: str,
    output_path: str,
    language: str,
) -> Optional[str]:
    """Generate subtitle JSON for a single slide."""
    if os.path.isfile(output_path):
        logger.info("Subtitle slide_%02d already exists: %s", slide_idx + 1, output_path)
        return output_path

    if not os.path.isfile(audio_path):
        logger.warning("Audio not found for slide_%02d: %s", slide_idx + 1, audio_path)
        return None

    logger.info("Transcribing slide_%02d: %s", slide_idx + 1, audio_path)
    result = _transcribe_audio(whisper_model, audio_path, language)
    stt_segments_str = _build_stt_segments_str(result)

    logger.info("Running correction for slide_%02d", slide_idx + 1)
    corrected = correction_pipeline.invoke({
        "ground_truth": ground_truth,
        "stt_segments": stt_segments_str,
    })

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(corrected.model_dump_json(indent=2))

    logger.info(
        "Slide_%02d corrected: %d segments saved to %s",
        slide_idx + 1,
        len(corrected.segments),
        output_path,
    )
    return output_path


def generate_subtitles(
    slides: List[dict],
    audio_paths: List[Optional[str]],
    output_dir: str,
    model=None,
    language: str = "en",
) -> List[Optional[str]]:
    """Generate corrected subtitles for all slides.

    Args:
        slides: List of slide dicts with "speaker_notes" key.
        audio_paths: Parallel list of MP3 file paths.
        output_dir: Directory to write subtitle JSON files.
        model: Optional LLM model for correction. If None, loads from config.
        language: Narration language code (en, de, vi, zh-tw, or zh-ch).

    Returns:
        List of subtitle JSON file paths (None if generation failed).
    """
    os.makedirs(output_dir, exist_ok=True)

    # Load Whisper model once
    whisper_model = _load_whisper_model()

    # Build correction pipeline if model not provided
    if model is None:
        env = os.environ.get("env", "PROD")
        model = get_model_config(env).get("main")

    correction_pipeline = create_pipeline(model)

    subtitle_paths = []
    for idx, (slide, audio_path) in enumerate(zip(slides, audio_paths)):
        ground_truth = slide.get("speaker_notes", "")
        subtitle_path = os.path.join(output_dir, f"slide_{idx + 1:02d}_subtitles.json")

        if not ground_truth.strip():
            logger.info("Skipping slide_%02d (empty speaker_notes)", idx + 1)
            subtitle_paths.append(None)
            continue

        try:
            path = _generate_one_subtitle(
                whisper_model,
                correction_pipeline,
                idx,
                audio_path or "",
                ground_truth,
                subtitle_path,
                language,
            )
            subtitle_paths.append(path)
        except Exception as exc:
            logger.error("Subtitle generation failed for slide_%02d: %s", idx + 1, exc)
            subtitle_paths.append(None)

    logger.info(
        "Subtitle generation complete: %d/%d succeeded",
        sum(1 for p in subtitle_paths if p),
        len(subtitle_paths),
    )
    return subtitle_paths
