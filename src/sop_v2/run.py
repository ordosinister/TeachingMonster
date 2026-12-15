import argparse
import hashlib
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

from src.path.path_definition import get_project_dir
from src.sop_v2.audio import run as run_audio
from src.sop_v2.extractors.pdf import pdf_data_extraction
from src.sop_v2.renderer import run as run_renderer


def _date_code_from_pdf(pdf_path: Path) -> str:
    date_tokens = re.findall(r"(?<!\d)(\d{6})(?!\d)", pdf_path.stem)
    valid_tokens = []
    for token in date_tokens:
        try:
            datetime.strptime(token, "%y%m%d")
        except ValueError:
            continue
        valid_tokens.append(token)

    if len(valid_tokens) != 1:
        raise ValueError(
            "PDF filename must contain exactly one valid YYMMDD date: "
            f"{pdf_path.name}"
        )
    return valid_tokens[0]


def _request_id_from_pdf(pdf_path: Path) -> str:
    if pdf_path.parent.name.casefold() == "raw_data":
        return pdf_path.parent.parent.name
    return pdf_path.parent.name


def main(pdf_path: str | Path, persona: str, language: str) -> str:
    pdf_path = Path(pdf_path).expanduser().resolve()
    if pdf_path.suffix.lower() != ".pdf":
        raise ValueError(f"{pdf_path.suffix or '(no extension)'} format is not supported")
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")
    if language.lower() not in run_audio.WHISPER_LANGUAGE_CODES:
        supported = ", ".join(run_audio.WHISPER_LANGUAGE_CODES)
        raise ValueError(f"Unsupported language {language!r}. Choose from: {supported}")
    language = language.lower()

    date_code = _date_code_from_pdf(pdf_path)
    request_id = _request_id_from_pdf(pdf_path)
    cache_key = hashlib.sha256(
        f"{pdf_path}::{persona}::{language}".encode("utf-8")
    ).hexdigest()[:16]
    logger.info(
        "SOP pipeline started: pdf_path=%s request_id=%s persona=%s language=%s",
        pdf_path,
        request_id,
        persona,
        language,
    )

    results, messages = pdf_data_extraction(str(pdf_path))

    source_dir = os.path.join(get_project_dir(), "data", request_id, cache_key)
    if not os.path.isdir(source_dir):
        os.makedirs(source_dir)

    logger.info("Extracted %d pages from PDF", len(results))
    run_audio.main(
        messages,
        source_dir,
        persona,
        pdf_filename=str(pdf_path),
        language=language,
    )
    logger.info("Audio generation complete")
    render_result = run_renderer.main(source_dir)
    final_video_path = Path(render_result["final_video_path"])
    if not final_video_path.is_file():
        raise FileNotFoundError(f"Rendered video not found: {final_video_path}")

    destination_dir = (
        Path(
            r"C:\Users\c2608001\OneDrive - ITG Electronics, Inc"
            r"\Internal Training with AI Project"
        )
        / request_id
    )
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination_file = destination_dir / f"{language}_{date_code}.mp4"
    shutil.copy2(final_video_path, destination_file)
    logger.info("Copied generated video to %s", destination_file)
    return str(destination_file)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Generate a SOP training video from a dated PDF file."
    )
    parser.add_argument(
        "pdf_path",
        type=Path,
        help="Source PDF path; its name must contain YYMMDD",
    )
    parser.add_argument(
        "--persona", required=True, help="Target audience description"
    )
    parser.add_argument(
        "--language",
        required=True,
        choices=("en", "de", "vi", "zh-tw", "zh-ch"),
        help="Narration and transcription language",
    )
    args = parser.parse_args()
    os.environ["env"] = "PROD"
    main(args.pdf_path, persona=args.persona, language=args.language)
