"""Fetch one public web page and turn it into plain text (no JavaScript is run)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app.services import connector_guard, safe_http

MAX_REDIRECTS = 3
MAX_PAGE_BYTES = 1_500_000
MAX_TEXT_CHARS = 200_000
MIN_USEFUL_CHARS = 200          # less text than this on an HTML page usually means a JavaScript-only page
USER_AGENT = "Mozilla/5.0 (compatible; research-agent/1.0; +reads one public page for a user)"
_TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain", "text/markdown", "text/csv", "application/json", "application/xml", "text/xml")


class WebReadError(RuntimeError):
    """The page could not be read. The message is safe to give to the model."""


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    text: str
    truncated: bool
    js_only: bool


_SKIP = {"script", "style", "noscript", "svg", "template", "head", "nav", "footer", "aside", "form", "iframe", "canvas", "button", "select"}
_BLOCK = {"p", "div", "section", "article", "main", "br", "ul", "ol", "table", "blockquote", "pre", "figure", "figcaption", "dl", "dt", "dd", "header", "hr"}
_HEADINGS = {"h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### ", "h5": "##### ", "h6": "###### "}


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.description = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            d = {k.lower(): (v or "") for k, v in attrs}
            if d.get("name", "").lower() in {"description", "og:description"} or d.get("property", "").lower() == "og:description":
                self.description = self.description or d.get("content", "").strip()
        if tag in _SKIP:
            if tag not in {"br"}:
                self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _HEADINGS:
            self.parts.append("\n\n" + _HEADINGS[tag])
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "tr":
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in _SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in _HEADINGS or tag in {"p", "div", "section", "article", "ul", "ol", "table", "blockquote", "pre"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """(title, readable text). Never raises on broken HTML."""
    parser = _Extractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - html.parser can raise on very broken input; keep what we have
        pass
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v\xa0]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    title = re.sub(r"\s+", " ", parser.title).strip()
    if len(text) < MIN_USEFUL_CHARS and parser.description:
        text = (text + "\n\n" + parser.description).strip()
    return title, text


def _decode(response: httpx.Response) -> str:
    try:
        return response.content.decode("utf-8")
    except UnicodeDecodeError:
        return response.text   # honours the charset in the Content-Type header, replaces bad bytes


def fetch_page(url: str, *, transport: httpx.BaseTransport | None = None,
               resolver: Callable[[str, int], list[str]] | None = None, timeout: float = 20.0) -> Page:
    """Download `url` and return its text. Raises WebReadError (safe message) for anything that goes wrong."""
    current = str(url or "").strip()
    if not current:
        raise WebReadError("No URL was given.")
    if current.lower().startswith("http://"):
        current = "https://" + current[7:]          # plain http is refused by the guard; almost every site serves https
    elif "://" not in current:
        current = "https://" + current
    kwargs: dict[str, Any] = {"transport": transport, "resolver": resolver, "timeout": timeout, "max_bytes": MAX_PAGE_BYTES, "allow_private": False,
                              "headers": {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
                                          "Accept-Language": "en,hi;q=0.8"}}
    response = None
    for _ in range(MAX_REDIRECTS + 1):
        try:
            response = safe_http.request("GET", current, **kwargs)
        except connector_guard.UnsafeUrl as exc:
            raise WebReadError(f"This address is not allowed: {exc}") from exc
        except safe_http.SafeHttpError as exc:
            raise WebReadError(str(exc)) from exc
        if response.status_code in {301, 302, 303, 307, 308} and response.headers.get("location"):
            target = urljoin(current, response.headers["location"])
            if urlsplit(target).scheme == "http":
                target = "https://" + target[7:]
            current = target
            continue
        break
    else:
        raise WebReadError("The page redirects too many times.")
    assert response is not None
    if response.status_code in {401, 403}:
        raise WebReadError(f"The site refused access (HTTP {response.status_code}); it may need a login or block automated readers. Try another source.")
    if response.status_code == 404:
        raise WebReadError("The page was not found (HTTP 404). Check the URL or search again.")
    if response.status_code >= 400:
        raise WebReadError(f"The site returned an error (HTTP {response.status_code}).")
    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind and kind not in _TEXT_TYPES:
        raise WebReadError(f"This is not a text page (content type {kind}); web_read only reads HTML and plain text.")
    body = _decode(response)
    if kind in {"", "text/html", "application/xhtml+xml"} or body.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        title, text = html_to_text(body)
        js_only = len(text) < MIN_USEFUL_CHARS
    else:
        title, text, js_only = "", body.strip(), False
    if not text:
        raise WebReadError("The page has no readable text. It probably needs JavaScript, which web_read does not run. Try another source.")
    truncated = len(text) > MAX_TEXT_CHARS
    return Page(current, title[:200], text[:MAX_TEXT_CHARS], truncated, js_only)
