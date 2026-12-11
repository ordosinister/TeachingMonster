import hashlib
import logging
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

from src.path.path_definition import get_project_dir
from src.sop_v2.audio import run as run_audio
from src.sop_v2.extractors.pdf import pdf_data_extraction
from src.sop_v2.renderer import run as run_renderer


def main(filename: str, persona: str):
    logger.info("SOP pipeline started: filename=%s persona=%s", filename, persona)

    if filename.endswith("pdf"):
        request_id = hashlib.sha256(filename.encode("utf-8")).hexdigest()
        results, messages = pdf_data_extraction(filename)
    else:
        raise ValueError(f"{filename} format is not supported")

    source_dir = os.path.join(get_project_dir(), "data", request_id)
    if not os.path.isdir(source_dir):
        os.makedirs(source_dir)

    logger.info("Extracted %d pages from PDF", len(results))
    run_audio.main(messages, source_dir, persona, pdf_filename=filename)
    logger.info("Audio generation complete")
    run_renderer.main(source_dir)
    logger.info("Video rendering complete: output in %s", source_dir)


if __name__ == "__main__":

    os.environ['env'] = 'PROD'

    pdf_path = "data/發票報銷工具教學_ITG.pdf"
    persona = "由梁惠珍開發。"

    main(filename=pdf_path, persona=persona)