from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates


APP_ROOT = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=str(APP_ROOT / "templates"))


def static_version(path: str) -> str:
    """Changes whenever the file changes, so browsers never keep serving an old app.js / app.css after an update."""
    try:
        return str(int((APP_ROOT / "static" / path).stat().st_mtime))
    except OSError:
        return "0"


templates.env.globals["static_version"] = static_version
router = APIRouter()


@router.get("/ui", response_class=HTMLResponse, include_in_schema=False)
async def research_ui(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"app_name": "Research Agent"},
    )
