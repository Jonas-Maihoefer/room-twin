"""Optional offline Chromium smoke test. Supply the demo directory."""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from .demo import LONG


def verify(root):
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--disable-gpu"])
        page = browser.new_page(offline=True)
        page.set_default_timeout(30000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on(
            "console",
            lambda msg: errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on(
            "request",
            lambda req: (
                errors.append(req.url) if not req.url.startswith("file:") else None
            ),
        )
        page.goto((root / "report.html").resolve().as_uri())

        def content(key):
            return page.locator("#" + key).inner_text()

        assert "First measured deviation vs B · Refinement" in content("source")
        assert len(page.locator("#rail button").all()) == 8
        assert "Lamp" in content("notice") and "Published GLB" in content("summary")
        for width, height in [(1280, 720), (1440, 900), (1920, 1080)]:
            page.set_viewport_size({"width": width, "height": height})
            assert page.evaluate("document.body.scrollWidth <= innerWidth")
            assert page.evaluate(
                "document.querySelector('#rail').scrollWidth <= document.querySelector('#rail').clientWidth"
            )
            page.screenshot(path=str(root / f"summary-{width}.png"), full_page=True)
        page.locator("#filter").fill("adjustable")
        assert LONG in content("rows")
        page.locator("#rows tr").click()
        assert LONG in content("detail")
        page.locator("#filter").fill("")
        page.locator("#affected").check()
        assert LONG not in content("rows")
        assert "Refinement" in content("rows") and "Materials" in content("rows")
        page.select_option("#sort", "1")
        top = page.locator("#rows tr").first
        assert "Table1" in top.inner_text() and "150.000" in top.inner_text()
        page.click("#direction")
        assert "Chair1" in top.inner_text() and "20.000" in top.inner_text()
        page.locator("#rail button").nth(4).click()
        page.select_option("#base", "p")
        assert "150.000" in content("rows") and "Chair1" not in content("rows")
        page.select_option("#base", "a")
        assert "180.000" in content("rows")
        page.get_by_text("Table1", exact=True).click()
        assert "1.150" in content("detail")
        page.screenshot(path=str(root / "materials.png"), full_page=True)
        page.locator("#rail button").first.click()
        page.select_option("#base", "p")
        assert "unavailable" in content("summary") and not content("rows")
        assert not errors, errors
        print("Offline Chromium", browser.version, "passed")
        browser.close()


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
