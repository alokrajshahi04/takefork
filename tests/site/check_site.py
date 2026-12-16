"""Run the public landing proof end-to-end against the unmodified static build.

Developer smoke test, not part of offline unit tests. See apps/site/README.md.
"""

import argparse
import functools
import gzip
import hashlib
import json
import os
import re
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "apps/site"
ASSETS = SITE / "assets"
REPO = "https://github.com/alokrajshahi04/takefork"
CSP = (SITE / "_headers").read_text().split("Content-Security-Policy: ")[1].splitlines()[0]


class Static(SimpleHTTPRequestHandler):
    """Deliberately no byte ranges. Apply the production content policy."""

    def end_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, *_args):
        pass


def check_assets():
    source = ROOT / "examples/sample/source.mp4"
    labels = json.loads((ROOT / "examples/sample/manifest.json").read_text())
    manifest = json.loads((ASSETS / "manifest.json").read_text())
    for key in ("source_sha256", "attempts", "pair", "duration_ms", "origin"):
        assert labels[key] == manifest[key], key
    assert labels["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert labels["origin"] == "sample_hand_labeled"
    assert manifest["edit_count"] == 0
    assert [a["anchor_ms"] for a in labels["attempts"]] == [8000, 26000]
    assert [a["outcome_ms"] for a in labels["attempts"]] == [10000, 28000]
    assert [o["range_ms"] for o in manifest["outputs"]] == [[18000, 32000], [3000, 13000]]
    videos = [(source, 36)]
    for item in manifest["outputs"]:
        clip = ASSETS / item["file"]
        assert hashlib.sha256(clip.read_bytes()).hexdigest() == item["sha256"]
        videos.append((clip, item["duration_ms"] / 1000))
    for path, duration in videos:
        streams = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]
            )
        )["streams"]
        assert len(streams) == 1 and streams[0]["codec_name"] == "h264"
        assert abs(float(streams[0]["duration"]) - duration) < 0.05
    report = (ASSETS / "report.md").read_text()
    assert "Cause unknown" in report
    assert all((ASSETS / link).is_file() for link in re.findall(r"\]\(([^)]+)\)", report))
    with Image.open(ASSETS / "social.png") as card:
        assert card.size == (1200, 630)
    script = len(gzip.compress((SITE / "site.js").read_bytes()))
    assert script < 150 * 1024
    return {"gzip_js_bytes": script}


def links(page):
    assert page.locator('link[rel="canonical"]').count() == 1
    assert page.locator('link[rel="canonical"]').get_attribute("href") == REPO
    assert page.locator('meta[property="og:image:alt"]').get_attribute("content")
    assert (
        page.locator('meta[property="og:image"]')
        .get_attribute("content")
        .endswith("apps/site/assets/social.png")
    )
    assert page.locator("input[type=file], input[type=password], form").count() == 0
    for href in page.locator("a").evaluate_all("(els) => els.map(e => e.getAttribute('href'))"):
        if href.startswith("#"):
            assert page.locator(href).count() == 1, href
        elif "://" not in href:
            assert (SITE / href).is_file(), href
        elif href.startswith(REPO):
            if "/blob/main/" in href or "/tree/main/" in href:
                assert (ROOT / href.split("/main/")[1]).exists(), href
            elif "/issues/new?" in href:
                assert (ROOT / ".github/ISSUE_TEMPLATE" / href.split("template=")[1]).is_file()
            else:
                assert href == REPO
        else:
            assert href in (
                "https://ai.google.dev/gemini-api/terms",
                "https://ai.google.dev/gemini-api/docs/pricing",
            )


def visible(page, width, height):
    assert page.evaluate("document.documentElement.scrollWidth") == width
    lines = page.locator("h1").evaluate(
        "el => el.offsetHeight / parseFloat(getComputedStyle(el).lineHeight)"
    )
    assert 1.9 <= lines <= 2.1, (width, lines)
    for name in ("#a", "#b"):
        frame = page.locator(name).bounding_box()
        assert frame["y"] + frame["height"] <= height, (width, frame)
        assert frame["x"] >= 0 and frame["x"] + frame["width"] <= width
        assert page.locator(name).get_attribute("poster")
    assert page.locator("#clock-a").inner_text() == "00:10"
    assert page.locator("#clock-b").inner_text() == "00:28"


