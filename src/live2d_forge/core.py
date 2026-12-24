"""Runs forge-core, the Kotlin compiler that reads and writes moc3, cmo3 and PSD. It and, where the machine has none,
a Java runtime are downloaded on first use."""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import cache_dir, repo_root
from .errors import ForgeError

# Written by tools/core.py. Published files are never removed: installed Skills keep asking for theirs.
CORE_SHA256 = "76b231ea7cf0230a844d2f1418d85ba2af77479cff4e03b6ed629638e60a5b42"
CORE_URL = "https://raw.githubusercontent.com/shaokeyibb/live2d-forge/main/forge-core/dist/{name}"
JRE_API = "https://api.adoptium.net/v3/assets/latest/21/hotspot?os={os}&architecture={arch}&image_type=jre"


def _fetch(url: str, sha256: str | None = None) -> bytes:
    print(f"downloading {url}", file=sys.stderr, flush=True)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "live2d-forge"}), timeout=120) as response:
            data = response.read()
    except OSError as error:
        raise ForgeError(f"cannot download {url}: {error}", "download-failed", "check the network connection and run the command again") from None
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise ForgeError(f"{url} does not have the expected checksum", "download-corrupt", "run the command again")
    return data


def _install(data: bytes, folder: Path) -> None:
    """Unpacks an archive so that `folder` either exists complete or not at all."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as work:
        if zipfile.is_zipfile(io.BytesIO(data)):
            zipfile.ZipFile(io.BytesIO(data)).extractall(work)
        else:
            tarfile.open(fileobj=io.BytesIO(data)).extractall(work, filter="data")
        try:
            os.rename(work, folder)
        except OSError:
            if not folder.is_dir():  # otherwise another process was faster
                raise
        else:
            Path(work).mkdir()  # for the context manager to remove


def core_name() -> str:
    return f"forge-core-{CORE_SHA256[:12]}.zip"


def installed() -> bool:
    return bool(os.environ.get("FORGE_CORE")) or (cache_dir() / "forge-core" / CORE_SHA256[:12]).is_dir()


def libraries() -> Path:
    """The folder of forge-core's jars: $FORGE_CORE (a development build), else the published one."""
    if own := os.environ.get("FORGE_CORE"):
        return Path(own)
    folder = cache_dir() / "forge-core" / CORE_SHA256[:12]
    if not folder.is_dir():
        local = repo_root() / "forge-core/dist" / core_name()
        _install(local.read_bytes() if local.is_file() else _fetch(CORE_URL.format(name=core_name()), CORE_SHA256), folder)
    return folder


def _version(java: str) -> int:
    try:
        text = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL).stderr
    except (OSError, subprocess.TimeoutExpired):
        return 0
    found = re.search(r'version "(\d+)', text)
    return int(found[1]) if found else 0


PROGRAM = "java.exe" if os.name == "nt" else "java"


def java_found() -> str | None:
    """A Java 21 or newer: $JAVA_HOME, the PATH, or the one in the cache."""
    home = os.environ.get("JAVA_HOME")
    own = next((str(p) for p in sorted((cache_dir() / "jre-21").rglob(PROGRAM)) if p.parent.name == "bin"), None)
    return next((c for c in (home and str(Path(home) / "bin" / PROGRAM), shutil.which("java"), own) if c and _version(c) >= 21), None)


def java() -> str:
    """Java, downloading Eclipse Temurin into the cache when the machine has none."""
    if found := java_found():
        return found
    system = {"linux": "linux", "darwin": "mac", "win32": "windows"}.get(sys.platform, sys.platform)
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())
    releases = json.loads(_fetch(JRE_API.format(os=system, arch=arch)))
    if not releases:
        raise ForgeError(f"no Java runtime to download for {system} {arch}", "java-missing", "install Java 21 or newer")
    package = releases[0]["binary"]["package"]
    _install(_fetch(package["link"], package["checksum"]), cache_dir() / "jre-21")
    if found := java_found():
        return found
    raise ForgeError("the downloaded Java does not run on this machine", "java-missing", "install Java 21 or newer")


def call(method: str, **params: Any) -> Any:
    """One request to forge-core."""
    request = json.dumps({"id": 1, "method": method, "params": params}) + "\n"
    process = subprocess.run([java(), "-Xmx6g", "-cp", str(libraries() / "*"), "forge.core.MainKt", "serve"], input=request.encode(), capture_output=True)
    for line in process.stdout.decode("utf-8", "replace").splitlines():
        try:
            response = json.loads(line)
        except ValueError:  # a library logging
            continue
        if isinstance(response, dict) and response.get("id") == 1:
            if "error" in response:
                raise ForgeError(str(response["error"]), "core-refused")
            return response["result"]
    raise ForgeError(f"forge-core stopped: {process.stderr.decode('utf-8', 'replace')[-1500:]}", "core-crashed")
