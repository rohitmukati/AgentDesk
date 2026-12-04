"""The attach button must stay wired to the same limits the server enforces, and must never write file names as HTML."""
import re
from pathlib import Path

import app.core.attachments as server

ROOT = Path(__file__).resolve().parent.parent / "app"
JS = (ROOT / "static" / "js" / "attachments.js").read_text(encoding="utf-8")
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
APP_JS = (ROOT / "static" / "js" / "app.js").read_text(encoding="utf-8")


def number(name: str) -> int:
    return int(re.search(rf"{name}\s*[:=]\s*([\d_]+)", JS).group(1).replace("_", ""))


def test_client_limits_equal_the_server_defaults():
    assert number("MAX_COUNT") == server.MAX_ATTACHMENTS
    assert number("image") == server.MAX_IMAGE_BYTES and number("pdf") == server.MAX_PDF_BYTES and number("text") == server.MAX_TEXT_BYTES
    assert number("MAX_TOTAL") == server.MAX_TOTAL_BYTES


def test_client_accepts_the_same_text_extensions_as_the_server():
    listed = set(re.search(r"TEXT_EXT = new Set\(\[(.*?)\]\)", JS, re.S).group(1).replace('"', "").replace("\n", "").replace(" ", "").split(","))
    assert listed == set(server._TEXT_EXTENSIONS)


def test_file_names_are_never_written_as_html():
    code = "\n".join(re.sub(r"\s//\s.*$", "", line) for line in JS.splitlines() if not line.strip().startswith("//"))
    assert "innerHTML" not in code and "insertAdjacentHTML" not in code and "eval(" not in code


def test_page_has_the_elements_and_the_send_flow_uses_them():
    assert "/js/attachments.js" in HTML
    for element_id in ("attach-input", "attach-button", "attachment-chips"):
        assert f'id="{element_id}"' in HTML
    assert "body.attachments = outgoingAttachments" in APP_JS and "AttachmentsUI?.clear()" in APP_JS
