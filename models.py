from pydantic import BaseModel, Field
from typing import Optional


# ── Shared ────────────────────────────────────────────────────────────────────

class VideoContext(BaseModel):
    title: str
    topic_summary: str
    key_message: str
    emotion_target: str  # curiosity | shock | warmth | hype | authority
    headline_options: list[str] = Field(default_factory=list)


class CreatorStyle(BaseModel):
    archetype: str       # face_forward | text_dominant | split_panel | cinematic_wide | product_focus | curiosity_gap
    colour_temperature: str  # warm | neutral | cool
    font_weight: str         # regular | bold | black


# ── Analyse Assets ─────────────────────────────────────────────────────────────

class ExtractionImage(BaseModel):
    image_id: str
    url: str          # presigned S3 URL — director fetches the image itself
    user_label: Optional[str] = None


class AnalyseAssetsRequest(BaseModel):
    job_id: str
    extraction_images: list[ExtractionImage]   # 1–6 images user wants objects extracted from
    background_images: list[ExtractionImage]   # 0–4 images user marked as backgrounds
    video_context: VideoContext


class DetectedElement(BaseModel):
    element_id: str
    type: str        # person | object | scene_element
    description: str
    # Proportional crop — 0.0 to 1.0 fractions of image dimensions
    # These are NEVER absolute pixel coordinates
    crop_x: float = Field(ge=0.0, le=1.0)
    crop_y: float = Field(ge=0.0, le=1.0)
    crop_width: float = Field(ge=0.05, le=1.0)
    crop_height: float = Field(ge=0.05, le=1.0)
    extraction_method: str  # full_body | upper_body | tight_object | loose_object
    usable_as: list[str]    # primary_subject | secondary_subject | accent_object
    quality: str            # high | medium | low
    identity_group: Optional[str] = None  # e.g. "presenter_glasses" — same person across images
    reasoning: str


class ImageAnalysis(BaseModel):
    image_id: str
    elements: list[DetectedElement]
    overall_quality: str   # excellent | good | marginal
    background_potential: bool  # could this also work as a background if blurred?


class BackgroundAnalysis(BaseModel):
    image_id: str
    description: str       # what the model sees in the background
    mood: str              # what emotional tone it conveys
    suggested_treatment: str  # as_is | blur_soft | blur_heavy | colour_grade
    archetype_fit: list[str]  # which thumbnail archetypes this suits
    colour_notes: str         # dominant colours and temperature


class AnalyseAssetsResponse(BaseModel):
    job_id: str
    extraction_analyses: list[ImageAnalysis]
    background_analyses: list[BackgroundAnalysis]
    processing_ms: int


# ── Plan Composition ───────────────────────────────────────────────────────────

class ExtractedElement(BaseModel):
    element_id: str
    image_id: str
    preview_url: str      # small JPEG preview for model to see — your pipeline generates this
    description: str
    usable_as: list[str]
    identity_group: Optional[str] = None


class BackgroundOption(BaseModel):
    bg_id: str
    type: str             # user_selected | generated
    preview_url: str
    description: str


class PlanCompositionRequest(BaseModel):
    job_id: str
    extracted_elements: list[ExtractedElement]
    background_options: list[BackgroundOption]
    video_context: VideoContext
    creator_style: CreatorStyle


class LayerPosition(BaseModel):
    anchor: str           # left | right | centre | bottom_left | bottom_right | top_left | top_right
    vertical_align: str   # top | centre | bottom
    # Proportion of canvas height (720px) this element occupies
    height_proportion: float = Field(ge=0.08, le=0.95)
    # Distance from anchor edge as proportion of canvas width (1280px)
    edge_offset: float = Field(ge=0.01, le=0.20)


class CompositionLayer(BaseModel):
    element_id: str
    role: str             # primary | secondary | accent
    position: LayerPosition
    edge_treatment: str   # white_outline | glow | shadow | none
    z_order: int = Field(ge=1, le=10)
    identity_group: Optional[str] = None  # populated by validator


class TextComposition(BaseModel):
    headline: str
    position_zone: str    # left_third | right_third | top_bar | bottom_bar | overlay_centre
    size: str             # large | medium | small
    accent_word: Optional[str] = None
    sub_text: Optional[str] = None


class BackgroundChoice(BaseModel):
    bg_id: str
    treatment: str        # as_is | blur_soft | blur_heavy | colour_grade
    grade_direction: Optional[str] = None  # warm | cool | desaturate


class VariantComposition(BaseModel):
    variant_type: str     # safe | bold | curiosity_gap | minimal
    reasoning: str
    background: BackgroundChoice
    layers: list[CompositionLayer]
    text: TextComposition


class PlanCompositionResponse(BaseModel):
    job_id: str
    variants: list[VariantComposition]
    processing_ms: int
