"""Validation of files and images a user attaches to a chat message."""
from __future__ import annotations

import base64
import binascii
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Kind = Literal["image", "pdf", "text"]


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(os.getenv(name, default))))
    except (TypeError, ValueError):
        return default


MAX_ATTACHMENTS = _env_int("ATTACHMENT_MAX_COUNT", 4, 1, 10)
MAX_IMAGE_BYTES = _env_int("ATTACHMENT_MAX_IMAGE_BYTES", 5_000_000, 100_000, 20_000_000)
MAX_PDF_BYTES = _env_int("ATTACHMENT_MAX_PDF_BYTES", 10_000_000, 100_000, 20_000_000)
MAX_TEXT_BYTES = _env_int("ATTACHMENT_MAX_TEXT_BYTES", 300_000, 10_000, 5_000_000)
MAX_TOTAL_BYTES = _env_int("ATTACHMENT_MAX_TOTAL_BYTES", 12_000_000, 100_000, 40_000_000)
MAX_TEXT_CHARS = _env_int("ATTACHMENT_MAX_TEXT_CHARS", 100_000, 1_000, 1_000_000)
MAX_NAME_CHARS = 120

# Longest base64 string any single attachment may carry (the biggest allowed kind, plus base64's 4/3 overhead).
MAX_B64_CHARS = (max(MAX_IMAGE_BYTES, MAX_PDF_BYTES, MAX_TEXT_BYTES) * 4) // 3 + 8

IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
PDF_TYPE = "application/pdf"
TEXT_TYPES_EXACT = frozenset({"application/json", "application/xml", "application/x-yaml", "application/yaml"})

# Extensions whose MIME type browsers often report as "" or "application/octet-stream".
_TEXT_EXTENSIONS = frozenset({
    "txt", "md", "markdown", "csv", "tsv", "json", "jsonl", "yaml", "yml", "xml", "html", "css", "js", "ts", "tsx",
    "jsx", "py", "java", "c", "h", "cpp", "go", "rs", "rb", "php", "sh", "sql", "toml", "ini", "log", "cfg", "env",
})

_UNSAFE_NAME_CHARS = re.compile(r"[^\w .()+\-]", re.UNICODE)


class AttachmentError(ValueError):
    """The attachment cannot be accepted. The message is safe to show to the user."""


@dataclass(frozen=True)
class PreparedAttachment:
    """A validated attachment. `data` (base64) is set for images and PDFs; `text` for text files."""

    name: str
    mime_type: str
    kind: Kind
    size: int
    data: str = ""
    text: str = ""
    truncated: bool = False

    def info(self) -> dict[str, object]:
        """What is safe to store and show later: never the content."""
        return {"name": self.name, "mime_type": self.mime_type, "size": self.size}


def safe_name(name: str | None) -> str:
    """A file name that is harmless inside a prompt: no path, no control characters, no markup, bounded length."""
    name = unicodedata.normalize("NFKC", str(name or "")).replace("\\", "/").rsplit("/", 1)[-1]
    name = _UNSAFE_NAME_CHARS.sub("_", name).strip(" .")
    return (name[:MAX_NAME_CHARS] or "file")


def _extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _sniff_image(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _decode(data: str) -> bytes:
    cleaned = re.sub(r"\s+", "", data or "")
    if cleaned.startswith("data:"):
        # Tolerate a data: URI from a browser FileReader, but only the base64 form.
        head, _, cleaned = cleaned.partition(",")
        if ";base64" not in head:
            raise AttachmentError("Attachment data must be base64.")
    if not cleaned:
        raise AttachmentError("The attachment is empty.")
    if len(cleaned) > MAX_B64_CHARS:
        raise AttachmentError("The attachment is too large.")
    try:
        return base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AttachmentError("Attachment data is not valid base64.") from exc


def _is_text_type(mime: str, extension: str) -> bool:
    if mime.startswith("text/") or mime in TEXT_TYPES_EXACT or mime.endswith(("+json", "+xml")):
        return True
    return mime in {"", "application/octet-stream"} and extension in _TEXT_EXTENSIONS


def prepare_attachment(name: str | None, mime_type: str | None, data: str) -> PreparedAttachment:
    """Validate one attachment and return it in the form the agent uses. Raises AttachmentError."""
    clean_name = safe_name(name)
    mime = (mime_type or "").split(";", 1)[0].strip().lower()
    raw = _decode(data)
    if not raw:
        raise AttachmentError("The attachment is empty.")

    if mime in IMAGE_TYPES:
        if len(raw) > MAX_IMAGE_BYTES:
            raise AttachmentError(f"Images may be at most {MAX_IMAGE_BYTES // 1_000_000} MB.")
        real = _sniff_image(raw)
        if real is None or real != mime:
            raise AttachmentError("The file is not really a PNG, JPEG or WebP image.")
        return PreparedAttachment(clean_name, real, "image", len(raw), data=base64.b64encode(raw).decode("ascii"))

    if mime == PDF_TYPE:
        if len(raw) > MAX_PDF_BYTES:
            raise AttachmentError(f"PDFs may be at most {MAX_PDF_BYTES // 1_000_000} MB.")
        if not raw.startswith(b"%PDF-"):
            raise AttachmentError("The file is not really a PDF.")
        return PreparedAttachment(clean_name, PDF_TYPE, "pdf", len(raw), data=base64.b64encode(raw).decode("ascii"))

    if _is_text_type(mime, _extension(clean_name)):
        if len(raw) > MAX_TEXT_BYTES:
            raise AttachmentError(f"Text files may be at most {MAX_TEXT_BYTES // 1000} KB.")
        if b"\x00" in raw:
            raise AttachmentError("The file looks binary, not text.")
        text = raw.decode("utf-8", errors="replace")
        truncated = len(text) > MAX_TEXT_CHARS
        return PreparedAttachment(clean_name, mime or "text/plain", "text", len(raw), text=text[:MAX_TEXT_CHARS], truncated=truncated)

    raise AttachmentError("Unsupported file type. Attach a PNG, JPEG or WebP image, a PDF, or a text file.")


def check_total(items: list[PreparedAttachment]) -> None:
    if len(items) > MAX_ATTACHMENTS:
        raise AttachmentError(f"At most {MAX_ATTACHMENTS} attachments per message.")
    if sum(item.size for item in items) > MAX_TOTAL_BYTES:
        raise AttachmentError(f"Attachments may be at most {MAX_TOTAL_BYTES // 1_000_000} MB in total.")
