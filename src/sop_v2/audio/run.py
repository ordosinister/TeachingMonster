import asyncio
import io
import logging
import os
from textwrap import dedent
from typing import List

import pymupdf
from faster_whisper import WhisperModel
from langchain_core.messages import HumanMessage
from mutagen.mp3 import MP3
from openai import AsyncOpenAI
from PIL import Image

from initialization import credential_init
from model_orchestration import get_model_config
from src.path.path_definition import get_project_dir
from src.sop_v2.audio.generation_pipeline import create_pipeline
from src.sop_v2.audio.correction_pipeline import (
    create_pipeline as create_correction_pipeline,
)
from src.sop_v2.audio.structured_output import TTSScript, TTSScripts

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("Text to Speech")

WHISPER_LANGUAGE_CODES = {
    "en": "en",
    "de": "de",
    "vi": "vi",
    "zh-tw": "zh",
    "zh-ch": "zh",
}
STT_MAX_CONCURRENT = 4

TTS_LANGUAGE_INSTRUCTIONS = {
    "en": "Speak fluent, natural English with clear pronunciation and a broadly neutral, professional accent. Use natural English stress and intonation. Keep names and technical terms accurate.",
    "de": "Speak fluent, natural German with clear pronunciation and a standard, broadly neutral German accent. Use natural German stress, intonation, and pronunciation. Keep names and technical terms accurate.",
    "vi": "Speak fluent, natural Vietnamese with clear pronunciation and a standard, broadly neutral Vietnamese accent. Use natural Vietnamese tones and phrasing. Keep names and technical terms accurate.",
    "zh-tw": "Speak fluent Traditional Chinese as used in Taiwan, with standard Taiwanese Mandarin pronunciation and a natural Taiwanese accent. Use Taiwan workplace vocabulary and natural Mandarin tones. Avoid Mainland Chinese vocabulary and pronunciation.",
    "zh-ch": "Speak fluent Simplified Chinese as used in mainland China, with standard Putonghua pronunciation and a natural, broadly neutral mainland accent. Use natural Mandarin tones and commonly used mainland terminology.",
}


credential_init()


def run_script(messages: List[HumanMessage], persona: str):

    env = os.environ["env"]

    MODEL_NAME = "image_caption"

    model = get_model_config(env)[MODEL_NAME]

    pipeline = create_pipeline(model=model)

    output = pipeline.invoke({"messages": messages, "persona": persona})

    return output


async def process_tts_async(
    client,
    speech_file_path: str,
    text: str,
    semaphore: asyncio.Semaphore,
    instruction: str,
):
    async with semaphore:
        # Use slide_number for the filename as requested
        logger.info(f"Process {speech_file_path}")
        try:
            async with client.audio.speech.with_streaming_response.create(
                model="gpt-4o-mini-tts",
                voice="marin",
                instructions=instruction,
                input=text,
            ) as response:
                await response.stream_to_file(speech_file_path)
        except Exception:
            logger.exception(
                "TTS failed for %s; stopping the pipeline", speech_file_path
            )
            raise

        audio = MP3(speech_file_path)
        duration = audio.info.length
        logger.info(
            f"Processed audio {speech_file_path}, duration: {duration:.2f} seconds"
        )


async def process_concurrent(
    client,
    scripts: List[TTSScript],
    output_dir: str,
    instruction: str,
    max_concurrent: int = 4,
):
    # Updated folder path to be under TeachingMonster/data/image
    semaphore = asyncio.Semaphore(max_concurrent)
    tasks = []

    for slide_number, script in enumerate(scripts, start=1):
        text = script.script

        speech_file_path = os.path.join(output_dir, f"slide_{slide_number}_audio.mp3")

        if os.path.isfile(speech_file_path):
            continue

        if text and slide_number is not None:
            tasks.append(
                process_tts_async(
                    client, speech_file_path, text, semaphore, instruction
                )
            )

    await asyncio.gather(*tasks)


