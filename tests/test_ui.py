"""The live page a person opens with `forge view`, driven as they would."""

import asyncio
import json
import shutil

from live2d_forge.model import resolve_model3
from live2d_forge.viewer import Viewer, start_server


def test_live_page(samples, tmp_path):
    model = shutil.copytree(samples / "Hiyori", tmp_path / "Hiyori")
    # In the folder but not in the manifest, as VTube Studio models have them.
    (model / "smirk.exp3.json").write_text(json.dumps({"FadeInTime": 0.1, "FadeOutTime": 0.1, "Parameters": [{"Id": "ParamMouthForm", "Value": -1, "Blend": "Overwrite"}]}))

    async def run():
        server, viewer = start_server(), Viewer()
        browser = await viewer._launch_browser()
        try:
            page = await browser.new_page(viewport={"width": 900, "height": 700}, locale="en-US")
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.goto(server.page_url(model=str(resolve_model3(model))))
            await page.wait_for_selector(".param")
            button = lambda name: page.get_by_role("button", name=name, exact=True)
            until = lambda parameter, test: page.wait_for_function(f"(() => {{ const v = forge.parameters().find((p) => p.id === '{parameter}').value; return {test}; }})()", timeout=15000)

            for name in ("Idle motion", "Breath", "Follow pointer"):
                await page.get_by_role("checkbox", name=name, exact=True).uncheck()
            await until("ParamAngleX", "Math.abs(v) < 0.5")  # eases back when nothing drives it

            await button("smirk").click()
            await until("ParamMouthForm", "v < -0.99")
            await button("Clear all").click()
            await until("ParamMouthForm", "v > -0.01")

            slider = page.locator(".param input").first
            await slider.evaluate("(e) => { e.value = e.max; e.dispatchEvent(new Event('input')); }")
            await until("ParamAngleX", "v === 30")
            await button("Hiyori_m05").click()
            await page.wait_for_function("document.querySelector('button[aria-pressed=true]') && [...document.querySelectorAll('button')].find((b) => b.textContent === 'Hiyori_m05').ariaPressed === 'true'")
            await until("ParamAngleX", "v === 30")  # the motion plays, the held parameter stays
            await button("Stop").click()
            await button("Release all").click()
            await until("ParamAngleX", "Math.abs(v) < 0.5")

            await page.get_by_role("searchbox").fill("mouth")
            visible = await page.locator(".param:visible .title").all_text_contents()
            assert visible and all("mouth" in text.lower() for text in visible)
            await button("Green").click()
            assert await page.evaluate("getComputedStyle(stage).backgroundColor") == "rgb(0, 177, 64)"
            assert not errors and not await page.locator(".error").text_content()
        finally:
            await browser.close()
            await viewer.close()
            server.close()

    asyncio.run(run())


def test_a_model_that_cannot_load_says_so(tmp_path):
    async def run():
        server, viewer = start_server(), Viewer()
        browser = await viewer._launch_browser()
        try:
            page = await browser.new_page()
            await page.goto(server.page_url(model=str(tmp_path / "gone.model3.json")))
            await page.wait_for_function("document.querySelector('.error')?.textContent.includes('404')")
        finally:
            await browser.close()
            await viewer.close()
            server.close()

    asyncio.run(run())


def test_unlisted_expressions_work_by_name(samples, tmp_path, forge):
    model = shutil.copytree(samples / "Mark", tmp_path / "Mark")
    (model / "wide.exp3.json").write_text(json.dumps({"Parameters": [{"Id": "ParamMouthOpenY", "Value": 1}]}))
    assert forge("inspect", model)[1]["unlisted"]["expressions"] == ["wide"]
    assert forge("render", model, "-o", tmp_path / "x.png", "--expression", "wide", "--size", 64)[0] == 0
