"""Blueprint generation: creates structured lesson plans from course requirements.

Uses LLM-based pipelines to generate ordered image sequences with titles,
content, speaker notes, and transitions. Includes subject classification,
multi-agent feedback loops, and mathematical validation.
"""

import hashlib
import json
import logging
import os
import shutil

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("blueprint")

from langchain.agents import create_agent
from langchain.agents.middleware.tool_retry import ToolRetryMiddleware
from langchain.agents.middleware.tool_call_limit import ToolCallLimitMiddleware
from langchain_core.exceptions import OutputParserException
from langchain_core.messages import HumanMessage
from glob import glob
from model_orchestration import get_model_config
from src.blueprint.post_processing.consistency_check import run_consistency_check

from src.blueprint.agent import AGENT_INSTRUCTION
from src.blueprint.agent.context import AgentContext
from src.blueprint.agent.finetuning.agent_tool import FineTuningTool
from src.blueprint.agent.slide_audit.agent_tool import SlideAuditTool
from src.blueprint.agent.feedback.agent_tool import FeedbackTool
from src.blueprint.generation_pipeline import (create_presentation_pipeline, create_decompression_pipeline,
                                                             create_background_pipeline)
from src.blueprint.structured_output import LessonBlueprint, StudentProfileInterpretation
from src.path.path_definition import get_project_dir


def main(
    request_id: str,
    cache_key: str,
    course_requirement: str,
    persona: str,
    learning_raw_material: str = "",
) -> str:

    env = os.environ['env']

    model_main = get_model_config(env)['main']
    model_sub = get_model_config(env)['sub']

    logger.info(f"{request_id}")

    # The caller computes the cache key from course_requirement, source material, persona, and language.
    logger.info(f"cache_key: {cache_key}")

    target_dir = os.path.join(get_project_dir(), "data", request_id, cache_key)
    if not os.path.isdir(target_dir):
        os.makedirs(target_dir)

    input_filename = os.path.join(target_dir, "input.json")
    with open(input_filename, "w", encoding="utf-8") as f:
        json.dump(
            {
                "course_requirement": course_requirement,
                "learning_raw_material": learning_raw_material,
                "persona": persona,
            },
            f,
            ensure_ascii=False,
        )

    output_filename = os.path.join(target_dir, "blueprint.json")
    if os.path.isfile(output_filename):
        return cache_key

    draft_dir = os.path.join(target_dir, "draft")
    if not os.path.isdir(draft_dir):
        os.makedirs(draft_dir)

    draft_v0 = os.path.join(draft_dir, "version_0.json")
    pedagogical_state_filename = os.path.join(draft_dir, "pedagogical_state.json")

    if not os.path.isfile(draft_v0):

        background_pipeline = create_background_pipeline(model_main)

        while True:
            try:
                pedagogical_state = background_pipeline.invoke({
                    "course_requirement": course_requirement,
                    "learning_raw_material": learning_raw_material,
                    "student_persona": persona
                })

                with open(pedagogical_state_filename, "w", encoding="utf-8") as f:
                    f.write(pedagogical_state.model_dump_json(indent=2))

                break
            except OutputParserException:
                logger.info(f"{request_id} Background Parsing Error")

        logger.info(f"{request_id} {cache_key} pedagogical_state: {pedagogical_state}")

        presentation_pipeline = create_presentation_pipeline(get_model_config(env)['master'])

        logger.info(f"Start drafting {request_id}/{cache_key}")

        while True:
            try:
                output = presentation_pipeline.invoke({
                    "course_requirement": course_requirement,
                    "learning_raw_material": learning_raw_material,
                    "student_persona": persona,
                    "pedagogical_state": pedagogical_state
                })
                break
            except OutputParserException:
                logger.info(f"{request_id} Drafting Parsing Error")

        with open(draft_v0, "w", encoding="utf-8") as f:
            f.write(output.model_dump_json(indent=2))

    else:
        with open(draft_v0, "r", encoding="utf-8") as f:
            output = LessonBlueprint.model_validate_json(f.read())

        with open(pedagogical_state_filename, "r", encoding="utf-8") as f:
            pedagogical_state = StudentProfileInterpretation.model_validate_json(f.read())


    tools = [
             SlideAuditTool.create(llm=model_main),
             FeedbackTool.create(llm=model_main),
             FineTuningTool.create(llm=model_sub)
             ]

    agent = create_agent(
        model=model_main,
        name="planning_blueprint_reflection_agent",
        tools=tools,
        system_prompt=AGENT_INSTRUCTION,
        middleware=[
            ToolRetryMiddleware(max_retries=2),
            ToolCallLimitMiddleware(exit_behavior='end',
                                    run_limit=4,
                                    tool_name="finetuning_tool")
        ]
    )

    context = AgentContext(
        knowledge_gaps=output.student_profile.knowledge_gaps,
        teaching_adjustments=output.student_profile.teaching_adjustments,
        request_id=request_id,
        cache_key=cache_key,
        feedback=None,
        slide_audit=None,
        persona=persona
    )

    USER_QUERY = "Execute the slide audit and feedback process to improve the slides"

    agent_input = {"messages": HumanMessage(content=USER_QUERY)}
    agent_result = agent.invoke(agent_input, context=context)

    logger.info(agent_result['messages'][-1])

    drafts_final = sorted(glob(f"{os.path.join(target_dir, 'draft')}/*.json"), key=os.path.getmtime)
    with open(drafts_final[-1], "r", encoding="utf-8") as f:
        draft = LessonBlueprint.model_validate_json(f.read())

    decompression_pipeline = create_decompression_pipeline(model=get_model_config(env)['master'],
                                                           pydantic_object=LessonBlueprint)

    while True:
        try:
            logger.info(f"Start the final script generation")
            slide_output = decompression_pipeline.invoke({
                "draft": draft.model_dump_json(),
                "course_requirement": course_requirement,
                "learning_raw_material": learning_raw_material,
                "student_persona": persona,
                "pedagogical_state": pedagogical_state
            })
            break
        except Exception as e:
            logger.info(f"request_id: {request_id}: cache_key: {cache_key}, exception: {e}")

    decompression_dir = os.path.join(target_dir, "decompression")
    if not os.path.isdir(decompression_dir):
        os.makedirs(decompression_dir)

    with open(os.path.join(decompression_dir, "decompressed.json"), "w", encoding="utf-8") as f:
        f.write(slide_output.model_dump_json(indent=2))

    # --- Consistency Check ---
    slide_output = run_consistency_check(
        slide_output,
        course_requirement,
        persona,
        learning_raw_material,
        pedagogical_state,
        target_dir,
        env,
        output_filename,
    )
    # Cache the completed blueprint for future (course_requirement, persona) reuse.
    # _save_to_cache(cache_key, target_dir)

    return cache_key


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate a lesson blueprint.")
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--cache-key", required=True)
    parser.add_argument("--course-requirement", required=True)
    parser.add_argument("--learning-raw-material", required=True)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--environment", default="DEV")
    args = parser.parse_args()

    os.environ["env"] = args.environment
    main(
        request_id=args.request_id,
        cache_key=args.cache_key,
        course_requirement=args.course_requirement,
        persona=args.persona,
        learning_raw_material=args.learning_raw_material,
    )
