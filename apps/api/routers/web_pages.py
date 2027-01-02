from pathlib import Path
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from app.config import settings
from app.seo import build_page_seo

router = APIRouter(include_in_schema=False)

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.auto_reload = settings.ENVIRONMENT != "production"


def _render_page(request: Request, template_name: str, active_page: str, status_code: int = 200, **extra):
    context = {
        "active_page": active_page,
        "seo": build_page_seo(active_page, request),
        **extra,
    }
    return templates.TemplateResponse(
        request=request,
        name=template_name,
        context=context,
        status_code=status_code,
    )


# 01. Home / Index
@router.get("/", response_class=HTMLResponse)
async def home_page(request: Request):
    return _render_page(request, "index.html", "home")


# 02. Downloader
@router.get("/downloader", response_class=HTMLResponse)
async def downloader_page(request: Request):
    return _render_page(request, "downloader.html", "downloader")


# 03. Audio Studio (supports both /studio and /audio-studio; canonical is /audio-studio)
@router.get("/studio", response_class=HTMLResponse)
@router.get("/audio-studio", response_class=HTMLResponse)
async def audio_studio_page(request: Request):
    return _render_page(request, "audio_studio.html", "studio")


# 04. Video Trimmer (supports both /trimmer and /video-trimmer; canonical is /video-trimmer)
@router.get("/video-trimmer", response_class=HTMLResponse)
@router.get("/trimmer", response_class=HTMLResponse)
async def video_trimmer_page(request: Request):
    return _render_page(request, "video_trimmer.html", "video_trimmer")


# 05. Auto Clip Studio
@router.get("/auto-clip", response_class=HTMLResponse)
async def auto_clip_page(request: Request):
    return _render_page(request, "auto_clip.html", "auto_clip")


# 06. Auto Clip Editor
@router.get("/auto-clip/editor", response_class=HTMLResponse)
@router.get("/auto-clip/edit/{clip_id}", response_class=HTMLResponse)
async def auto_clip_editor_page(request: Request, clip_id: str = None):
    return _render_page(request, "auto_clip_editor.html", "auto_clip_editor", clip_id=clip_id)


# 07. Queue Manager / Jobs
@router.get("/jobs", response_class=HTMLResponse)
async def jobs_page(request: Request):
    return _render_page(request, "jobs.html", "jobs")


# 08. Job Details
@router.get("/jobs/{job_id}", response_class=HTMLResponse)
async def job_details_page(request: Request, job_id: str):
    return _render_page(request, "job_details.html", "job_details", job_id=job_id)


# 09. Recent Downloads
@router.get("/recent", response_class=HTMLResponse)
async def recent_page(request: Request):
    return _render_page(request, "recent.html", "recent")


# 10. Settings
@router.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    return _render_page(request, "settings.html", "settings")


# 11. FAQ
@router.get("/faq", response_class=HTMLResponse)
async def faq_page(request: Request):
    return _render_page(request, "faq.html", "faq")


# 12. How It Works
@router.get("/how-it-works", response_class=HTMLResponse)
async def how_it_works_page(request: Request):
    return _render_page(request, "how_it_works.html", "how_it_works")


# 13. Terms of Service
@router.get("/terms", response_class=HTMLResponse)
async def terms_page(request: Request):
    return _render_page(request, "terms.html", "terms")


# 14. Privacy Policy
@router.get("/privacy", response_class=HTMLResponse)
async def privacy_page(request: Request):
    return _render_page(request, "privacy.html", "privacy")


# 15. Copyright & DMCA
@router.get("/copyright", response_class=HTMLResponse)
async def copyright_page(request: Request):
    return _render_page(request, "copyright.html", "copyright")


# 16. Design Showcase
@router.get("/design", response_class=HTMLResponse)
async def design_page(request: Request):
    return _render_page(request, "design.html", "design")


# 17. 404 Page
@router.get("/404", response_class=HTMLResponse)
async def not_found_page(request: Request):
    return _render_page(request, "404.html", "404", status_code=404)
