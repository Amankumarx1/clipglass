import os
import sys
import shutil
import tempfile
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List


def _default_temp_storage_dir() -> str:
    """Use writable /tmp storage on Vercel or when project root is read-only."""
    if os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"):
        return os.path.join(tempfile.gettempdir(), "clipglass_downloads")
    candidate = str(Path(__file__).resolve().parent.parent / "temp_storage")
    parent = os.path.dirname(candidate)
    if not os.access(parent, os.W_OK):
        return os.path.join(tempfile.gettempdir(), "clipglass_downloads")
    return candidate

# Ensure FFmpeg, virtualenv tools (yt-dlp), and local runtimes are in PATH on Windows
if os.name == "nt":
    extra_paths = [
        Path(sys.executable).parent,
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python312",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python" / "Python312" / "Scripts",
    ]
    winget_packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if winget_packages.exists():
        for ffp in winget_packages.glob("**/ffmpeg.exe"):
            extra_paths.append(ffp.parent)
            break
    for p in extra_paths:
        if p.exists() and str(p) not in os.environ.get("PATH", ""):
            os.environ["PATH"] = f"{p}{os.pathsep}{os.environ.get('PATH', '')}"

class Settings(BaseSettings):
    ENVIRONMENT: str = "development"
    PORT: int = 8000
    PUBLIC_SITE_URL: str = ""
    ALLOWED_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    MAX_DURATION_SECONDS: int = 10800  # 3 hours
    MAX_FILE_SIZE_BYTES: int = 2 * 1024 * 1024 * 1024  # 2 GB
    FILE_TTL_SECONDS: int = 900  # 15 minutes
    MAX_CONCURRENT_JOBS: int = 10
    MAX_JOBS_PER_IP: int = 5
    RATE_LIMIT_INSPECT_PER_MINUTE: int = 10
    RATE_LIMIT_JOBS_PER_10_MINUTES: int = 5

    TEMP_STORAGE_DIR: str = _default_temp_storage_dir()

    REDIS_URL: str = "redis://localhost:6379/0"
    USE_REDIS: bool = False
    TRUST_PROXY_HEADERS: bool = False
    RATE_LIMIT_SALT: str = ""
    BLOB_READ_WRITE_TOKEN: str = ""

    TURNSTILE_SECRET_KEY: str = ""
    TURNSTILE_ENABLED: bool = False

    YOUTUBE_PROXY: str = ""
    YOUTUBE_COOKIES_FILE: str = ""
    INSTAGRAM_PROXY: str = ""
    INSTAGRAM_COOKIES_FILE: str = ""

    # Auto Clip Engine Settings
    CLIP_DURATION_CAP: int = 14400  # 4 hours cap for Auto Clip / Long Gameplay & Streams
    WHISPER_MODEL: str = "base"     # tiny, base, small, medium
    WHISPER_DEVICE: str = "cpu"     # cpu or cuda
    WHISPER_COMPUTE_TYPE: str = "int8" # int8, float16, float32
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-3-5-sonnet-20241022"
    ANTHROPIC_FAST_MODEL: str = "claude-3-5-haiku-20241022"
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_MODEL: str = "anthropic/claude-3.5-sonnet"
    OPENROUTER_FAST_MODEL: str = "anthropic/claude-3.5-haiku"
    HUGGINGFACE_API_KEY: str = ""
    HUGGINGFACE_MODEL: str = "meta-llama/Llama-3.2-3B-Instruct"
    HUGGINGFACE_BASE_URL: str = "https://router.huggingface.co/v1"
    OLLAMA_BASE_URL: str = ""
    OLLAMA_MODEL: str = "llama3.2"
    LLM_COMPLEXITY_CHAR_THRESHOLD: int = 9000
    LLM_MAX_PROMPT_CHARS: int = 24000
    LLM_MAX_OUTPUT_TOKENS: int = 1200
    ENABLE_LOCAL_CLIPS_KITTY_ADAPTER: bool = False

    SENTRY_DSN: str = ""

    model_config = SettingsConfigDict(env_file=[".env", "../.env", "../../.env"], extra="ignore")

    @property
    def allowed_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",") if origin.strip()]

settings = Settings()

# Ensure temp storage directory exists (fall back to system /tmp if path is read-only)
try:
    os.makedirs(settings.TEMP_STORAGE_DIR, exist_ok=True)
except OSError:
    settings.TEMP_STORAGE_DIR = os.path.join(tempfile.gettempdir(), "clipglass_downloads")
    os.makedirs(settings.TEMP_STORAGE_DIR, exist_ok=True)
