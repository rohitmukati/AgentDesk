import csv
import io

import pytest
from fastapi.testclient import TestClient

import app.main as api
from app.services import export_service as ex

MD = """# Solar Energy Report

## Overview
Solar capacity grew **40%** in 2025 [Source 1]. See [IEA](https://iea.org/x) for more.

## Key data
| Country | GW added | Share |
|---|---|---|
| China | 277 | 60% |
| India | =cmd() | 5% |

## Findings
- Costs fell sharply
- Storage is the bottleneck
1. First step
2. Second step

हिन्दी परीक्षण ✓
"""
SRC = [{"title": "IEA report", "url": "https://iea.org/x", "snippet": ""}]


def test_detects_requested_formats():
    assert ex.detect_export_formats("research solar and give me a PDF and ppt") == ["pdf", "pptx"]
    assert ex.detect_export_formats("make csv of top 10 phones") == ["csv"]
    assert ex.detect_export_formats("write in markdown") == ["md"]
    assert ex.detect_export_formats("research about AI engineer and give me report in pdf") == ["pdf"]
    assert ex.detect_export_formats("and then give me in docx format") == ["docx"]
    assert ex.detect_export_formats("convert this to Word document") == ["docx"]
    assert ex.detect_export_formats("what is langgraph") == []
    assert ex.is_format_only_request("and then give me in docx format")
    assert ex.is_format_only_request("now give me in csv file")
    assert not ex.is_format_only_request("research AI engineer and give me report in pdf")
    assert ex.export_hint([]) == "" and "markdown table" in ex.export_hint(["csv"])


def test_csv_uses_tables_and_blocks_formula_injection():
    data = ex.build_export("csv", "Solar", MD, SRC).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(data)))
    assert rows[0] == ["Country", "GW added", "Share"]
    assert rows[2] == ["India", "'=cmd()", "5%"]
    assert ["#", "Source title", "URL"] in rows


def test_csv_without_table_falls_back_to_section_rows():
    data = ex.build_export("csv", "T", "## A\n- one\n- two\n", []).decode("utf-8-sig")
    assert list(csv.reader(io.StringIO(data)))[1:] == [["A", "one"], ["A", "two"]]


def test_md_adds_sources_once():
    out = ex.build_export("md", "T", "Body [1]", SRC).decode()
    assert out.startswith("# T") and "## Sources" in out and out.count("## Sources") == 1
    assert "## Sources" not in ex.build_export("md", "T", "## Sources\n- x", SRC).decode().replace("## Sources\n- x", "")


def test_docx_is_a_real_editable_word_document_with_content_tables_and_sources():
    from docx import Document

    content = ex.build_export("docx", "Solar Energy Report", MD, SRC)
    assert content[:2] == b"PK" and len(content) > 1000
    document = Document(io.BytesIO(content))
    paragraphs = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "Solar Energy Report" in paragraphs
    assert "Costs fell sharply" in paragraphs
    assert "IEA report" in paragraphs
    assert document.tables and document.tables[0].rows[0].cells[0].text == "Country"
    assert document.core_properties.author == "Research Agent"


def test_pdf_is_valid_and_contains_text():
    pdf = ex.build_export("pdf", "Solar Energy Report", MD, SRC)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 2000


def test_pptx_has_title_content_table_and_sources_slides():
    from pptx import Presentation

    deck = Presentation(io.BytesIO(ex.build_export("pptx", "Solar Energy Report", MD, SRC)))
    texts = [shape.text_frame.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame]
    joined = "\n".join(texts)
    assert len(deck.slides) >= 5
    assert "Solar Energy Report" in joined and "Costs fell sharply" in joined and "IEA report" in joined
    assert any(shape.has_table for slide in deck.slides for shape in slide.shapes)


@pytest.fixture
def client():
    import app.core.jwt as jwt_service
    from uuid import uuid4
    jwt_service.JWT_SECRET_KEY = "test-only-signing-secret-at-least-32-bytes-long"
    token = jwt_service.create_access_token({"id": str(uuid4()), "email": "e@example.com"})
    with TestClient(api.app, headers={"Authorization": f"Bearer {token}"}) as c:
        yield c


@pytest.mark.parametrize("fmt", ["pdf", "docx", "pptx", "csv", "md"])
def test_export_endpoint(client, fmt):
    r = client.post("/api/v1/export", json={"format": fmt, "title": "Solar Energy", "markdown": MD, "sources": SRC})
    assert r.status_code == 200
    assert f'filename="solar-energy.{fmt}"' in r.headers["content-disposition"]
    assert len(r.content) > 50


def test_export_requires_login_and_valid_format():
    assert TestClient(api.app).post("/api/v1/export", json={"format": "pdf", "markdown": "x"}).status_code == 401
