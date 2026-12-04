import json
import re
from typing import Any
from urllib.parse import urlsplit

EVIDENCE_CONTENT_CHARS = 4500
MAX_SOURCES_PER_DOMAIN = 2

SOURCE_TIER_LABELS = {
    1: "primary: government, academic, standards, or official institutional research",
    2: "authoritative: established research, industry analysis, news, or reference publisher",
    3: "general: independent, vendor, or unverified publisher",
    4: "weak: social media, forum, or self-published community content",
}

SOURCE_TIER_NAMES = {
    1: "Primary / official",
    2: "Authoritative research",
    3: "General / unverified",
    4: "Community / social",
}

SOURCE_QUALITY_SCORES = {1: 95, 2: 80, 3: 55, 4: 20}

_PRIMARY_SUFFIXES = (
    ".gov", ".gov.in", ".gov.uk", ".gov.au", ".edu", ".edu.in", ".mil",
    ".ac.uk", ".ac.in", ".int", ".europa.eu",
)
_PRIMARY_DOMAINS = {
    "arxiv.org", "openai.com", "anthropic.com", "deepmind.google", "ai.google.dev", "research.google",
    "learn.microsoft.com", "docs.aws.amazon.com", "cloud.google.com", "developers.google.com",
    "nature.com", "science.org", "acm.org", "dl.acm.org", "ieee.org", "ncbi.nlm.nih.gov",
    "pubmed.ncbi.nlm.nih.gov", "who.int", "w3.org", "ietf.org", "rfc-editor.org", "python.org",
    "langchain.com", "langchain-ai.github.io", "docs.tavily.com", "huggingface.co", "nist.gov",
    "iso.org", "oecd.org", "worldbank.org", "imf.org", "sec.gov", "semanticscholar.org",
    # Official international institutions and Indian public-data publishers.
    "weforum.org", "un.org", "unicef.org", "unesco.org", "ilo.org", "fao.org", "unep.org",
    "rbi.org.in", "niti.gov.in", "pib.gov.in", "mospi.gov.in", "data.gov.in", "censusindia.gov.in",
    # First-party / standards-body sites that do not use a conventional government suffix.
    "europa.eu", "modelcontextprotocol.io", "httpwg.org", "blog.google", "io.google",
    "fastapi.tiangolo.com", "palletsprojects.com", "postgresql.org", "mysql.com", "mozilla.org",
}
_REPUTABLE_DOMAINS = {
    "wikipedia.org", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com", "ft.com",
    "bloomberg.com", "wsj.com", "economist.com", "theguardian.com", "washingtonpost.com",
    "wired.com", "arstechnica.com", "techcrunch.com", "theverge.com", "technologyreview.com",
    "ibm.com", "microsoft.com", "aws.amazon.com", "github.com", "stackoverflow.com", "hbr.org",
    "mckinsey.com", "gartner.com", "statista.com", "thehindu.com", "indiatimes.com",
    "livemint.com", "economictimes.indiatimes.com", "deloitte.com", "bcg.com", "bain.com",
    "pwc.com", "ey.com", "accenture.com",
}
_WEAK_DOMAINS = {
    "youtube.com", "youtu.be", "reddit.com", "quora.com", "medium.com", "substack.com", "dev.to",
    "hashnode.com", "note.com", "x.com", "twitter.com", "facebook.com", "linkedin.com",
    "tiktok.com", "instagram.com", "pinterest.com", "scribd.com", "slideshare.net", "slideshare.com",
    "blogspot.com", "wordpress.com", "tumblr.com", "telegram.org", "t.me", "discord.com",
    "ghost.io", "wixsite.com", "weebly.com", "beehiiv.com",
}


