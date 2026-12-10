"""Optional Claude integration. Nothing here is required: every feature works by hand without it.
Claude only proposes a draft. The user reviews it before anything is saved."""
import base64
import os

import httpx

from . import nutrition, settings

API = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_IMAGE = 8 * 1024 * 1024
MEDIA = {"image/jpeg", "image/png", "image/webp", "image/gif"}


class AIError(Exception):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def get_key(user: str) -> str | None:
    """A personal key wins. Otherwise the global key, unless the admin switched it off for this user."""
    mine = settings.get(f"user:{user}:claude_key")
    if mine:
        return mine
    if settings.get(f"user:{user}:global_claude_off") == "1":
        return None
    return settings.get("claude_key") or os.environ.get("ANTHROPIC_API_KEY") or None


def get_model() -> str:
    return settings.get("claude_model") or os.environ.get("CLAUDE_MODEL") or DEFAULT_MODEL


NUM = {"type": ["number", "null"]}
DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"}, "brand": {"type": ["string", "null"]},
        "serving_label": {"type": ["string", "null"], "description": "The serving text exactly as printed, e.g. '1 tbsp (15 mL)'"},
        "serving_size": {**NUM, "description": "The serving size in grams or millilitres"},
        "basis_unit": {"type": "string", "enum": ["g", "ml"]},
        "entered_per": {"type": "string", "enum": ["serving", "100"],
                        "description": "'serving' if the numbers are per serving, '100' if the panel gives per 100 g or ml"},
        "energy": {**NUM, "description": "kcal"}, "protein": NUM, "carbohydrate": NUM, "sugars": NUM,
        "fibre": NUM, "fat": NUM, "saturated_fat": NUM, "sodium": {**NUM, "description": "milligrams"},
        "trans_fat": NUM, "cholesterol": {**NUM, "description": "milligrams"}, "added_sugars": NUM,
        "potassium": {**NUM, "description": "milligrams"}, "calcium": {**NUM, "description": "milligrams"},
        "iron": {**NUM, "description": "milligrams"}, "magnesium": {**NUM, "description": "milligrams"},
        "zinc": {**NUM, "description": "milligrams"}, "phosphorus": {**NUM, "description": "milligrams"},
        "vitamin_a": {**NUM, "description": "micrograms"}, "vitamin_c": {**NUM, "description": "milligrams"},
        "vitamin_d": {**NUM, "description": "micrograms"}, "vitamin_b6": {**NUM, "description": "milligrams"},
        "vitamin_b12": {**NUM, "description": "micrograms"}, "thiamin": {**NUM, "description": "milligrams"},
        "riboflavin": {**NUM, "description": "milligrams"}, "niacin": {**NUM, "description": "milligrams"},
        "folate": {**NUM, "description": "micrograms (DFE)"}, "pantothenic_acid": {**NUM, "description": "milligrams"},
    },
    "required": ["name", "basis_unit", "entered_per"],
}
LABEL_SYSTEM = (
    "You read nutrition facts panels. Copy the numbers exactly as printed. Never estimate, round or fill in a value "
    "that is not visible: use null instead. Report sodium in milligrams and energy in kcal. Report the panel's own "
    "basis: per serving, or per 100 g or ml.")
DESCRIBE_SYSTEM = (
    "You draft an ingredient entry from a short description. These are estimates from general knowledge, per 100 g "
    "or ml, so use entered_per '100'. Use null for anything you are unsure about.")


def _call(client: httpx.Client, key: str, system: str, content: list, tool_name: str) -> dict:
    body = {"model": get_model(), "max_tokens": 1024, "system": system,
            "tools": [{"name": tool_name, "description": "Return the draft ingredient.", "input_schema": DRAFT_SCHEMA}],
            "tool_choice": {"type": "tool", "name": tool_name},
            "messages": [{"role": "user", "content": content}]}
    try:
        r = client.post(API, json=body, timeout=60,
                        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    except httpx.HTTPError as e:
        raise AIError(f"Could not reach Claude ({e.__class__.__name__}).")
    if r.status_code in (401, 403):
        raise AIError("Claude rejected the key. Check it in Settings.", 400)
    if r.status_code == 429:
        raise AIError("Claude is rate limited or out of credit. Try again later.", 429)
    if r.status_code >= 400:
        raise AIError(f"Claude returned an error ({r.status_code}).")
    for block in r.json().get("content", []):
        if block.get("type") == "tool_use":
            return block["input"]
    raise AIError("Claude did not return a draft.")


def to_candidate(d: dict, source: str) -> dict:
    keys = nutrition.KEYS
    return {
        "name": (d.get("name") or "").strip(), "brand": d.get("brand"), "barcode": None,
        "serving_label": d.get("serving_label"), "serving_size": d.get("serving_size"),
        "basis_unit": d.get("basis_unit") or "g", "entered_per": d.get("entered_per") or "serving",
        "values": {k: d[k] for k in keys if d.get(k) is not None}, "source": source,
    }


def read_label(image: bytes, media_type: str, key: str, client: httpx.Client | None = None) -> dict:
    if media_type not in MEDIA:
        raise AIError("Use a JPEG, PNG, WebP or GIF photo.", 415)
    if len(image) > MAX_IMAGE:
        raise AIError("That photo is over 8 MB. Use a smaller one.", 413)
    content = [{"type": "image", "source": {"type": "base64", "media_type": media_type,
                                            "data": base64.b64encode(image).decode()}},
               {"type": "text", "text": "Read this nutrition facts panel and the product name."}]
    own = client is None
    client = client or httpx.Client()
    try:
        return to_candidate(_call(client, key, LABEL_SYSTEM, content, "report_label"), "claude_label")
    finally:
        if own:
            client.close()


def describe(text: str, key: str, client: httpx.Client | None = None) -> dict:
    text = text.strip()
    if not text:
        raise AIError("Describe the product first.", 422)
    own = client is None
    client = client or httpx.Client()
    try:
        return to_candidate(_call(client, key, DESCRIBE_SYSTEM, [{"type": "text", "text": text[:2000]}], "draft_ingredient"),
                            "claude_estimate")
    finally:
        if own:
            client.close()
