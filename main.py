import asyncio
import base64
import io
import json
import logging
import os
import time
from contextlib import asynccontextmanager

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Security
from fastapi.security.api_key import APIKeyHeader
from openai import OpenAI
from PIL import Image

from models import (
    AnalyseAssetsRequest, AnalyseAssetsResponse,
    PlanCompositionRequest, PlanCompositionResponse,
    ImageAnalysis, BackgroundAnalysis, VariantComposition,
)
from prompts import ANALYSE_ASSETS_SYSTEM_PROMPT, PLAN_COMPOSITION_SYSTEM_PROMPT
from validator import validate_extraction_response, validate_composition_response

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "http://localhost:8000/v1")
MODEL_NAME = os.getenv("VLLM_MODEL_NAME", "qwen2-vl-7b-instruct")
API_KEY = os.getenv("DIRECTOR_API_KEY", "")
MAX_IMAGE_SIZE_PX = int(os.getenv("MAX_IMAGE_RESIZE_PX", "1024"))
VLLM_TIMEOUT_S = int(os.getenv("VLLM_TIMEOUT_S", "180"))

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(key: str = Security(api_key_header)):
    if API_KEY and key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return key


# ── vLLM client ───────────────────────────────────────────────────────────────

vllm_client: OpenAI | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global vllm_client
    vllm_client = OpenAI(base_url=VLLM_BASE_URL, api_key="not-needed", timeout=VLLM_TIMEOUT_S)
    logger.info(f"Director service started. Model: {MODEL_NAME} at {VLLM_BASE_URL}")
    yield
    logger.info("Director service shutting down")


app = FastAPI(title="Repurpo Thumbnail Director", lifespan=lifespan)


# ── Helpers ───────────────────────────────────────────────────────────────────

async def fetch_image_base64(url: str) -> str:
    """Fetch an image from a presigned S3 URL and return as base64 JPEG."""
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        img = Image.open(io.BytesIO(resp.content)).convert("RGB")

    w, h = img.size
    if max(w, h) > MAX_IMAGE_SIZE_PX:
        scale = MAX_IMAGE_SIZE_PX / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def call_vllm(system_prompt: str, user_content: list, max_tokens: int = 6000) -> str:
    """Call vLLM synchronously. FastAPI runs this in a thread pool."""
    if vllm_client is None:
        raise RuntimeError("vLLM client not initialised")

    response = vllm_client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        max_tokens=max_tokens,
        temperature=0.1,
    )
    return response.choices[0].message.content or ""


def parse_json_response(raw: str, context: str) -> dict:
    """Strip markdown fences if present, then parse JSON."""
    text = raw.strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:]
    text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        logger.error(f"[director:{context}] JSON parse failed: {e}\nFirst 500 chars: {raw[:500]}")
        raise HTTPException(
            status_code=422,
            detail=f"Model returned unparseable JSON ({context}): {str(e)}"
        )


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "model": MODEL_NAME,
        "vllm_url": VLLM_BASE_URL,
    }


@app.post("/analyse-assets", response_model=AnalyseAssetsResponse)
async def analyse_assets(
    req: AnalyseAssetsRequest,
    _key: str = Security(require_api_key)
):
    start = time.time()
    logger.info(
        f"[director:analyse] job={req.job_id} "
        f"extraction={len(req.extraction_images)} bg={len(req.background_images)}"
    )

    content: list = []

    if req.extraction_images:
        content.append({
            "type": "text",
            "text": "IMAGES TO EXTRACT FROM (identify what to cut out of each):"
        })
        for img in req.extraction_images:
            b64 = await fetch_image_base64(img.url)
            label = f"image_id={img.image_id}"
            if img.user_label:
                label += f" (user label: {img.user_label})"
            content.append({"type": "text", "text": label})
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
            })

    if req.background_images:
        content.append({
            "type": "text",
            "text": "\nBACKGROUND IMAGES (analyse mood and suitability, do not extract from these):"
        })
        for img in req.background_images:
            b64 = await fetch_image_base64(img.url)
            content.append({"type": "text", "text": f"bg_image_id={img.image_id}"})
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
            })

    vc = req.video_context
    content.append({
        "type": "text",
        "text": f"""
VIDEO CONTEXT:
Title: {vc.title}
Topic: {vc.topic_summary}
Key message: {vc.key_message}
Emotion target: {vc.emotion_target}

Return JSON with this exact structure:
{{
  "extraction_analyses": [
    {{
      "image_id": "<same id as input>",
      "elements": [
        {{
          "element_id": "<unique string like img1_person_a>",
          "type": "person|object|scene_element",
          "description": "<brief description of what this is>",
          "crop_x": <0.0-1.0>,
          "crop_y": <0.0-1.0>,
          "crop_width": <0.0-1.0>,
          "crop_height": <0.0-1.0>,
          "extraction_method": "full_body|upper_body|tight_object|loose_object",
          "usable_as": ["primary_subject"|"secondary_subject"|"accent_object"],
          "quality": "high|medium|low",
          "identity_group": "<string or null>",
          "reasoning": "<why this crop>"
        }}
      ],
      "overall_quality": "excellent|good|marginal",
      "background_potential": <true|false>
    }}
  ],
  "background_analyses": [
    {{
      "image_id": "<same id as input>",
      "description": "<what is in this image>",
      "mood": "<emotional tone>",
      "suggested_treatment": "as_is|blur_soft|blur_heavy|colour_grade",
      "archetype_fit": ["face_forward"|"text_dominant"|"cinematic_wide"|"minimal"],
      "colour_notes": "<dominant colours and temperature>"
    }}
  ]
}}
"""
    })

    raw = await asyncio.get_running_loop().run_in_executor(
        None, call_vllm, ANALYSE_ASSETS_SYSTEM_PROMPT, content, 8000
    )

    parsed = parse_json_response(raw, "analyse-assets")

    extraction_analyses = [
        ImageAnalysis(**a) for a in parsed.get("extraction_analyses", [])
    ]
    background_analyses = [
        BackgroundAnalysis(**b) for b in parsed.get("background_analyses", [])
    ]

    response = AnalyseAssetsResponse(
        job_id=req.job_id,
        extraction_analyses=extraction_analyses,
        background_analyses=background_analyses,
        processing_ms=int((time.time() - start) * 1000),
    )

    validated = validate_extraction_response(response)

    if not validated.extraction_analyses or all(
        len(a.elements) == 0 for a in validated.extraction_analyses
    ):
        raise HTTPException(
            status_code=422,
            detail="Model found no extractable elements in any of the provided images"
        )

    return validated


