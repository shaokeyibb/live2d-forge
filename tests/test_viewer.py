"""The page server gives files only to its own page, and nothing outlives the process that started it."""

import asyncio
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from live2d_forge.webserver import ViewerServer


def status(url: str) -> int:
    try:
        return urllib.request.urlopen(url, timeout=5).status
    except urllib.error.HTTPError as error:
        return error.code


def test_files_need_the_token(tmp_path):
    page, core, secret = tmp_path / "page", tmp_path / "core", tmp_path / "secret file.txt"
    page.mkdir(), core.mkdir(), secret.write_text("x"), (page / "index.html").write_text("page")
    server = ViewerServer(page, core)
    try:
        path = str(secret).replace("\\", "/").replace(" ", "%20").lstrip("/")
        assert status(f"{server.url}/fs/{server.token}/{path}") == 200
        assert status(f"{server.url}/fs/guess/{path}") == status(f"{server.url}/fs/{path}") == 404
        model = tmp_path / "m.model3.json"
        model.write_text("{}")
        listing = str(model).replace("\\", "/").lstrip("/")
        assert (status(f"{server.url}/files/{server.token}/{listing}"), status(f"{server.url}/files/guess/{listing}")) == (200, 404)
        assert status(f"{server.url}/%2e%2e/secret%20file.txt") == status(f"{server.url}/Core/../../secret%20file.txt") == 404
        assert status(server.page_url()) == 200
    finally:
        server.close()


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="reads /proc")
@pytest.mark.parametrize("ending", ["close", "exit", "killed"])
def test_no_browser_is_left_behind(samples, ending):
    code = f"""
import asyncio, os, time
from live2d_forge.viewer import Viewer
async def main():
    viewer = Viewer()
    await viewer.info({str(samples / "Mark")!r})
    print("up", flush=True)
    if {ending!r} == "close": await viewer.close()
    if {ending!r} != "exit": time.sleep(60)
asyncio.run(main())"""
    mark = f"forge-test-{os.getpid()}-{ending}"

    def alive() -> list[str]:
        found = []
        for process in Path("/proc").glob("[0-9]*"):
            try:
                if mark.encode() in (process / "environ").read_bytes() and b"live2d_forge" not in (process / "cmdline").read_bytes():
                    found.append((process / "cmdline").read_text().split("\0")[0])
            except OSError:
                pass
        return found

    owner = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env={**os.environ, "FORGE_TEST": mark})
    try:
        assert owner.stdout.readline() == "up\n"
        if ending == "killed":
            assert alive()
            owner.kill()
        deadline = time.time() + 15
        while alive() and time.time() < deadline:
            time.sleep(0.2)
        assert not alive()
    finally:
        owner.kill()
