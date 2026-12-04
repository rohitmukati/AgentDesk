"""Guards for the workspace UI that a browser-less test run can still enforce (the security rules of workspace.js)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "app"
JS = (ROOT / "static" / "js" / "workspace.js").read_text(encoding="utf-8")
HTML = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")


def code_only(source: str) -> str:
    """The JavaScript without comments (whole-line and trailing), so rules about code are not tripped by explanations."""
    lines = (line for line in source.splitlines() if not line.strip().startswith("//"))
    return "\n".join(re.sub(r"\s//\s.*$", "", line) for line in lines)


def test_html_preview_is_sandboxed_without_same_origin():
    code = code_only(JS)
    assert 'setAttribute("sandbox", "allow-scripts")' in code
    assert "allow-same-origin" not in code and "allow-top-navigation" not in code and "allow-popups" not in code


def test_untrusted_names_and_contents_are_never_written_as_html():
    inner = re.findall(r"innerHTML\s*=\s*([^;]+);", code_only(JS))
    assert all(value.strip().startswith("'<svg") for value in inner), inner   # only the fixed download icon
    assert "insertAdjacentHTML" not in JS and "document.write" not in JS and "eval(" not in code_only(JS)


def test_page_loads_the_script_and_has_the_elements_it_needs():
    assert "/js/workspace.js" in HTML
    for element_id in ("ws-section", "ws-list", "ws-total", "ws-dialog", "ws-dialog-body", "ws-dialog-tabs", "ws-tab-preview",
                       "ws-tab-code", "ws-dialog-note", "ws-dialog-download", "ws-dialog-delete", "ws-dialog-close", "ws-dialog-title",
                       "ws-dialog-meta"):
        assert f'id="{element_id}"' in HTML, element_id
