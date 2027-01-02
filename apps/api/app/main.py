import asyncio
import os
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.config import settings
from app.seo import build_page_seo, build_robots_txt, build_sitemap_xml

if getattr(settings, "SENTRY_DSN", ""):
    try:
        import sentry_sdk
        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            environment=getattr(settings, "ENVIRONMENT", "development"),
            traces_sample_rate=0.1,
        )
    except ImportError:
        pass

from routers import inspect, jobs, health, explainer, clip, web_pages
from services.sweeper_service import run_cleanup_sweeper, clean_stale_storage_on_startup

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

@asynccontextmanager
async def lifespan(app: FastAPI):
    clean_stale_storage_on_startup()
    # On serverless/Vercel containers, avoid an infinite background wake-up loop when idle.
    # Cleanup runs lazily on demand via sweep_expired_jobs() when requests handle jobs.
    is_vercel = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
    enable_bg_sweeper = os.environ.get("ENABLE_BACKGROUND_SWEEPER", "").strip().lower() in ("1", "true", "yes")
    sweeper_task = asyncio.create_task(run_cleanup_sweeper()) if (not is_vercel or enable_bg_sweeper) else None
    yield
    if sweeper_task is not None:
        sweeper_task.cancel()
        try:
            await sweeper_task
        except asyncio.CancelledError:
            pass

app = FastAPI(
    title="ClipGlass",
    version="2.0.0",
    description="Liquid Glass Media Processing Engine (Pure Python, HTML, CSS, Tailwind)",
    lifespan=lifespan
)

# Mount static files
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

allowed_origins = [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    *(settings.allowed_origins_list or [])
]
for _vercel_env_var in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
    _v_host = os.environ.get(_vercel_env_var, "").strip()
    if _v_host:
        _v_origin = _v_host if _v_host.startswith("http") else f"https://{_v_host}"
        if _v_origin not in allowed_origins:
            allowed_origins.append(_v_origin)
is_wildcard = "*" in allowed_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins if not is_wildcard else ["*"],
    allow_credentials=not is_wildcard,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=500)

_PUBLIC_HTML_ROUTES = {
    "/",
    "/downloader",
    "/studio",
    "/audio-studio",
    "/video-trimmer",
    "/trimmer",
    "/auto-clip",
    "/auto-clip/editor",
    "/jobs",
    "/recent",
    "/settings",
    "/faq",
    "/how-it-works",
    "/terms",
    "/privacy",
    "/copyright",
    "/design",
}

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Server"] = "ClipGlass"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.tailwindcss.com https://cdnjs.cloudflare.com https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https: blob:; "
        "media-src 'self' blob: data:; "
        "connect-src 'self' https: wss: ws: http://localhost:* http://127.0.0.1:*; "
        "frame-ancestors 'none';"
    )
    if settings.ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    if request.url.path.startswith("/static/"):
        if "v=" in request.url.query:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=604800"
    elif "text/html" in (response.headers.get("content-type") or ""):
        if request.method in ("GET", "HEAD") and response.status_code == 200 and request.url.path in _PUBLIC_HTML_ROUTES:
            response.headers["Cache-Control"] = "public, max-age=60, s-maxage=3600, stale-while-revalidate=86400"
        else:
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response

@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code == 404 and "text/html" in request.headers.get("accept", ""):
        return web_pages.templates.TemplateResponse(
            request=request,
            name="404.html",
            context={"active_page": "404", "seo": build_page_seo("404", request)},
            status_code=404,
        )
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

# Web pages & documentation routes
app.include_router(web_pages.router)

# API routes
app.include_router(health.router)
app.include_router(inspect.router)
app.include_router(jobs.router)
app.include_router(explainer.router)
app.include_router(clip.router)

# Direct unversioned /api alias routes
@app.get("/robots.txt", include_in_schema=False)
async def robots_txt(request: Request):
    return PlainTextResponse(
        build_robots_txt(request),
        headers={"Cache-Control": "public, max-age=86400, s-maxage=86400"},
    )


@app.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml(request: Request):
    return Response(
        content=build_sitemap_xml(request),
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400, s-maxage=86400"},
    )

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return RedirectResponse(url="/static/img/icon.png", status_code=307)


@app.get("/api/inspect")
@app.post("/api/inspect")
async def alias_inspect(request: Request):
    if request.method == "GET":
        url = request.query_params.get("url") or ""
        return await inspect.inspect_get_endpoint(request, url)
    body = await request.json()
    from schemas.inspect import InspectRequest
    return await inspect.inspect_endpoint(request, InspectRequest(**body))

@app.get("/api/audio-stream")
async def alias_audio_stream(request: Request, url: str):
    return await inspect.audio_stream_endpoint(request, url)

@app.get("/api/jobs")
async def alias_list_jobs():
    return await jobs.list_jobs()

@app.post("/api/jobs")
async def alias_create_job(request: Request):
    from schemas.jobs import JobCreateRequest
    body = await request.json()
    return await jobs.create_job(request, JobCreateRequest(**body))

@app.get("/api/jobs/{job_id}/file")
async def alias_download_job_file(job_id: str, request: Request):
    return await jobs.download_job_file(job_id, request)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.PORT, reload=True)
