"""Moving between pages (static/js/app.js, static/css/motion.css). Reads files only: no database."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_every_script_of_the_shell_is_known_to_the_page_swap():
    """One script missing from SHELL_SCRIPTS and every sidebar click loads the whole page again."""
    shell = (ROOT / "templates/layouts/app_shell.html").read_text(encoding="utf-8")
    app_js = (ROOT / "static/js/app.js").read_text(encoding="utf-8")
    loaded = set(re.findall(r"<script src=\"\{\{ url_for\('static', filename='([^']+)'\)", shell))
    known = set(re.findall(r'"([^"]+)"', re.search(r"var SHELL_SCRIPTS = \[(.*?)\]", app_js, re.S).group(1)))
    assert loaded and loaded == known


def test_the_font_is_served_from_here_at_the_address_that_is_preloaded():
    names = re.findall(r'url\("\.\./(fonts/[^?]+)\?v=1"\)', (ROOT / "static/css/fonts.css").read_text(encoding="utf-8"))
    assert len(names) == 2 and all((ROOT / "static" / name).stat().st_size > 10_000 for name in names)
    for page in ("templates/layouts/app_shell.html", "templates/auth/base.html"):
        text = (ROOT / page).read_text(encoding="utf-8")
        assert f"filename='{names[0]}', v=1" in text and "fonts.googleapis" not in text