def compare(page):
    page.evaluate("""() => {
        const [a,b] = document.querySelectorAll('video');
        window.measurements = {first:null, worst:0, count:0};
        const m = window.measurements;
        const sample = () => {
            if (!a.paused && !b.paused && !a.seeking && !b.seeking) {
                if (!m.first) m.first=[a.currentTime,b.currentTime];
                m.worst=Math.max(m.worst, Math.abs((a.currentTime-5)-(b.currentTime-8))*1000);
                m.count++;
            }
            if (document.querySelector('#compare span').textContent!=='Replay both')
                requestAnimationFrame(sample);
        };
        requestAnimationFrame(sample);
    }""")
    for _ in range(10):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.id") == "compare":
            break
    assert page.evaluate("document.activeElement.id") == "compare"
    page.keyboard.press("Enter")
    page.wait_for_function(
        """() => document.querySelector('#compare span').textContent === 'Replay both'
        && document.querySelector('#status').textContent.includes('on the list')
        && [...document.querySelectorAll('video')].every(v => v.paused && !v.seeking)""",
        timeout=12000,
    )
    assert page.evaluate("document.activeElement.id") == "compare"
    assert page.locator("#offset").inner_text() == "+2.0s"
    times = page.locator("video").evaluate_all("els => els.map(v=>v.currentTime)")
    assert all(abs(t - x) < 0.01 for t, x in zip(times, (7, 10))), times
    m = page.evaluate("window.measurements")
    assert m["count"] > 10 and m["worst"] < 100, m
    assert all(x - 0.1 <= t <= x + 0.3 for t, x in zip(m["first"], (4, 7))), m
    return m


def controls(page):
    page.locator("#inspect").click()
    assert page.locator("#frames").is_visible()
    assert page.locator("#frames canvas").count() == 2
    page.keyboard.press("Escape")
    assert not page.locator("#frames").is_visible()
    page.locator("#slider").focus()
    page.keyboard.press("Home")
    assert page.locator("#clock-a").inner_text() == "00:03"
    assert page.locator("#clock-b").inner_text() == "00:21"
    page.keyboard.press("ArrowRight")
    assert page.locator("#slider").input_value() == "-4.95"
    page.locator("#compare").click()
    page.wait_for_selector("#play[aria-label=Pause]")
    page.locator("#play").click()
    page.wait_for_selector("#play[aria-label=Play]")
    page.locator("[data-mode=demo]").click()
    page.wait_for_selector("#play[aria-label=Pause]")
    assert page.locator("#restore").is_visible() and not page.locator("#a").is_visible()
    assert page.locator("#b").evaluate("v => v.duration") == 14
    assert page.locator(".strip").get_attribute("data-mode") == "demo"
    page.locator("#restore").click()
    page.wait_for_selector("#play[aria-label=Pause]")
    assert page.locator("#a").is_visible() and page.locator("#b").is_visible()
    page.locator("[data-watch=bug]").click()
    page.wait_for_selector("#play[aria-label=Pause]")
    assert page.locator("#read").is_visible() and not page.locator("#b").is_visible()
    assert page.locator("#a").evaluate("v => v.duration") == 10
    assert page.locator(".strip").get_attribute("data-mode") == "bug"
    page.locator("#read").click()
    assert page.locator("#report[open]").count() == 1
    page.locator("#show-error").click()
    assert page.locator("#clock-a").inner_text() == "00:10"
    assert page.locator("#clock-b").inner_text() == "00:28"
    page.locator("[data-install=win]").click()
    assert (
        page.locator("#windows-code").is_visible() and not page.locator("#linux-code").is_visible()
    )
    for name in ("cmd", "windows-code", "linux-code"):
        if name == "linux-code":
            page.locator("[data-install=unix]").click()
        page.locator("[data-copy=" + name + "]").click()
        expected = page.locator("#" + name).text_content()
        assert page.evaluate("navigator.clipboard.readText()") == expected
    for item in page.locator("a[download]").all():
        with page.expect_download() as download:
            item.click()
        assert (
            download.value.path().read_bytes() == (SITE / item.get_attribute("href")).read_bytes()
        )


