from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_ui_renders_jinja_template():
    response = client.get("/ui")
    assert response.status_code == 200
    assert "What can I help you explore?" in response.text
    assert 'id="query-form"' in response.text
    assert 'id="messages"' in response.text
    assert 'id="sidebar-toggle"' in response.text
    assert 'id="app-menu"' in response.text
    assert 'data-theme-choice="dark"' in response.text
    assert "/static/css/app.css" in response.text
    assert "/static/js/app.js" in response.text


def test_static_assets_are_served():
    css_response = client.get("/static/css/app.css")
    js_response = client.get("/static/js/app.js")
    assert css_response.status_code == 200
    assert "activity-panel" in css_response.text
    assert js_response.status_code == 200
    assert "event: activity" in js_response.text or 'activity: (data)' in js_response.text
    # Security headers are added to every response.
    assert css_response.headers["x-content-type-options"] == "nosniff"
    assert css_response.headers["x-frame-options"] == "DENY"
