"""What this machine can run: each check says what it is needed for and the command that fixes it."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import core, viewer as viewer_module
from .errors import ForgeError


def is_wsl() -> bool:
    version = Path("/proc/version")
    return version.is_file() and "microsoft" in version.read_text().lower()


def _tool(name: str, *arguments: str) -> str | None:
    """First line a tool prints about its version, or None when it is not installed."""
    path = shutil.which(name)
    if path is None:
        return None
    try:
        result = subprocess.run([path, *arguments], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return ((result.stdout or result.stderr).splitlines() or [""])[0]


async def run() -> dict[str, Any]:
    checks: list[dict] = []

    def add(name: str, ok: bool, needed_for: str, detail: str = "", fix: str | None = None) -> None:
        checks.append({"name": name, "ok": ok, "neededFor": needed_for, **({"detail": detail} if detail else {}), **({"fix": fix} if fix and not ok else {})})

    ffmpeg, windows_uv = await asyncio.gather(
        asyncio.to_thread(_tool, "ffmpeg", "-version"), asyncio.to_thread(_tool, "uv.exe", "--version"))
    try:
        # Downloads or builds what is missing, then proves it by getting a WebGL2 context.
        server = await asyncio.to_thread(viewer_module.start_server)
        try:
            forge = viewer_module.Viewer()
            browser = await forge._launch_browser()
            try:
                page = await browser.new_page()
                await page.goto(server.page_url(headless="1"))
                ready = await page.evaluate("Boolean(window.forge?.ready)")
                renderer = await page.evaluate("(() => { const g = document.createElement('canvas').getContext('webgl2'); const d = g?.getExtension('WEBGL_debug_renderer_info'); return d ? g.getParameter(d.UNMASKED_RENDERER_WEBGL) : '' })()")
                add("renderer", ready, "render, check, perform", renderer, "report this: the viewer page did not start")
            finally:
                await browser.close()
                await forge.close()
        finally:
            server.close()
    except (ForgeError, Exception) as error:  # noqa: BLE001 - a doctor reports, it does not crash
        known = isinstance(error, ForgeError)
        add("renderer", False, "render, check, perform", str(error)[:800], error.fix if known else f"{sys.executable} -m playwright install --with-deps chromium")
    add("ffmpeg", ffmpeg is not None, "perform --video", ffmpeg or "", "install ffmpeg")
    if is_wsl():
        add("uv on Windows", windows_uv is not None, "record (VTube Studio is only reachable from Windows)", windows_uv or "", "in PowerShell: winget install astral-sh.uv")
    ready = core.java_found() and core.installed()
    add("compiler", True, "unpack, edit, pack, diff", "ready" if ready else "downloads itself on first use (13 MB, and 50 MB more without Java 21 or newer)")
    add("image model", bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")), "art generate and art upscale only", "", "set GEMINI_API_KEY, or make images with another tool")
    return {"ok": checks[0]["ok"], "checks": checks}
