from app.agents.research.sources import (
    classify_source,
    collect_evidence_from_batches,
    collect_search_evidence,
    merge_public_sources,
    source_quality,
)


class Message:
    def __init__(self, content, message_type="tool"):
        self.content = content
        self.type = message_type


def test_institutional_and_government_publishers_get_high_priority():
    for url in (
        "https://www.weforum.org/reports/future-of-jobs-2025/",
        "https://www.niti.gov.in/reports",
        "https://data.gov.in/resource/example",
        "https://www.rbi.org.in/scripts/PublicationReportDetails.aspx",
    ):
        assert classify_source(url)[0] == 1
        assert source_quality(url)["quality_score"] == 95


def test_mckinsey_is_authoritative_but_not_mislabeled_as_government_or_primary():
    tier, _ = classify_source("https://www.mckinsey.com/industries/technology/our-insights/example")
    quality = source_quality("https://www.mckinsey.com/industries/technology/our-insights/example")
    assert tier == 2
    assert quality["quality_score"] == 80
    assert quality["quality_label"] == "Authoritative research"


def test_unrecognized_personal_blog_domains_stay_below_known_publishers():
    quality = source_quality("https://anonymous-career-blog.example.org/posts/2030-skills")
    assert quality["quality_tier"] == 3
    assert quality["quality_score"] == 55


def test_social_and_self_publishing_platforms_are_low_priority():
    urls = (
        "https://www.instagram.com/p/example/",
        "https://www.linkedin.com/posts/example/",
        "https://medium.com/@anonymous/example",
        "https://random-blog.blogspot.com/2026/01/post.html",
    )
    for url in urls:
        assert classify_source(url)[0] == 4
        assert source_quality(url)["quality_score"] == 20


def test_search_evidence_is_reordered_by_quality_and_has_explainable_metadata():
    import json

    message = Message(json.dumps({"results": [
        {"title": "Social post", "url": "https://www.linkedin.com/posts/user/post", "content": "User opinion."},
        {"title": "McKinsey report", "url": "https://www.mckinsey.com/report", "content": "Industry research."},
        {"title": "Government dataset", "url": "https://data.gov.in/dataset/example", "content": "Official statistics."},
    ]}))

    evidence = collect_search_evidence([message], max_sources=3)

    assert [item["title"] for item in evidence] == [
        "Government dataset", "McKinsey report", "Social post",
    ]
    assert [item["quality_score"] for item in evidence] == [95, 80, 20]
    assert all(item.get("quality_reason") for item in evidence)


def test_batch_evidence_and_merged_public_sources_keep_quality_fields_and_rank():
    batch = {"results": [
        {"title": "Blog", "url": "https://someone.medium.com/post", "content": "Independent view."},
        {"title": "WEF", "url": "https://www.weforum.org/reports/example", "content": "Institutional data."},
        {"title": "McKinsey", "url": "https://www.mckinsey.com/report", "content": "Industry analysis."},
    ]}
    evidence = collect_evidence_from_batches([batch], max_sources=3)
    public = merge_public_sources([{
        "title": item["title"],
        "url": item["url"],
        "snippet": item["content"],
    } for item in evidence])

    assert [item["title"] for item in evidence] == ["WEF", "McKinsey", "Blog"]
    assert [item["quality_score"] for item in public] == [95, 80, 20]
    assert public[0]["quality_label"] == "Primary / official"