def run(browser, origin, screenshots):
    errors, requests = [], []

    def view(width, height, scripts=True):
        page = browser.new_page(
            viewport={"width": width, "height": height},
            java_script_enabled=scripts,
            reduced_motion="reduce",
            permissions=["clipboard-read", "clipboard-write"],
        )
        page.set_default_timeout(6000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda req: requests.append((req.url, req.method)))
        page.on(
            "response",
            lambda r: errors.append(str(r.status) + " " + r.url) if r.status >= 400 else None,
        )
        return page

    metrics = {}
    for width, height in [(360, 800), (390, 844), (768, 1024), (1280, 800), (1440, 900)]:
        page = view(width, height)
        start = len(requests)
        page.goto(origin)
        page.evaluate("document.fonts.ready")
        assert all(".mp4" not in url for url, _ in requests[start:])
        visible(page, width, height)
        if screenshots:
            page.screenshot(path=screenshots / f"landing-{width}.png")
        if width in (390, 1280):
            links(page)
            metrics[str(width)] = compare(page)
            controls(page)
        page.close()
    page = view(390, 844, False)
    page.goto(origin)
    assert not page.locator("#compare").is_visible()
    assert page.locator("noscript").is_visible()
    assert page.locator("a[download]").count() == 4
    visible(page, 390, 844)
    page.close()
    page = view(390, 844)
    page.route("**/*.mp4", lambda route: route.abort())
    page.goto(origin)
    page.locator("#compare").click()
    page.wait_for_selector("#read")
    assert page.locator("#read").inner_text() == "Read transcript"
    assert not page.locator("video[src]").count()
    page.locator("#read").click()
    assert page.locator("#report[open]").count() == 1
    page.close()
    page = view(390, 844)
    session = page.context.new_cdp_session(page)
    session.send("Network.enable")
    session.send(
        "Network.emulateNetworkConditions",
        {
            "offline": False,
            "latency": 100,
            "downloadThroughput": 200_000,
            "uploadThroughput": 100_000,
        },
    )
    page.add_init_script("""
        window.testCLS = 0;
        new PerformanceObserver(list => list.getEntries().forEach(entry=>{
          if(!entry.hadRecentInput) window.testCLS += entry.value;
        })).observe({type: 'layout-shift', buffered:true});
    """)
    page.goto(origin)
    metrics["cold"] = page.evaluate("""async () => {
      const images = [...document.querySelectorAll('video')].map(v => {
        const i=new Image(); i.src=v.poster; return i.decode();
      });
      await Promise.all(images);
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      const entries = [...performance.getEntriesByType('navigation'), ...performance.getEntriesByType('resource')];
      return {
        load_and_poster_decode_ms:Math.round(performance.now()),
        transfer_bytes:entries.reduce((sum,r)=>sum + r.transferSize,0),
        cls:window.testCLS,
      };
    }""")
    assert 0 < metrics["cold"]["transfer_bytes"] < 500 * 1024
    assert metrics["cold"]["cls"] <= 0.1, metrics["cold"]
    visible(page, 390, 844)
    page.locator("#compare").click()
    page.wait_for_selector("#play[aria-label=Pause]", timeout=12000)
    page.close()
    foreign = [
        (u, m)
        for u, m in requests
        if m != "GET" or urlparse(u).netloc not in ("", urlparse(origin).netloc)
    ]
    assert not foreign and not errors, (foreign, errors)
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(exist_ok=True, parents=True)
    result = check_assets()
    handler = functools.partial(Static, directory=str(SITE))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, sync_playwright() as pw:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE"))
        result["browser"] = browser.version
        try:
            result.update(run(browser, f"http://127.0.0.1:{server.server_port}/", args.screenshots))
        finally:
            browser.close()
            server.shutdown()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
