"""src_v2 orchestrator: slide content + visual style + two-stage layout + validation + image gen + audio gen + embed + cache + save."""

import hashlib
import json
import logging
import os
from typing import Any

from model_orchestration import get_model_config
from src.blueprint.run import main as generate_slide_content
from src.blueprint.structured_output import LessonBlueprint
from src.pipeline.audio_generator.run import generate_audios, build_instructions
from src.pipeline.renderer.run import render_video
from src.pipeline.subtitle_generator.run import generate_subtitles
from src.pipeline.image_generator.run import generate_images
from src.pipeline.image_generator.visual_style import generate_visual_style, VisualStyle
from src.pipeline.slide_layout.models import SlideImagePrompt, SlideLayout
from src.pipeline.slide_layout.run import generate_slide_layouts_two_stage
from src.pipeline.validator.html_validator import validate_all

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("src_v2")


class _CacheManager:
    """Simple JSON cache manager per pipeline run."""

    def __init__(self, cache_dir: str):
        self.cache_dir = cache_dir
        os.makedirs(self.cache_dir, exist_ok=True)

    def _path(self, stage_name: str) -> str:
        return os.path.join(self.cache_dir, f"{stage_name}.json")

    def exists(self, stage_name: str) -> bool:
        return os.path.isfile(self._path(stage_name))

    def save(self, stage_name: str, data: Any) -> None:
        path = self._path(stage_name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("Cache saved: %s", path)

    def load(self, stage_name: str) -> Any:
        path = self._path(stage_name)
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)


def _compute_cache_key(
    course_requirement: str,
    learning_raw_material: str,
    persona: str,
    language: str,
) -> str:
    raw = f"{course_requirement}::{learning_raw_material}::{persona}::{language.lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