def _hostname(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _domain_matches(host: str, domains) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def classify_source(url: str) -> tuple[int, str]:
    """Rank a publisher domain from 1 (strongest) to 4 (weakest)."""
    host = _hostname(url)
    if not host:
        return 3, SOURCE_TIER_LABELS[3]
    # Social/community platforms must stay weak even when a post happens to contain a link or title
    # that looks authoritative. Their content is user-generated and should not outrank publishers.
    if _domain_matches(host, _WEAK_DOMAINS):
        return 4, SOURCE_TIER_LABELS[4]
    if (
        host.endswith(_PRIMARY_SUFFIXES)
        or _domain_matches(host, _PRIMARY_DOMAINS)
        or host.startswith(("docs.", "developer.", "developers.", "learn.", "research."))
    ):
        return 1, SOURCE_TIER_LABELS[1]
    if _domain_matches(host, _REPUTABLE_DOMAINS):
        return 2, SOURCE_TIER_LABELS[2]
    # A docs/research path on an otherwise unknown host is a useful signal, but not enough by
    # itself to label that publisher primary or official.
    path = (urlsplit(url).path or "").lower()
    if path.startswith(("/docs", "/documentation", "/engineering/", "/research/")):
        return 2, SOURCE_TIER_LABELS[2]
    return 3, SOURCE_TIER_LABELS[3]


def source_quality(url: str) -> dict[str, Any]:
    """Return a UI-ready, domain-based quality estimate for a source URL."""
    tier, _ = classify_source(url)
    reasons = {
        1: "Government, academic, standards, or official institutional research publisher.",
        2: "Established research, industry-analysis, news, or reference publisher.",
        3: "Independent, vendor, or otherwise unverified publisher; corroborate important claims.",
        4: "User-generated social, forum, or self-published content; use only as supporting context.",
    }
    return {
        "quality_score": SOURCE_QUALITY_SCORES[tier],
        "quality_tier": tier,
        "quality_label": SOURCE_TIER_NAMES[tier],
        "quality_reason": reasons[tier],
    }


def _with_source_quality(source: dict[str, Any]) -> dict[str, Any]:
    item = dict(source)
    item.update(source_quality(str(item.get("url", ""))))
    return item


_REPORT_URL = re.compile(r"https?://[^\s<>\"'\])]+")
_MD_LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
_URL_TRAILING = ".,;:!?)]}>*_`'\""
UNVERIFIED_LINK_NOTE = "[unverified link removed]"


def _grounding_key(url: str) -> str:
    """Compare URLs by host + path + query, ignoring scheme, `www.`, fragments, trailing slashes and punctuation."""
    url = (url or "").strip().rstrip(_URL_TRAILING)
    try:
        parts = urlsplit(url)
    except ValueError:
        return url.lower()
    host = (parts.hostname or "").lower().removeprefix("www.")
    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path.rstrip('/')}{query}".lower()


def strip_ungrounded_urls(text: str, allowed_urls) -> tuple[str, list[str]]:
    """Remove links the research never retrieved (user-supplied promo links, links recalled from memory)."""
    allowed = {_grounding_key(url) for url in (allowed_urls or []) if url}
    removed: list[str] = []

    def _is_grounded(url: str) -> bool:
        if _grounding_key(url) in allowed:
            return True
        cleaned = url.rstrip(_URL_TRAILING)
        if cleaned not in removed:
            removed.append(cleaned)
        return False

    def _md(match: re.Match) -> str:
        label, url = match.group(1), match.group(2)
        return match.group(0) if _is_grounded(url) else (f"{label} {UNVERIFIED_LINK_NOTE}" if label.strip() else UNVERIFIED_LINK_NOTE)

    def _bare(match: re.Match) -> str:
        raw = match.group(0)
        cleaned = raw.rstrip(_URL_TRAILING)
        tail = raw[len(cleaned):]
        return raw if _is_grounded(cleaned) else UNVERIFIED_LINK_NOTE + tail

    # Markdown links first (so their URL is not rewritten twice), then bare URLs outside any surviving link.
    text = _MD_LINK.sub(_md, text or "")
    pieces, last = [], 0
    for link in _MD_LINK.finditer(text):
        pieces.append(_REPORT_URL.sub(_bare, text[last:link.start()]))
        pieces.append(link.group(0))
        last = link.end()
    pieces.append(_REPORT_URL.sub(_bare, text[last:]))
    return "".join(pieces), removed


