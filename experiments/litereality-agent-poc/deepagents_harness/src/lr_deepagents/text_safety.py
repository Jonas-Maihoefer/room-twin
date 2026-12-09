"""Remove raw image payloads before any content is sent to the text-only coding model."""

from __future__ import annotations

import re
import json

_DATA_IMAGE = re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+", re.I)


def safe_value(value):
    if isinstance(value, bytes):
        return "[binary content omitted; use analyze_images for visual inspection]"
    if isinstance(value, dict):
        kind = str(value.get("type", "")).lower()
        if kind in {"image", "image_url", "input_image"} or "base64" in value:
            return "[image payload omitted; use analyze_images for visual inspection]"
        return {k: safe_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe_value(item) for item in value]
    if isinstance(value, str):
        return _DATA_IMAGE.sub("[image payload omitted; use analyze_images for visual inspection]", value)
    return value


def text_only(value) -> str:
    clean = safe_value(value)
    return clean if isinstance(clean, str) else json.dumps(clean, ensure_ascii=False, default=str)
