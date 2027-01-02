"""Draw phone.html beside this file to the png named on the command line."""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    b = p.chromium.launch()
    page = b.new_page(viewport={"width": 1200, "height": 900})
    page.goto((Path(__file__).parent / "phone.html").resolve().as_uri())
    page.screenshot(path=sys.argv[1], full_page=True)
    b.close()
