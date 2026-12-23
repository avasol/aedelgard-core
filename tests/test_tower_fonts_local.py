"""Tower's typefaces are served from this machine. chat.html once linked
fonts.googleapis.com, which the Tower's own CSP blocks, so every page showed
fallback fonts; a page must never reach an outside font host again."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "tower" / "templates"
STATIC = ROOT / "tower" / "static"


def test_no_template_loads_fonts_from_another_server():
    for page in TEMPLATES.glob("*.html"):
        src = page.read_text(encoding="utf-8")
        assert "fonts.googleapis.com" not in src and "fonts.gstatic.com" not in src, page.name


def test_every_page_naming_the_typefaces_links_the_local_faces():
    for page in TEMPLATES.glob("*.html"):
        src = page.read_text(encoding="utf-8")
        if "Schibsted Grotesk" in src or "JetBrains Mono" in src or "/static/aedelgard-uniform.css" in src:
            assert '<link rel="stylesheet" href="/static/fonts.css">' in src, page.name


def test_every_face_points_at_a_shipped_file():
    css = (STATIC / "fonts.css").read_text(encoding="utf-8")
    urls = re.findall(r"url\((/static/fonts/[^)]+)\)", css)
    assert len(urls) == 5
    for u in urls:
        assert (STATIC / u[len("/static/"):]).is_file(), u