def _normalize_url_key(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return url
    return f"{parsed.scheme}://{(parsed.hostname or '').lower().removeprefix('www.')}{parsed.path.rstrip('/')}?{parsed.query}"


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "are", "how", "best", "into",
    "about", "have", "has", "your", "their", "which", "when", "where", "who", "why", "can", "does",
    "using", "use", "current", "latest", "practices",
}
_BOILERPLATE = re.compile(
    r"(cookie|subscribe|sign in|sign up|log in|newsletter|privacy policy|terms of (use|service)|"
    r"all rights reserved|skip to (main )?content|share this|follow us|accept all|menu)",
    re.IGNORECASE,
)


def relevant_excerpt(raw: str, query: str, limit: int = 3500) -> str:
    """Pick the passages of a full page that best match the search query (page text is mostly noise)."""
    text = (raw or "").strip()
    if not text:
        return ""
    terms = {t for t in re.findall(r"[a-z0-9]{4,}", (query or "").lower()) if t not in _STOPWORDS}
    paragraphs = []
    for block in re.split(r"\n\s*\n|\r\n\s*\r\n", text):
        block = re.sub(r"\s+", " ", re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", block)).strip()
        if len(block) < 60 or _BOILERPLATE.search(block[:200]):
            continue
        paragraphs.append(block[:900])
    if not paragraphs:
        return text[:limit]
    seen: set[str] = set()
    scored = []
    for position, paragraph in enumerate(paragraphs):
        key = paragraph[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        words = set(re.findall(r"[a-z0-9]{4,}", paragraph.lower()))
        score = len(terms & words) + (0.5 if re.search(r"\d", paragraph) else 0)
        scored.append((score, position, paragraph))
    chosen, used = [], 0
    for score, position, paragraph in sorted(scored, key=lambda item: (-item[0], item[1])):
        if used + len(paragraph) > limit:
            continue
        chosen.append((position, paragraph))
        used += len(paragraph) + 2
        if used >= limit:
            break
    return "\n\n".join(paragraph for _, paragraph in sorted(chosen))


def select_evidence(candidates: list[dict[str, Any]], max_sources: int) -> list[dict[str, Any]]:
    """Prefer stronger publishers, cap duplicate hosts, and attach explainable quality metadata."""
    if max_sources <= 0:
        return []
    ranked = sorted(
        enumerate(candidates),
        key=lambda pair: (source_quality(str(pair[1].get("url", "")))["quality_tier"], pair[0]),
    )
    per_domain: dict[str, int] = {}
    selected: list[dict[str, Any]] = []
    for _, raw_item in ranked:
        item = _with_source_quality(raw_item)
        host = _hostname(str(item.get("url", "")))
        if host and per_domain.get(host, 0) >= MAX_SOURCES_PER_DOMAIN:
            continue
        if host:
            per_domain[host] = per_domain.get(host, 0) + 1
        selected.append(item)
        if len(selected) >= max_sources:
            break
    return selected


def content_to_text(content) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, dict):
        return json.dumps(content, ensure_ascii=False, default=str)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                if block.strip():
                    parts.append(block.strip())
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
                elif block:
                    parts.append(str(block))
            elif block is not None:
                parts.append(str(block))
        return "\n".join(parts).strip()
    return "" if content is None else str(content).strip()


def get_research_task(messages) -> str:
    for message in reversed(messages):
        if getattr(message, "type", None) == "human" or type(message).__name__ == "HumanMessage":
            text = content_to_text(message.content)
            if text:
                return text
    return "Not provided"


def collect_search_evidence(messages, max_sources: int = 15) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    candidate_cap = max(max_sources * 3, max_sources)

    for message in messages:
        if getattr(message, "type", None) != "tool" and type(message).__name__ != "ToolMessage":
            continue

        body = content_to_text(message.content)
        if not body:
            continue

        try:
            payload: Any = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            payload = None

        results = payload.get("results", []) if isinstance(payload, dict) else []
        if isinstance(results, list):
            for item in results:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url", "")).strip()
                title = str(item.get("title", "")).strip()
                content = str(item.get("content", "")).strip()
                if not url and not content:
                    continue
                key = _normalize_url_key(url) if url else ""
                if key and key in seen_urls:
                    continue
                if key:
                    seen_urls.add(key)
                candidates.append({
                    "title": title or "Untitled search result",
                    "url": url,
                    "content": content[:1800],
                })
                if len(candidates) >= candidate_cap:
                    break

        if len(candidates) >= candidate_cap:
            break
        if not results and not (isinstance(payload, dict) and "results" in payload):
            candidates.append({
                "title": "Search tool output",
                "url": "",
                "content": body[:1800],
            })
            if len(candidates) >= candidate_cap:
                break

    return select_evidence(candidates, max_sources)


def format_evidence(sources: list[dict[str, Any]]) -> str:
    if not sources:
        return "No usable search results were collected. Do not invent researched findings."

    formatted = []
    for index, source in enumerate(sources, start=1):
        lines = [f"[Source {index}] {source['title']}"]
        if source["url"]:
            quality = source_quality(source["url"])
            lines.append(f"URL: {source['url']}")
            lines.append(f"Source type: {classify_source(source['url'])[1]}")
            lines.append(
                f"Publisher quality estimate: {quality['quality_score']}/100 "
                f"(tier {quality['quality_tier']}: {quality['quality_label']}). "
                "This is a domain-based prioritisation signal, not proof that a claim is true."
            )
        lines.append(f"Evidence/snippet: {source['content'] or '(no snippet returned)'}")
        formatted.append("\n".join(lines))
    return "\n\n".join(formatted)


def collect_public_sources(messages, max_sources: int = 15) -> list[dict[str, Any]]:
    public_sources: list[dict[str, Any]] = []
    for source in collect_search_evidence(messages, max_sources=max_sources):
        url = source.get("url", "").strip()
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        public_sources.append({
            "title": source.get("title") or "Untitled search result",
            "url": url,
            "snippet": source.get("content", "")[:600],
            **source_quality(url),
        })
    return public_sources


def merge_public_sources(*groups: list[dict[str, Any]], max_sources: int = 45) -> list[dict[str, Any]]:
    merged = []
    seen_urls = set()
    for group in groups:
        for source in group or []:
            if not isinstance(source, dict):
                continue
            url = str(source.get("url", "")).strip()
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                continue
            key = _normalize_url_key(url)
            if key in seen_urls:
                continue
            seen_urls.add(key)
            merged.append({
                "title": str(source.get("title", "Untitled search result"))[:500],
                "url": url,
                "snippet": str(source.get("snippet", ""))[:600],
            })
    return select_evidence(merged, max_sources)


def collect_evidence_from_batches(batches, max_sources: int = 15) -> list[dict[str, Any]]:
    """Flatten Tavily search batches into deduplicated evidence items."""
    result_lists: list[list[dict[str, Any]]] = []
    for batch in batches or []:
        if not isinstance(batch, dict):
            continue
        results = batch.get("results", [])
        if isinstance(results, list) and results:
            result_lists.append([item for item in results if isinstance(item, dict)])

    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    longest = max((len(items) for items in result_lists), default=0)
    candidate_cap = max_sources * 3

    for rank in range(longest):
        for items in result_lists:
            if rank >= len(items):
                continue
            item = items[rank]
            url = str(item.get("url", "")).strip()
            title = str(item.get("title", "")).strip()
            content = str(item.get("content", "")).strip()
            published = str(item.get("published_date", "") or "").strip()
            if published and content:
                content = f"[Published: {published}]\n{content}"
            if not url and not content:
                continue
            key = _normalize_url_key(url) if url else ""
            if key and key in seen_urls:
                continue
            if key:
                seen_urls.add(key)
            candidates.append({
                "title": title or "Untitled search result",
                "url": url,
                "content": content[:EVIDENCE_CONTENT_CHARS],
            })
            if len(candidates) >= candidate_cap:
                break
        if len(candidates) >= candidate_cap:
            break
    return select_evidence(candidates, max_sources)


def public_sources_from_evidence(evidence: list[dict[str, Any]], max_sources: int = 15) -> list[dict[str, Any]]:
    public_sources: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for source in evidence or []:
        if not isinstance(source, dict):
            continue
        url = str(source.get("url", "")).strip()
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or url in seen_urls:
            continue
        seen_urls.add(url)
        public_sources.append({
            "title": source.get("title") or "Untitled search result",
            "url": url,
            "snippet": str(source.get("content", ""))[:600],
            **source_quality(url),
        })
        if len(public_sources) >= max_sources:
            break
    return public_sources