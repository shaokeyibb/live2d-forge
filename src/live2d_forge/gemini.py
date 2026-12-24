"""Nano Banana 3 (gemini-nano-banana-3) through the Gemini Interactions API.

Outputs are saved under the project's art/gen/ with a
JSON sidecar recording the prompt, inputs and settings, so any asset can be traced and regenerated.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import ForgeError

MODEL = "gemini-nano-banana-3"
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
TIMEOUT_SECONDS = 600
RETRY_STATUS = {429, 500, 502, 503, 504}


class GeminiError(ForgeError):
    pass


def api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key and os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as handle:
                key = winreg.QueryValueEx(handle, "GEMINI_API_KEY")[0]
        except OSError:
            key = None
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set", "no-api-key", "set it to a paid-tier Gemini API key, or make the image with another tool: every later step takes any PNG")
    return key


def _image_item(path: Path, role: str) -> dict:
    data = path.read_bytes()
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    item: dict[str, Any] = {"type": "image", "mime_type": mime, "data": base64.b64encode(data).decode("ascii")}
    if role in ("base", "mask"):
        if role == "mask" and mime != "image/png":
            raise GeminiError("a mask must be a PNG")
        item["annotations"] = [{"type": "image_metadata", "reference_type": "base_image" if role == "base" else "mask"}]
    return item


def _post(body: dict) -> dict:
    request = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(body).encode("utf-8"),
        headers={"x-goog-api-key": api_key(), "Content-Type": "application/json", "Api-Revision": API_REVISION},
        method="POST",
    )
    delay = 5.0
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:2000]
            if error.code in RETRY_STATUS and attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise GeminiError(f"HTTP {error.code}: {detail}") from error
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt < 3:
                time.sleep(delay)
                delay *= 2
                continue
            raise GeminiError(f"request failed: {error}") from error
    raise GeminiError("request failed after retries")


def _outputs(response: dict) -> tuple[list[tuple[bytes, str]], list[str]]:
    images: list[tuple[bytes, str]] = []
    texts: list[str] = []
    for step in response.get("steps", []):
        if step.get("type") != "model_output":
            continue
        for content in step.get("content", []):
            if content.get("type") == "image" and content.get("data"):
                images.append((base64.b64decode(content["data"]), content.get("mime_type", "image/png")))
            elif content.get("type") == "text" and content.get("text"):
                texts.append(content["text"])
    if not images and isinstance(response.get("output_image"), dict) and response["output_image"].get("data"):
        images.append((base64.b64decode(response["output_image"]["data"]), response["output_image"].get("mime_type", "image/png")))
    return images, texts


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-")[:40] or "image"


def generate(
    project: Path,
    prompt: str | None,
    inputs: list[dict] | None = None,
    label: str = "image",
    background: str | None = None,
    aspect_ratio: str | None = None,
    image_size: str | None = None,
    thinking_level: str | None = None,
    task: str | None = None,
) -> dict:
    """Runs one request and saves every returned image.

    inputs: [{"path": ..., "role": "reference" | "base" | "mask"}]; references may also be guide images.
    """
    items: list[dict] = []
    resolved_inputs = []
    for entry in inputs or []:
        path = Path(entry["path"]).expanduser().resolve()
        if not path.is_file():
            raise GeminiError(f"input image not found: {path}")
        role = entry.get("role", "reference")
        items.append(_image_item(path, role))
        resolved_inputs.append({"path": str(path), "role": role, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    if prompt:
        items.append({"type": "text", "text": prompt})
    if not items:
        raise GeminiError("nothing to send: give a prompt and/or input images")

    response_format: dict[str, Any] = {"type": "image", "mime_type": "image/png"}
    if background:
        response_format["background"] = background
    if aspect_ratio and task != "upscale":
        response_format["aspect_ratio"] = aspect_ratio
    if image_size:
        response_format["image_size"] = image_size
    generation_config: dict[str, Any] = {}
    if thinking_level:
        generation_config["thinking_level"] = thinking_level
    if task:
        generation_config["image_config"] = {"task": task}

    body: dict[str, Any] = {"model": MODEL, "input": items, "response_format": response_format}
    if generation_config:
        body["generation_config"] = generation_config

    started = time.time()
    response = _post(body)
    images, texts = _outputs(response)
    if not images:
        raise GeminiError("the model returned no image" + (f": {' '.join(texts)[:500]}" if texts else ""))

    out_dir = project / "art" / "gen"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    saved = []
    for index, (data, mime) in enumerate(images):
        suffix = ".png" if mime == "image/png" else ".jpg"
        path = out_dir / f"{stamp}-{_slug(label)}{'' if len(images) == 1 else f'-{index}'}{suffix}"
        path.write_bytes(data)
        saved.append(path)
    record = {
        "model": MODEL,
        "prompt": prompt,
        "inputs": resolved_inputs,
        "response_format": response_format,
        "generation_config": generation_config,
        "text": texts,
        "outputs": [str(path) for path in saved],
        "seconds": round(time.time() - started, 1),
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    for path in saved:
        path.with_suffix(path.suffix + ".json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record