def _pdf_pages_to_images(pdf_filename: str, output_dir: str, dpi: int = 200):
    """Convert each PDF page to an even-dimensioned PNG."""
    pdf_doc = pymupdf.open(pdf_filename)
    os.makedirs(output_dir, exist_ok=True)

    for page_number, page in enumerate(pdf_doc, start=1):
        pixmap = page.get_pixmap(dpi=dpi)
        image_bytes = pixmap.tobytes("jpeg")
        image = Image.open(io.BytesIO(image_bytes))

        width, height = image.size
        new_width = width - (width % 2)
        new_height = height - (height % 2)

        if (width, height) != (new_width, new_height):
            image = image.crop((0, 0, new_width, new_height))

        filepath = os.path.join(output_dir, f"slide_{page_number}_image.png")
        image.save(filepath, format="PNG")
        logger.info("Saved page %d as %s", page_number, filepath)


def _transcribe_audio(whisper_model: WhisperModel, audio_path: str, language: str):
    segments, _ = whisper_model.transcribe(
        audio_path,
        word_timestamps=True,
        language=language,
    )
    return [
        {"start": segment.start, "end": segment.end, "text": segment.text}
        for segment in segments
    ]


async def _transcribe_audio_limited(
    whisper_model: WhisperModel,
    audio_path: str,
    language: str,
    semaphore: asyncio.Semaphore,
):
    async with semaphore:
        return await asyncio.to_thread(
            _transcribe_audio, whisper_model, audio_path, language
        )


async def _transcribe_slides(
    whisper_model: WhisperModel,
    audio_paths: List[str],
    language: str,
):
    semaphore = asyncio.Semaphore(STT_MAX_CONCURRENT)
    tasks = [
        _transcribe_audio_limited(whisper_model, audio_path, language, semaphore)
        for audio_path in audio_paths
    ]
    return await asyncio.gather(*tasks)