async def run_pipeline(
    course_requirement,
    request_id,
    persona,
    learning_raw_material="",
    layout_semaphore=4,
    image_semaphore=4,
    output_dir=None,
    language="en",
    env=None,
):
    """Run the full src_v2 pipeline with caching, audio generation, and image embedding."""
    env = env or os.environ["env"]

    model = get_model_config(env)["main"]
    cache_key = _compute_cache_key(
        course_requirement, learning_raw_material, persona, language
    )

    if output_dir is None:
        output_dir = os.path.join(os.getcwd(), "data", request_id, cache_key)
    cache = _CacheManager(output_dir)

    # Stage 1: content blueprint
    logger.info("=== Stage 1: Slide Content Generation ===")
    if cache.exists("stage_1_blueprint"):
        logger.info("CACHE HIT: stage_1_blueprint")
        blueprint_data = cache.load("stage_1_blueprint")
        blueprint = LessonBlueprint.model_validate(blueprint_data)
    else:
        _ = generate_slide_content(
            course_requirement=course_requirement,
            request_id=request_id,
            cache_key=cache_key,
            persona=persona,
            learning_raw_material=learning_raw_material,
        )

        with open(os.path.join(output_dir, "blueprint.json"), "r", encoding="utf-8") as f:
            blueprint = LessonBlueprint.model_validate_json(f.read())

        cache.save("stage_1_blueprint", blueprint.model_dump())
    logger.info("Generated %d slides", len(blueprint.slides))

    # Stage 2: unified visual style
    logger.info("=== Stage 2: Unified Visual Style Generation ===")
    if cache.exists("stage_2_visual_style"):
        logger.info("CACHE HIT: stage_2_visual_style")
        vs_data = cache.load("stage_2_visual_style")
        visual_style = VisualStyle.model_validate(vs_data)
    else:
        slides_content = "\n\n".join(
            f"Slide {i+1}: {s.slide_title}\n" + "\n".join(s.slide_content)
            for i, s in enumerate(blueprint.slides)
        )
        visual_style = generate_visual_style(
            model=model,
            course_requirement=course_requirement,
            persona=persona,
            slides_content=slides_content,
        )
        cache.save("stage_2_visual_style", visual_style.model_dump())
    logger.info(
        "Visual style: %s | %s",
        visual_style.style_category,
        visual_style.tone_descriptor,
    )

    # Stage 3: two-stage layout (image prompts -> HTML layouts)
    logger.info("=== Stage 3: Two-Stage Layout Generation ===")
    if cache.exists("stage_3a_image_prompts") and cache.exists("stage_3b_layouts"):
        logger.info("CACHE HIT: stage_3a_image_prompts + stage_3b_layouts")
        ip_data = cache.load("stage_3a_image_prompts")
        layout_data = cache.load("stage_3b_layouts")
        image_prompts = [SlideImagePrompt.model_validate(d) for d in ip_data]
        layouts = [SlideLayout.model_validate(d) for d in layout_data]
    else:
        image_prompts, layouts = await generate_slide_layouts_two_stage(
            model=model,
            slides=blueprint.slides,
            visual_guidance=visual_style.visual_guidance,
            anti_patterns=visual_style.anti_patterns,
            semaphore_limit=layout_semaphore,
        )
        cache.save("stage_3a_image_prompts", [ip.model_dump() for ip in image_prompts])
        cache.save("stage_3b_layouts", [lo.model_dump() for lo in layouts])
    logger.info(
        "Generated %d image prompts + %d layouts", len(image_prompts), len(layouts)
    )

    # Stage 4: validate all HTML
    logger.info("=== Stage 4: HTML Validation ===")
    if cache.exists("stage_4_validation"):
        logger.info("CACHE HIT: stage_4_validation")
        validation = cache.load("stage_4_validation")
    else:
        validation = validate_all(layouts)
        cache.save("stage_4_validation", validation)
    if validation["all_passed"]:
        logger.info("All %d layouts passed validation", len(layouts))
    else:
        logger.warning("Some layouts failed validation")
        for slide, result in validation["details"].items():
            if not result["passed"]:
                logger.warning("  %s: %s", slide, result)

    # Stage 5: generate images
    logger.info("=== Stage 5: Image Generation ===")
    if cache.exists("stage_5_image_paths"):
        logger.info("CACHE HIT: stage_5_image_paths")
        image_paths = cache.load("stage_5_image_paths")
    else:
        image_dir = os.path.join(output_dir, "images")
        image_paths = await generate_images(
            image_prompts=image_prompts,
            layouts=layouts,
            output_dir=image_dir,
            visual_guidance=visual_style.visual_guidance,
            semaphore_limit=image_semaphore,
        )
        cache.save("stage_5_image_paths", image_paths)
    logger.info("Images saved")

    # Stage 6: generate audio (TTS)
    logger.info("=== Stage 6: Audio Generation ===")
    if cache.exists("stage_6_audio"):
        logger.info("CACHE HIT: stage_6_audio")
        audio_cache = cache.load("stage_6_audio")
        audio_paths = audio_cache["paths"]
        audio_durations = audio_cache["durations"]
    else:
        audio_dir = os.path.join(output_dir, "audio")
        instructions = build_instructions(visual_style.tone_descriptor)
        audio_paths, audio_durations = await generate_audios(
            slides=[s.model_dump() for s in blueprint.slides],
            output_dir=audio_dir,
            instructions=instructions,
            semaphore_limit=4,
        )
        cache.save(
            "stage_6_audio", {"paths": audio_paths, "durations": audio_durations}
        )
    logger.info(
        "Audio generation complete: %d/%d succeeded",
        sum(1 for p in audio_paths if p),
        len(audio_paths),
    )


    # Stage 7: generate subtitles (STT + correction)
    logger.info("=== Stage 7: Subtitle Generation ===")
    if cache.exists("stage_7_subtitles"):
        logger.info("CACHE HIT: stage_7_subtitles")
        subtitle_paths = cache.load("stage_7_subtitles")
    else:
        subtitle_dir = os.path.join(output_dir, "subtitle")
        subtitle_paths = generate_subtitles(
            slides=[s.model_dump() for s in blueprint.slides],
            audio_paths=audio_paths,
            output_dir=subtitle_dir,
            model=model,
            language=language,
        )
        cache.save("stage_7_subtitles", subtitle_paths)
    logger.info(
        "Subtitle generation complete: %d/%d succeeded",
        sum(1 for p in subtitle_paths if p),
        len(subtitle_paths),
    )

    # Stage 8: embed images + audio, render video via Playwright
    logger.info("=== Stage 8: Render Video (images + audio + Playwright) ===")
    if cache.exists("stage_8_rendered_video"):
        logger.info("CACHE HIT: stage_8_rendered_video")
        render_result = cache.load("stage_8_rendered_video")
    else:
        render_result = await render_video(
            layouts=layouts,
            image_paths=image_paths,
            audio_paths=audio_paths,
            audio_durations=audio_durations,
            output_dir=output_dir,
            subtitle_paths=subtitle_paths,
        )
        cache.save("stage_8_rendered_video", render_result)
    html_paths = render_result["slide_html_paths"]
    player_path = render_result.get("player_path")
    final_video_path = render_result.get("final_video_path")
    logger.info(
        "Generated %d HTML slides, player: %s, video: %s",
        len(html_paths),
        player_path,
        final_video_path,
    )

    # Stage 9: save results to JSON
    logger.info("=== Stage 9: Save Results ===")
    os.makedirs(output_dir, exist_ok=True)

    output_data = {
        "course_requirement": course_requirement,
        "persona": persona,
        "subtitle_language": language,
        "cache_key": cache_key,
        "visual_style": visual_style.model_dump(),
        "blueprint": [slide.model_dump() for slide in blueprint.slides],
        "image_prompts": [ip.model_dump() for ip in image_prompts],
        "layouts": [layout.model_dump() for layout in layouts],
        "validation": validation,
        "image_paths": image_paths,
        "audio_paths": audio_paths,
        "audio_durations": audio_durations,
        "subtitle_paths": subtitle_paths,
        "html_paths": html_paths,
        "player_path": player_path,
        "final_video_path": final_video_path,
    }

    output_path = os.path.join(output_dir, "result.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output_data, f, ensure_ascii=False, indent=2)
    logger.info("Results saved to %s", output_path)
    return final_video_path


if __name__ == "__main__":
    import argparse
    import asyncio
    import re
    import shutil
    from pathlib import Path

    parser = argparse.ArgumentParser(
        description="Generate a video from a processed document JSON file."
    )
    parser.add_argument(
        "processed_file",
        type=Path,
        help="Processed extraction JSON; provides source material and determines request ID/date",
    )
    parser.add_argument(
        "--course-requirement",
        required=True,
        help="Course topic, learning goals, key points, and scope",
    )
    parser.add_argument(
        "--persona",
        required=True,
        help="Target audience background, region, and language ability",
    )
    parser.add_argument(
        "--language",
        required=True,
        choices=("en", "de", "vi", "zh-tw", "zh-ch"),
        help="Narration language and output filename code",
    )
    args = parser.parse_args()
    processed_file = args.processed_file.expanduser().resolve()
    language_code = args.language

    date_match = re.fullmatch(r"process_(\d{6})", processed_file.stem)
    if not date_match:
        parser.error("processed_file must use the process_<YYMMDD>.json naming format")
    date_code = date_match.group(1)

    course_requirement = args.course_requirement
    persona = args.persona
    os.environ["env"] = "PROD"

    if not processed_file.is_file():
        raise FileNotFoundError(f"Processed JSON not found: {processed_file}")

    processed_data = json.loads(processed_file.read_text(encoding="utf-8"))
    results = processed_data.get("results", [])
    successful_results = [item for item in results if item.get("result")]
    if not successful_results:
        raise ValueError(f"No extraction results found in: {processed_file}")

    learning_raw_material = "\n\n".join(
        f"## Source: {Path(str(item.get('source') or 'Unknown source')).name}\n\n{item['result']}"
        for item in successful_results
    )
    request_id = processed_file.parent.parent.name

    logger.info("Request ID: %s", request_id)
    logger.info("Loaded %s processed source documents", len(successful_results))

    result = asyncio.run(
        run_pipeline(
            course_requirement=course_requirement,
            request_id=request_id,
            persona=persona,
            learning_raw_material=learning_raw_material,
            language=language_code,
        )
    )
    if not result:
        raise RuntimeError("Pipeline completed without producing a video path")

    video_source = Path(result)
    if not video_source.is_file():
        raise FileNotFoundError(f"Generated video not found: {video_source}")

    destination_dir = (
        Path(
            r"C:\Users\c2608001\OneDrive - ITG Electronics, Inc"
            r"\Internal Training with AI Project"
        )
        / request_id
    )
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination_file = destination_dir / f"{language_code}_{date_code}.mp4"
    shutil.copy2(video_source, destination_file)
    logger.info("Copied generated video to %s", destination_file)
    logger.info("Done.")
