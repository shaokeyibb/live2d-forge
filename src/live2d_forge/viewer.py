"""Drives the viewer page (official Cubism SDK for Web) in a headless browser."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import cache_dir, repo_root
from .errors import ForgeError
from .model import resolve_model3
from .webserver import ViewerServer

# Official Live2D download, pinned to the release vendor/CubismWebFramework is checked out at.
CUBISM_SDK_URL = "https://cubism.live2d.com/sdk-web/bin/CubismSdkForWeb-5-r.5.zip"
PAGE_DIR = Path(__file__).resolve().parent / "_viewer"
BROWSER_ARGS = ["--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
MAX_PAGES = 4
_SETUP = threading.Lock()  # one download or build at a time in this process


class ViewerError(ForgeError):
    pass


def core_dir() -> Path:
    return cache_dir() / CUBISM_SDK_URL.rsplit("/", 1)[1].removesuffix(".zip")


def ensure_core() -> Path:
    """Fetches the proprietary Cubism Core from Live2D's own server when it is missing.

    The Core is governed by the Live2D Proprietary Software License; it is never committed or packaged.
    """
    target = core_dir()
    if (target / "live2dcubismcore.min.js").is_file():
        return target
    try:
        # Cloudflare in front of cubism.live2d.com refuses urllib's default User-Agent.
        request = urllib.request.Request(CUBISM_SDK_URL, headers={"User-Agent": "live2d-forge"})
        with urllib.request.urlopen(request, timeout=120) as response:
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
    except OSError as error:
        raise ViewerError(f"cannot download the Cubism SDK for Web: {error}", "core-download-failed",
                          f"download {CUBISM_SDK_URL} and copy its Core/ files into {target}") from error
    partial = target.with_name(f"{target.name}.{os.getpid()}")
    partial.mkdir(parents=True, exist_ok=True)
    for member in archive.namelist():
        parts = member.split("/")
        if len(parts) == 3 and parts[1] == "Core" and parts[2]:
            (partial / parts[2]).write_bytes(archive.read(member))
    try:
        partial.rename(target)
    except OSError:  # another process finished first
        shutil.rmtree(partial)
    if not (target / "live2dcubismcore.min.js").is_file():
        raise ViewerError("the downloaded Cubism SDK has no Core/live2dcubismcore.min.js", "core-download-failed")
    return target


def _stale(sources: Path) -> bool:
    built = PAGE_DIR / "index.html"
    if not built.is_file():
        return True
    files = [*sources.glob("src/*"), sources / "index.html", sources / "vite.config.ts", sources / "package-lock.json"]
    return any(f.is_file() and f.stat().st_mtime > built.stat().st_mtime for f in files)


def ensure_page() -> Path:
    """The built page. Packages ship it; a checkout builds it when its sources are newer."""
    sources = repo_root() / "viewer"
    if not (sources / "package.json").is_file() or not _stale(sources):
        if not (PAGE_DIR / "index.html").is_file():
            raise ViewerError("the viewer page is missing from this installation", "viewer-missing", "reinstall live2d-forge")
        return PAGE_DIR
    if not (repo_root() / "vendor/CubismWebFramework/src").is_dir():
        raise ViewerError("the Cubism Web Framework submodule is not checked out", "submodule-missing", "git submodule update --init vendor/CubismWebFramework")
    npm = shutil.which("npm")
    if npm is None:
        raise ViewerError("building the viewer needs Node.js", "node-missing", "install Node.js 20 or newer")
    # Built aside and swapped in, so processes starting together never see half a page.
    fresh, old = [PAGE_DIR.with_name(f"_viewer.{kind}.{os.getpid()}") for kind in ("new", "old")]
    for command in ([] if (sources / "node_modules/vite").is_dir() else [[npm, "ci", "--silent"]]) + [[npm, "run", "--silent", "build"]]:
        result = subprocess.run(command, cwd=sources, capture_output=True, text=True, stdin=subprocess.DEVNULL, env={**os.environ, "FORGE_VIEWER_OUT": str(fresh)})
        if result.returncode:
            raise ViewerError(f"building the viewer failed:\n{(result.stdout + result.stderr)[-2000:]}", "viewer-build-failed")
    try:
        if PAGE_DIR.exists():
            PAGE_DIR.rename(old)
        fresh.rename(PAGE_DIR)
    except OSError:  # another process swapped its build in first
        pass
    for leftover in (fresh, old):
        shutil.rmtree(leftover, ignore_errors=True)
    return PAGE_DIR


def start_server(port: int = 0) -> ViewerServer:
    with _SETUP:
        return ViewerServer(ensure_page(), ensure_core(), port)


class Viewer:
    def __init__(self) -> None:
        self._server: ViewerServer | None = None
        self._playwright = None
        self._browser = None
        self._pages: dict[str, tuple[Any, float]] = {}
        self._lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()

    async def __aenter__(self) -> "Viewer":
        return self

    async def __aexit__(self, *_error) -> None:
        await self.close()

    async def _launch_browser(self):
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        try:
            return await self._playwright.chromium.launch(headless=True, args=BROWSER_ARGS)
        except Exception as error:  # noqa: BLE001 - the only recovery is installing the browser
            if "Executable doesn't exist" not in str(error):
                raise ViewerError(f"cannot start Chromium: {str(error)[-1500:]}", "browser-failed", "forge doctor") from error
            print("downloading Chromium (first use)…", file=sys.stderr)
            await asyncio.to_thread(subprocess.run, [sys.executable, "-m", "playwright", "install", "chromium"], check=True, stdout=sys.stderr)
            return await self._playwright.chromium.launch(headless=True, args=BROWSER_ARGS)

    async def open_page(self, model: str | Path):
        """A new page (its own WebGL context and physics state) with the model loaded. The caller closes it."""
        model3 = resolve_model3(model)
        async with self._start_lock:
            if self._server is None:
                self._server = await asyncio.to_thread(start_server)
            if self._browser is None:
                self._browser = await self._launch_browser()
        page = await self._browser.new_page(viewport={"width": 1100, "height": 1100})
        broken: list[str] = []
        page.on("pageerror", lambda error: broken.append(str(error)))
        try:
            await page.goto(self._server.page_url(headless="1"))  # returns once the page's module has run
            if not await page.evaluate("Boolean(window.forge?.ready)"):
                raise ViewerError(f"the viewer page did not start: {'; '.join(broken) or 'no error reported'}", "viewer-failed", "forge doctor")
            await self.call(page, "load", str(model3))
        except BaseException:
            await page.close()
            raise
        return page

    async def call(self, page, function: str, *arguments: Any) -> Any:
        """Calls window.forge[function] and turns a page error into a ForgeError."""
        from playwright.async_api import Error

        try:
            return await page.evaluate("([name, args]) => window.forge[name](...args)", [function, list(arguments)])
        except Error as error:
            message = str(error).split("\n")[0].removeprefix("Page.evaluate: ").removeprefix("Error: ")
            code = "unknown-parameter" if message.startswith("unknown parameters") else "runtime-error"
            raise ViewerError(message, code, "forge inspect MODEL lists the parameters" if code == "unknown-parameter" else None) from None

    async def _ensure_model(self, model: str):
        """One page per model, reused until the model changes on disk."""
        model3 = resolve_model3(model)
        stamp = max([model3.stat().st_mtime] + [moc.stat().st_mtime for moc in model3.parent.glob("*.moc3")])
        key = str(model3)
        entry = self._pages.pop(key, None)
        if entry is not None and (entry[1] != stamp or entry[0].is_closed()):
            if not entry[0].is_closed():
                await entry[0].close()
            entry = None
        if entry is None:
            entry = (await self.open_page(model3), stamp)
        self._pages[key] = entry
        while len(self._pages) > MAX_PAGES:
            await self._pages.pop(next(iter(self._pages)))[0].close()
        return entry[0]

    async def on_model(self, model: str, function: str, *arguments: Any) -> Any:
        """Calls a page function on the model's shared page, one call at a time."""
        async with self._lock:
            return await self.call(await self._ensure_model(model), function, *arguments)

    async def info(self, model: str) -> dict[str, Any]:
        return await self.on_model(model, "info")

    async def render(self, model: str, **options: Any) -> bytes:
        data_url = await self.on_model(model, "render", options)
        return base64.b64decode(data_url.split(",", 1)[1])

    async def drawables(self, model: str, parameters: dict | None = None, simulate: float = 0, include_vertices: bool = False) -> list[dict]:
        return await self.on_model(model, "drawablesAt", parameters or {}, simulate, include_vertices)

    async def close(self) -> None:
        self._pages.clear()
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
        if self._server is not None:
            await asyncio.to_thread(self._server.close)
            self._server = None