@app.post("/plan-composition", response_model=PlanCompositionResponse)
async def plan_composition(
    req: PlanCompositionRequest,
    _key: str = Security(require_api_key)
):
    start = time.time()
    logger.info(
        f"[director:compose] job={req.job_id} "
        f"elements={len(req.extracted_elements)} bgs={len(req.background_options)}"
    )

    element_identity_map: dict[str, str | None] = {
        e.element_id: e.identity_group for e in req.extracted_elements
    }

    content: list = []

    content.append({"type": "text", "text": "EXTRACTED ELEMENTS (these have been cut out and are ready to place):"})
    for elem in req.extracted_elements:
        b64 = await fetch_image_base64(elem.preview_url)
        identity_note = f" | identity_group: {elem.identity_group}" if elem.identity_group else ""
        content.append({
            "type": "text",
            "text": f"element_id={elem.element_id} | {elem.description} | usable_as: {', '.join(elem.usable_as)}{identity_note}"
        })
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
        })

    content.append({"type": "text", "text": "\nBACKGROUND OPTIONS:"})
    for bg in req.background_options:
        b64 = await fetch_image_base64(bg.preview_url)
        content.append({
            "type": "text",
            "text": f"bg_id={bg.bg_id} | type={bg.type} | {bg.description}"
        })
        content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
        })

    vc = req.video_context
    cs = req.creator_style
    headline_opts = "\n".join(f"- {h}" for h in vc.headline_options[:3])

    content.append({
        "type": "text",
        "text": f"""
VIDEO CONTEXT:
Title: {vc.title}
Topic: {vc.topic_summary}
Key message: {vc.key_message}
Emotion: {vc.emotion_target}
Headline options:
{headline_opts}

CREATOR STYLE:
Archetype: {cs.archetype}
Colour temperature: {cs.colour_temperature}
Font weight: {cs.font_weight}

Plan exactly 4 thumbnail variants (safe, bold, curiosity_gap, minimal). Return JSON:
{{
  "variants": [
    {{
      "variant_type": "safe|bold|curiosity_gap|minimal",
      "reasoning": "<why this composition>",
      "background": {{
        "bg_id": "<id from background options>",
        "treatment": "as_is|blur_soft|blur_heavy|colour_grade",
        "grade_direction": "warm|cool|desaturate|null"
      }},
      "layers": [
        {{
          "element_id": "<id from extracted elements>",
          "role": "primary|secondary|accent",
          "position": {{
            "anchor": "left|right|centre|bottom_left|bottom_right|top_left|top_right",
            "vertical_align": "top|centre|bottom",
            "height_proportion": <0.08-0.95>,
            "edge_offset": <0.01-0.20>
          }},
          "edge_treatment": "white_outline|glow|shadow|none",
          "z_order": <1-10>
        }}
      ],
      "text": {{
        "headline": "<max 7 words>",
        "position_zone": "left_third|right_third|top_bar|bottom_bar|overlay_centre",
        "size": "large|medium|small",
        "accent_word": "<one word or null>",
        "sub_text": "<optional supporting line or null>"
      }}
    }}
  ]
}}
"""
    })

    raw = await asyncio.get_running_loop().run_in_executor(
        None, call_vllm, PLAN_COMPOSITION_SYSTEM_PROMPT, content, 8000
    )

    parsed = parse_json_response(raw, "plan-composition")

    variants = [VariantComposition(**v) for v in parsed.get("variants", [])]

    response = PlanCompositionResponse(
        job_id=req.job_id,
        variants=variants,
        processing_ms=int((time.time() - start) * 1000),
    )

    return validate_composition_response(response, element_identity_map)
