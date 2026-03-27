#!/bin/bash
# Manual smoke tests for the director service.
# Usage: DIRECTOR_URL=http://your-gpu-ip:8080 DIRECTOR_API_KEY=your-key bash test.sh
#
# IMAGE_URL_1 and IMAGE_URL_2 must be presigned S3 URLs (or any publicly accessible image URL).
# The service fetches images itself, so they must be reachable from the GPU instance.
set -e

DIRECTOR_URL="${DIRECTOR_URL:-http://localhost:8080}"
DIRECTOR_API_KEY="${DIRECTOR_API_KEY:-}"
IMAGE_URL_1="${IMAGE_URL_1:-}"
IMAGE_URL_2="${IMAGE_URL_2:-}"

if [ -z "$IMAGE_URL_1" ]; then
  echo "ERROR: Set IMAGE_URL_1 to a presigned S3 URL of a frame/photo to test with."
  echo "  export IMAGE_URL_1=https://your-bucket.s3.amazonaws.com/..."
  exit 1
fi

pass() { echo "  PASS: $1"; }
fail() { echo "  FAIL: $1"; exit 1; }

# ── Test 1: Health check ──────────────────────────────────────────────────────
echo ""
echo "[1/3] Health check..."
HEALTH=$(curl -sf "$DIRECTOR_URL/health")
echo "$HEALTH" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['status']=='ok'" \
  && pass "health endpoint returns status=ok" \
  || fail "health endpoint did not return status=ok"

# ── Test 2: Analyse assets ────────────────────────────────────────────────────
echo ""
echo "[2/3] POST /analyse-assets..."

BG_IMAGES="[]"
if [ -n "$IMAGE_URL_2" ]; then
  BG_IMAGES="[{\"image_id\": \"bg1\", \"url\": \"$IMAGE_URL_2\"}]"
fi

ANALYSE_PAYLOAD=$(cat <<EOF
{
  "job_id": "test-$(date +%s)",
  "extraction_images": [
    {
      "image_id": "img1",
      "url": "$IMAGE_URL_1",
      "user_label": "presenter"
    }
  ],
  "background_images": $BG_IMAGES,
  "video_context": {
    "title": "How to make better thumbnails",
    "topic_summary": "YouTube thumbnail design tutorial",
    "key_message": "You can make professional thumbnails without design experience",
    "emotion_target": "curiosity",
    "headline_options": ["Make Thumbnails That Actually Get Clicks"]
  }
}
EOF
)

ANALYSE_RESPONSE=$(curl -sf -X POST "$DIRECTOR_URL/analyse-assets" \
  -H "Content-Type: application/json" \
  ${DIRECTOR_API_KEY:+-H "X-API-Key: $DIRECTOR_API_KEY"} \
  -d "$ANALYSE_PAYLOAD")

echo "$ANALYSE_RESPONSE" | python3 -c "
import sys, json
d = json.load(sys.stdin)
assert 'extraction_analyses' in d, 'missing extraction_analyses'
assert len(d['extraction_analyses']) > 0, 'no extraction_analyses entries'
for a in d['extraction_analyses']:
    for e in a['elements']:
        assert e['crop_x'] + e['crop_width'] <= 1.0 + 1e-6, f\"crop x overflow: {e['element_id']}\"
        assert e['crop_y'] + e['crop_height'] <= 1.0 + 1e-6, f\"crop y overflow: {e['element_id']}\"
        assert e['quality'] in ('high', 'medium', 'low'), f\"bad quality: {e['element_id']}\"
        assert len(e['usable_as']) > 0, f\"empty usable_as: {e['element_id']}\"
print('  Elements found:', sum(len(a[\"elements\"]) for a in d['extraction_analyses']))
" && pass "analyse-assets response is valid" || fail "analyse-assets response validation failed"

# Save job_id for next test
JOB_ID=$(echo "$ANALYSE_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['job_id'])")

# ── Test 3: Plan composition (uses a minimal synthetic payload) ───────────────
echo ""
echo "[3/3] POST /plan-composition (synthetic payload)..."

COMPOSE_PAYLOAD=$(cat <<EOF
{
  "job_id": "$JOB_ID",
  "extracted_elements": [
    {
      "element_id": "img1_person_a",
      "image_id": "img1",
      "preview_url": "$IMAGE_URL_1",
      "description": "Presenter, upper body, direct eye contact",
      "usable_as": ["primary_subject"],
      "identity_group": "presenter_male"
    }
  ],
  "background_options": [
    {
      "bg_id": "bg_generated",
      "type": "generated",
      "preview_url": "$IMAGE_URL_1",
      "description": "Blurred studio background"
    }
  ],
  "video_context": {
    "title": "How to make better thumbnails",
    "topic_summary": "YouTube thumbnail design tutorial",
    "key_message": "You can make professional thumbnails without design experience",
    "emotion_target": "curiosity",
    "headline_options": [
      "Make Thumbnails That Actually Get Clicks",
      "The Secret to High CTR Thumbnails",
      "Stop Making Bad Thumbnails"
    ]
  },
  "creator_style": {
    "archetype": "face_forward",
    "colour_temperature": "warm",
    "font_weight": "bold"
  }
}
EOF
)

COMPOSE_RESPONSE=$(curl -sf -X POST "$DIRECTOR_URL/plan-composition" \
  -H "Content-Type: application/json" \
  ${DIRECTOR_API_KEY:+-H "X-API-Key: $DIRECTOR_API_KEY"} \
  -d "$COMPOSE_PAYLOAD")

echo "$COMPOSE_RESPONSE" | python3 -c "
import sys, json
d = json.load(sys.stdin)
assert 'variants' in d, 'missing variants'
variant_types = {v['variant_type'] for v in d['variants']}
required = {'safe', 'bold', 'curiosity_gap', 'minimal'}
missing = required - variant_types
assert not missing, f'missing variant types: {missing}'
for v in d['variants']:
    assert len(v['layers']) > 0, f\"no layers in variant {v['variant_type']}\"
    assert any(l['role'] == 'primary' for l in v['layers']), f\"no primary layer in {v['variant_type']}\"
    words = v['text']['headline'].strip().split()
    assert len(words) <= 7, f\"headline too long in {v['variant_type']}: {v['text']['headline']}\"
    for l in v['layers']:
        assert l['position']['height_proportion'] <= 0.95
        assert l['position']['edge_offset'] <= 0.20
print('  Variants produced:', [v['variant_type'] for v in d['variants']])
" && pass "plan-composition response is valid" || fail "plan-composition response validation failed"

echo ""
echo "=== All tests passed ==="
