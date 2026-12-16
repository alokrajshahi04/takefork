"""Generate only the static share card from the two genuine exported video posters."""

import os
from pathlib import Path

from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parents[1] / "apps/site"


def main():
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE"))
        page = chromium.new_page(viewport={"width": 1200, "height": 630}, offline=True)
        page.goto((SITE / "index.html").as_uri())
        page.add_style_tag(
            content="""
            .stack {width: 1080px}
            .top {height: 80px; border: none}
            .brand {font-size: 29px}
            .top::after {content: 'OPEN SOURCE   /   SCREEN RECORDINGS'; font: 16px var(--mono)}
            nav,.kicker,.lede,.cta,.fine,.titlebar,.transport,.modes,.caption,.section,footer,
            .js .enhanced {display:none !important}
            .hero {display:block; padding: 0 !important; min-height:0}
            h1 {font-size: 76px; margin: 6px 0 40px; letter-spacing:-.07em}
            br {display:none}
            h1 span {margin-left:.21em}
            .player {padding: 12px; border-radius: 16px}
            .screens {gap: 12px}
            figcaption {font-size: 22px; padding: 11px 18px}
        """
        )
        page.evaluate("document.fonts.ready")
        if page.locator("h1").bounding_box()["height"] > 85:
            raise RuntimeError("Check heading and font load before replacing art")
        page.screenshot(path=str(SITE / "assets/social.png"))
        chromium.close()


if __name__ == "__main__":
    main()
