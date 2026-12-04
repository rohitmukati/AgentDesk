from app.services import export_service as ex


def test_file_name_in_the_query_is_not_an_export_request():
    assert ex.detect_export_formats("squares.csv se ek line chart banao aur chart.png mein save karo") == []
    assert ex.detect_export_formats("report.pdf padho aur summary bana do") == []


def test_real_export_requests_still_work():
    assert ex.detect_export_formats("make csv of top 10 phones") == ["csv"]
    assert ex.detect_export_formats("summary bana do in pdf") == ["pdf"]
    assert ex.detect_export_formats("squares.csv ka chart bana do and give me a pdf") == ["pdf"]


def test_hint_tells_the_agent_to_build_the_real_file_when_code_tools_exist():
    plain = ex.export_hint(["csv"])
    assert "markdown table" in plain and "code tools" not in plain      # unchanged without the sandbox
    with_tools = ex.export_hint(["csv"], code_tools=True)
    assert "code tools" in with_tools and ".xlsx" in with_tools and "markdown table" not in with_tools
    assert "code tools" in ex.export_hint(["pptx"], code_tools=True)
    assert ex.export_hint(["pdf"], code_tools=True) == ex.export_hint(["pdf"])   # the sandbox cannot make PDFs
    assert ex.export_hint([], code_tools=True) == ""
