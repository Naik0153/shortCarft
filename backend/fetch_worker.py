import hmac
import ipaddress
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from models import AnalyzeRequest
from rate_limiter import RateLimitExceeded, check_rate_limit
from youtube_service import YouTubeExtractionError, analyze_youtube_video, detect_yt_js_environment

worker_app = FastAPI(title="ShortCraft Media-Fetch Worker", version="1.0.0")


def _caller_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff
    return (request.client.host if request.client else "unknown") or "unknown"


def _verify_worker_access(request: Request) -> str:
    """Enforce Bearer token authentication and IP allowlist so this service is never an open proxy."""
    client_ip = _caller_ip(request)
    allowed_raw = (os.getenv("FETCH_WORKER_ALLOWED_IPS") or "").strip()
    if allowed_raw:
        allowed = False
        try:
            ip_obj = ipaddress.ip_address(client_ip)
            for entry in allowed_raw.split(","):
                ent = entry.strip()
                if not ent:
                    continue
                if "/" in ent:
                    if ip_obj in ipaddress.ip_network(ent, strict=False):
                        allowed = True
                        break
                elif client_ip == ent:
                    allowed = True
                    break
        except ValueError:
            allowed = False
        if not allowed:
            raise HTTPException(status_code=403, detail="Caller IP is not on the fetch worker allowlist.")

    expected_token = (os.getenv("FETCH_WORKER_TOKEN") or "").strip()
    if not expected_token:
        raise HTTPException(status_code=401, detail="Fetch worker token is not configured.")

    auth_hdr = (request.headers.get("authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer authorization token.")
    provided = auth_hdr[7:].strip()
    if not hmac.compare_digest(provided, expected_token):
        raise HTTPException(status_code=403, detail="Invalid fetch worker authorization token.")

    return client_ip


@worker_app.exception_handler(RateLimitExceeded)
async def worker_rl_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": exc.message, "error_code": "RATE_LIMITED"},
        headers={"Retry-After": str(getattr(exc, "retry_after_seconds", 10))},
    )


@worker_app.exception_handler(YouTubeExtractionError)
async def worker_yt_handler(request: Request, exc: YouTubeExtractionError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message, "error_code": exc.code, "title": exc.title},
    )


@worker_app.get("/health")
async def worker_health():
    yt_env = detect_yt_js_environment()
    return {
        "status": "ok",
        "service": "shortcraft-fetch-worker",
        "youtube_runtime": {
            "js_runtime": yt_env.get("runtime"),
            "ejs_installed": yt_env.get("ejs_installed"),
            "yt_dlp_version": yt_env.get("yt_dlp_version"),
        },
    }


@worker_app.post("/worker/analyze")
async def worker_analyze(req: AnalyzeRequest, request: Request, caller_ip: str = Depends(_verify_worker_access)):
    check_rate_limit(f"worker_analyze:{caller_ip}", max_requests=30, window_seconds=60)
    analysis = await analyze_youtube_video(req)
    return analysis.model_dump()