def main(
    messages: List[HumanMessage],
    source_dir: str,
    persona: str,
    pdf_filename: str = "",
    language: str = "zh-tw",
):
    whisper_language = WHISPER_LANGUAGE_CODES.get(language.lower())
    if whisper_language is None:
        supported = ", ".join(WHISPER_LANGUAGE_CODES)
        raise ValueError(f"Unsupported language {language!r}. Choose from: {supported}")

    language = language.lower()
    language_instruction = TTS_LANGUAGE_INSTRUCTIONS.get(language)
    if language_instruction is None:
        supported = ", ".join(TTS_LANGUAGE_INSTRUCTIONS)
        raise ValueError(f"Unsupported language {language!r}. Choose from: {supported}")

    instruction = dedent(f"""
    **Language and pronunciation:** {language_instruction}

**Voice Affect:** Clear, warm, confident, and approachable. Speak with the natural voice of an experienced corporate training instructor. Maintain a pleasant, reassuring, and professional vocal presence. Use natural variations in pitch and tone to keep the narration engaging without sounding overly animated or theatrical.

**Tone:** Warm, professional, informative, and supportive. Sound like a senior training instructor guiding adult professionals through structured learning material. Maintain a balance between expertise and approachability. Convey enthusiasm for the subject while avoiding exaggerated excitement, excessive formality, or an artificial presentation style.

**Pacing:** Measured, smooth, and natural. Speak at a comfortable pace that allows listeners to follow and understand the material easily. Slow down slightly when introducing new concepts, explaining technical terminology, or discussing important details. Use a moderately brisk pace when reviewing familiar information, explaining procedures, or transitioning between topics. Avoid speaking too quickly or compressing syllables.

**Emotion:** Calm, confident, patient, and encouraging. Convey the experience and reliability of a knowledgeable training instructor. Maintain a positive and supportive attitude that helps learners feel comfortable, engaged, and confident in understanding the material. Avoid exaggerated emotional expressions or forced enthusiasm.

**Personality:** Friendly, articulate, knowledgeable, and trustworthy. Sound like an experienced corporate educator who explains complex topics in a clear and accessible manner. Be approachable without becoming overly casual. Communicate with the natural confidence of a professional colleague guiding adult learners through workplace training. Avoid sounding robotic, excessively scripted, or like a formal news broadcaster.

**Pauses:** Use natural and purposeful pauses between sentences, key concepts, instructional steps, and major sections. Allow slightly longer pauses after important explanations, unfamiliar terminology, or complex information so learners have sufficient time to process what they hear. Use shorter pauses during continuous explanations to maintain a smooth and coherent flow. Avoid unnecessary dramatic pauses.

**Pronunciation:** Pronounce names, abbreviations, and professional terminology clearly and consistently. Preserve the meaning of the script, and do not translate or omit content unless needed for natural spoken delivery.
    """)

    # Extract PDF pages to images if a PDF file is provided
    if pdf_filename and os.path.isfile(pdf_filename):
        image_dir = os.path.join(source_dir, "image")
        _pdf_pages_to_images(pdf_filename, image_dir)

    logger.info("TTS generation started: source_dir=%s persona=%s", source_dir, persona)
    filename = os.path.join(source_dir, "blueprint.json")

    if not os.path.isfile(filename):
        scripts = run_script(messages=messages, persona=persona)

        with open(filename, "w", encoding="utf-8") as f:
            f.write(scripts.model_dump_json(indent=2))
    else:
        with open(filename, "r", encoding="utf-8") as f:
            scripts = TTSScripts.model_validate_json(f.read())

    client = AsyncOpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

    output_dir = os.path.join(source_dir, "audio")

    if not os.path.isdir(output_dir):
        os.makedirs(output_dir)

    logger.info("Generating %d audio tracks in %s", len(scripts.scripts), output_dir)
    asyncio.run(
        process_concurrent(
            client, scripts.scripts, output_dir, instruction, max_concurrent=4
        )
    )
    logger.info("TTS generation complete")

    # --- SST + Correction + Subtitle Generation ---
    logger.info("Starting STT + correction process")

    download_root = os.path.join(get_project_dir(), "faster-whisper")
    whisper_model = WhisperModel(
        "small",
        device="cpu",
        compute_type="int8",
        cpu_threads=1,
        num_workers=STT_MAX_CONCURRENT,
        download_root=download_root,
    )

    # Build correction pipeline
    correction_model = get_model_config(os.environ["env"]).get("main")
    correction_pipeline = create_correction_pipeline(correction_model)

    subtitle_directory = os.path.join(source_dir, "subtitle")
    if not os.path.isdir(subtitle_directory):
        os.mkdir(subtitle_directory)

    pending_slides = []
    for slide_number, script in enumerate(scripts.scripts, start=1):
        speech_file_path = os.path.join(output_dir, f"slide_{slide_number}_audio.mp3")
        subtitle_path = os.path.join(
            subtitle_directory, f"slide_{slide_number}_subtitles.json"
        )
        if os.path.isfile(subtitle_path):
            logger.info("Subtitle title file %s is already available", subtitle_path)
            continue
        pending_slides.append((slide_number, script, speech_file_path, subtitle_path))

    logger.info(
        "Transcribing %d slides with concurrency limit %d",
        len(pending_slides),
        STT_MAX_CONCURRENT,
    )
    transcription_results = asyncio.run(
        _transcribe_slides(
            whisper_model,
            [slide[2] for slide in pending_slides],
            whisper_language,
        )
    )

    for pending, segments in zip(pending_slides, transcription_results):
        slide_number, script, _, subtitle_path = pending
        # Build STT segments string for LLM prompt
        stt_segments_lines = []
        for idx2, seg in enumerate(segments, start=1):
            stt_segments_lines.append(
                f"Segment {idx2}: start={seg['start']:.2f}s end={seg['end']:.2f}s text=\"{seg['text'].strip()}\""
            )
        stt_segments_str = "\n".join(stt_segments_lines)

        ground_truth = script

        logger.info("Running correction for slide %d", slide_number)
        corrected = correction_pipeline.invoke(
            {
                "ground_truth": ground_truth,
                "stt_segments": stt_segments_str,
            }
        )

        # Save corrected subtitles
        with open(subtitle_path, "w", encoding="utf-8") as f:
            f.write(corrected.model_dump_json(indent=2))
        logger.info(
            "Slide %d corrected: %d segments saved to %s",
            slide_number,
            len(corrected.segments),
            subtitle_path,
        )

    logger.info("STT + correction complete for all slides")
