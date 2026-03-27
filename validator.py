import logging
from models import AnalyseAssetsResponse, PlanCompositionResponse

logger = logging.getLogger(__name__)

REQUIRED_VARIANT_TYPES = {"safe", "bold", "curiosity_gap", "minimal"}
VALID_ANCHORS = {"left", "right", "centre", "bottom_left", "bottom_right", "top_left", "top_right"}
VALID_VALIGNS = {"top", "centre", "bottom"}
VALID_ROLES = {"primary", "secondary", "accent"}
VALID_EDGE_TREATMENTS = {"white_outline", "glow", "shadow", "none"}
VALID_POSITION_ZONES = {"left_third", "right_third", "top_bar", "bottom_bar", "overlay_centre"}
VALID_TEXT_SIZES = {"large", "medium", "small"}
VALID_TREATMENTS = {"as_is", "blur_soft", "blur_heavy", "colour_grade"}


def validate_extraction_response(response: AnalyseAssetsResponse) -> AnalyseAssetsResponse:
    """Clamp crop coordinates and remove elements that are clearly invalid."""
    warnings = []

    for analysis in response.extraction_analyses:
        valid_elements = []
        for elem in analysis.elements:
            # Clamp crop to valid range
            elem.crop_x = max(0.0, min(0.95, elem.crop_x))
            elem.crop_y = max(0.0, min(0.95, elem.crop_y))

            # Ensure crop doesn't exceed image bounds
            elem.crop_width = max(0.05, min(1.0 - elem.crop_x, elem.crop_width))
            elem.crop_height = max(0.05, min(1.0 - elem.crop_y, elem.crop_height))

            # Discard elements with crops too small to be useful
            if elem.crop_width < 0.05 or elem.crop_height < 0.05:
                warnings.append(
                    f"Image {analysis.image_id} element {elem.element_id}: "
                    f"crop too small ({elem.crop_width:.2f}x{elem.crop_height:.2f}), discarding"
                )
                continue

            # Ensure usable_as is not empty
            if not elem.usable_as:
                elem.usable_as = ["primary_subject"]

            valid_elements.append(elem)

        analysis.elements = valid_elements

    for w in warnings:
        logger.warning(f"[director:validate_extraction] {w}")

    return response


def validate_composition_response(
    response: PlanCompositionResponse,
    element_identity_map: dict[str, str | None]
) -> PlanCompositionResponse:
    """
    Validate and auto-correct composition directives.
    element_identity_map: {element_id: identity_group or None}
    """
    warnings = []
    valid_variants = []

    # Check all 4 required variant types are present
    present_types = {v.variant_type for v in response.variants}
    missing = REQUIRED_VARIANT_TYPES - present_types
    if missing:
        warnings.append(f"Missing variant types: {missing} — model did not produce all 4")

    for variant in response.variants:
        # Validate and clamp each layer
        valid_layers = []
        seen_identities: set[str] = set()

        for layer in variant.layers:
            # Populate identity_group from our map (more reliable than model's output)
            ig = element_identity_map.get(layer.element_id)
            layer.identity_group = ig

            # Enforce identity constraint — same person cannot appear twice
            if ig and ig in seen_identities:
                warnings.append(
                    f"Variant {variant.variant_type}: duplicate identity_group '{ig}' "
                    f"for element {layer.element_id} — dropping duplicate"
                )
                continue

            if ig:
                seen_identities.add(ig)

            # Clamp height_proportion
            layer.position.height_proportion = max(
                0.08, min(0.95, layer.position.height_proportion)
            )

            # Clamp edge_offset
            layer.position.edge_offset = max(
                0.01, min(0.20, layer.position.edge_offset)
            )

            # Validate enum values — fall back to safe defaults
            if layer.position.anchor not in VALID_ANCHORS:
                warnings.append(f"Invalid anchor '{layer.position.anchor}', defaulting to 'right'")
                layer.position.anchor = "right"

            if layer.position.vertical_align not in VALID_VALIGNS:
                layer.position.vertical_align = "centre"

            if layer.role not in VALID_ROLES:
                layer.role = "secondary"

            if layer.edge_treatment not in VALID_EDGE_TREATMENTS:
                layer.edge_treatment = "none"

            valid_layers.append(layer)

        variant.layers = valid_layers

        # Ensure at least one primary layer exists
        if not any(l.role == "primary" for l in variant.layers):
            warnings.append(
                f"Variant {variant.variant_type}: no primary layer — "
                f"promoting first layer to primary"
            )
            if variant.layers:
                variant.layers[0].role = "primary"

        # Validate text composition
        if variant.text.position_zone not in VALID_POSITION_ZONES:
            variant.text.position_zone = "left_third"

        if variant.text.size not in VALID_TEXT_SIZES:
            variant.text.size = "large"

        if variant.background.treatment not in VALID_TREATMENTS:
            variant.background.treatment = "blur_soft"

        # Truncate headline to 7 words
        words = variant.text.headline.strip().split()
        if len(words) > 7:
            variant.text.headline = " ".join(words[:7])
            warnings.append(f"Variant {variant.variant_type}: headline truncated to 7 words")

        valid_variants.append(variant)

    response.variants = valid_variants

    for w in warnings:
        logger.warning(f"[director:validate_composition] {w}")

    return response
