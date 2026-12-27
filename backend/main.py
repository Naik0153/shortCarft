import asyncio
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from cache_service import cache_status
from db_service import is_supabase_configured, save_video_metadata
from downloader_service import DOWNLOADS_DIR, inspect_media_url, prepare_media_file
from models import (
    AnalyzeRequest,
    BatchRenderRequest,
    DownloaderInspectRequest,
    DownloaderPrepareRequest,
    JobStatusResponse,
    PreviewRequest,
    RenderRequest,
    TranslateCaptionsRequest,
)
from rate_limiter import RateLimitExceeded, check_rate_limit
from render_service import (
    CLIPS_DIR,
    JOBS,
    RENDERS_DIR,
    THUMBS_DIR,
    get_job_status,
    ingest_uploaded_video_sync,
    prepare_preview_clip,
    save_uploaded_audio,
    start_batch_render_jobs,
    start_render_job,
)
from storage_service import is_r2_configured
from youtube_service import (
    YouTubeExtractionError,
    analyze_uploaded_video,
    analyze_youtube_video,
    detect_yt_js_environment,
    translate_transcript_segments,
)
from shortsrank_service import (
    GenerateAIShotRequest,
    LinkImportRequest,
    SR_MEDIA_DIR,
    SR_RENDERS_DIR,
    ShortsRankRenderRequest,
    TTSRequest,
    generate_ai_shot_sync,
    generate_tts_voiceover,
    import_link_media,
    list_or_seed_samples_sync,
    render_shortsrank_video,
    save_uploaded_media_sync,
)

class SelectiveGZipMiddleware:
    """Compress JSON/HTML/CSS/JS while leaving /api/media/ Range streams untouched."""

    def __init__(self, app_asgi, minimum_size: int = 1024):
        self.app_asgi = app_asgi
        self.gzip = GZipMiddleware(app_asgi, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        p = scope.get("path") or ""
        if scope.get("type") == "http" and (
            p.startswith("/api/media/")
            or p.startswith("/api/downloader/files/")
            or p.startswith("/api/shortsrank/media/")
            or p.startswith("/api/shortsrank/renders/")
        ):
            await self.app_asgi(scope, receive, send)
            return
        await self.gzip(scope, receive, send)


app = FastAPI(title="ShortCraft Studio — 4K Viral Shorts Platform", version="3.0.0")

app.add_middleware(SelectiveGZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@app.middleware("http")
async def no_cache_frontend(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in ("/", "/downloader", "/shortsrank", "/studio") or path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


def _apply_watermark_option(req: RenderRequest) -> None:
    if req.remove_watermark:
        req.caption_style.permanent_watermark_text = None
    else:
        req.caption_style.permanent_watermark_text = "Made with ShortCraft"


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "unknown") or "unknown"


@app.exception_handler(RateLimitExceeded)
async def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": exc.message, "code": "RATE_LIMITED", "error_code": "RATE_LIMITED"},
        headers={"Retry-After": str(getattr(exc, "retry_after_seconds", 10))},
    )


@app.exception_handler(YouTubeExtractionError)
async def youtube_error_handler(request: Request, exc: YouTubeExtractionError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message, "error_code": exc.code, "title": exc.title},
    )


@app.get("/api/health")
async def health():
    yt_env = detect_yt_js_environment()
    return {
        "status": "ok",
        "cache": cache_status(),
        "supabase_configured": is_supabase_configured(),
        "r2_configured": is_r2_configured(),
        "youtube_runtime": {
            "js_runtime": yt_env.get("runtime"),
            "ejs_installed": yt_env.get("ejs_installed"),
            "yt_dlp_version": yt_env.get("yt_dlp_version"),
        },
    }


@app.post("/api/analyze")
async def api_analyze(req: AnalyzeRequest, request: Request):
    check_rate_limit(f"analyze:{_client_ip(request)}", max_requests=25, window_seconds=60)
    try:
        analysis = await analyze_youtube_video(req)
        try:
            await save_video_metadata(
                user_id="public",
                youtube_video_id=analysis.video_id,
                youtube_url=analysis.youtube_url,
                title=analysis.title,
                channel=analysis.channel,
                duration=analysis.duration,
                license_str=analysis.license,
                is_cc=analysis.is_creative_commons,
            )
        except Exception:
            pass
        return analysis.model_dump()
    except YouTubeExtractionError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to analyze YouTube video. Please try again shortly.")


@app.post("/api/upload-video")
async def api_upload_video(
    request: Request,
    file: UploadFile = File(...),
    clip_length_pref: str = Form("60s"),
    max_clips: int = Form(5),
    clip_order: str = Form("virality"),
    topic_filter: Optional[str] = Form(None),
):
    check_rate_limit(f"upload_video:{_client_ip(request)}", max_requests=15, window_seconds=60)
    content = await file.read()
    try:
        meta = await asyncio.to_thread(ingest_uploaded_video_sync, file.filename or "upload.mp4", content)
        analysis = analyze_uploaded_video(
            video_id=meta["video_id"],
            title=meta["title"],
            duration=meta["duration"],
            width=meta["width"],
            height=meta["height"],
            thumbnail_url=meta["thumbnail_url"],
            clip_length_pref=clip_length_pref,
            max_clips=max_clips,
            clip_order=clip_order,
            topic_filter=topic_filter,
        )
        return analysis.model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to process uploaded video file.")


@app.post("/api/translate-captions")
async def api_translate_captions(req: TranslateCaptionsRequest, request: Request):
    check_rate_limit(f"translate:{_client_ip(request)}", max_requests=40, window_seconds=60)
    try:
        tx = await translate_transcript_segments(req)
        return tx.model_dump()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Caption translation failed: {exc}")


@app.post("/api/upload-audio")
async def api_upload_audio(request: Request, file: UploadFile = File(...)):
    check_rate_limit(f"upload:{_client_ip(request)}", max_requests=25, window_seconds=60)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty.")
    ext = Path(file.filename or "voice.webm").suffix or ".webm"
    audio_id = save_uploaded_audio(content, ext)
    return {"audio_id": audio_id}


@app.post("/api/preview-clip")
async def api_preview_clip(req: PreviewRequest, request: Request):
    check_rate_limit(f"preview:{_client_ip(request)}", max_requests=35, window_seconds=60)
    try:
        preview_url = await prepare_preview_clip(req)
        return {"preview_url": preview_url}
    except YouTubeExtractionError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        from youtube_service import classify_yt_error
        classified = classify_yt_error(exc)
        raise HTTPException(
            status_code=classified.status_code,
            detail=f"Failed to prepare preview clip: {classified.message}",
        )


@app.post("/api/render")
async def api_render(req: RenderRequest, request: Request):
    check_rate_limit(f"render:{_client_ip(request)}", max_requests=20, window_seconds=60)
    if req.end <= req.start + 1.0:
        raise HTTPException(status_code=400, detail="Clip duration must be at least 1 second.")

    _apply_watermark_option(req)
    job = await start_render_job(req)
    return job.model_dump()


@app.post("/api/render/batch")
async def api_batch_render(req: BatchRenderRequest, request: Request):
    check_rate_limit(f"batch:{_client_ip(request)}", max_requests=10, window_seconds=60)
    if not req.clips:
        raise HTTPException(status_code=400, detail="No clips provided for batch export.")
    for c in req.clips:
        if c.end <= c.start + 1.0:
            raise HTTPException(status_code=400, detail=f"Clip '{c.title}' must be at least 1 second.")
        _apply_watermark_option(c)

    jobs = await start_batch_render_jobs(req)
    return {"jobs": [j.model_dump() for j in jobs]}


@app.get("/api/jobs/{job_id}", response_model=JobStatusResponse)
async def api_job_status(job_id: str):
    job = get_job_status(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found.")
    return job


@app.get("/api/media/clips/{filename}")
async def get_clip_media(filename: str):
    safe_name = Path(filename).name
    file_path = CLIPS_DIR / safe_name
    if not file_path.exists() or file_path.stat().st_size < 10_000:
        raise HTTPException(status_code=404, detail="Clip preview not found.")
    return FileResponse(
        file_path,
        media_type="video/mp4",
        headers={"Cache-Control": "public, max-age=3600", "Accept-Ranges": "bytes"},
    )


@app.get("/api/media/renders/{filename}")
async def get_rendered_media(filename: str, download: int = Query(default=0)):
    safe_name = Path(filename).name
    file_path = RENDERS_DIR / safe_name
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Rendered video not found.")
    if download:
        return FileResponse(
            file_path,
            media_type="video/mp4",
            filename=safe_name,
            headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
        )
    return FileResponse(file_path, media_type="video/mp4")


@app.get("/api/media/thumbs/{filename}")
async def get_thumb_media(filename: str):
    safe_name = Path(filename).name
    file_path = THUMBS_DIR / safe_name
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found.")
    return FileResponse(file_path, media_type="image/jpeg")


@app.post("/api/downloader/inspect")
async def api_downloader_inspect(req: DownloaderInspectRequest, request: Request):
    check_rate_limit(f"dl_inspect:{_client_ip(request)}", max_requests=40, window_seconds=60)
    try:
        return await inspect_media_url(req.url)
    except YouTubeExtractionError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=500, detail="Could not inspect that URL right now. Ensure the link is public and try again.")


@app.post("/api/downloader/prepare")
async def api_downloader_prepare(req: DownloaderPrepareRequest, request: Request):
    check_rate_limit(f"dl_prep:{_client_ip(request)}", max_requests=25, window_seconds=60)
    try:
        return await prepare_media_file(req.url, req.format_id, req.title, req.direct_url)
    except YouTubeExtractionError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        raise HTTPException(status_code=500, detail="Download preparation failed. Please try another format or public URL.")


@app.get("/api/downloader/files/{filename}")
async def get_downloader_file(filename: str, download: int = Query(default=1)):
    safe_name = Path(filename).name
    file_path = DOWNLOADS_DIR / safe_name
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Downloaded media file not found.")
    ext = file_path.suffix.lower()
    mime_map = {
        ".mp4": "video/mp4",
        ".mp3": "audio/mpeg",
        ".gif": "image/gif",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
    media_type = mime_map.get(ext, "application/octet-stream")
    if download:
        return FileResponse(
            file_path,
            media_type=media_type,
            filename=safe_name,
            headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
        )
    return FileResponse(file_path, media_type=media_type)


@app.get("/downloader")
@app.get("/shortcraft-downloader")
@app.get("/shortcart-downloader")
@app.get("/instagram-downloader")
@app.get("/pinterest-downloader")
@app.get("/redgifs-downloader")
@app.get("/imgur-downloader")
@app.get("/giphy-downloader")
@app.get("/streamable-downloader")
@app.get("/suno-ai-downloader")
async def serve_downloader_page():
    return FileResponse(FRONTEND_DIR / "downloader.html")


@app.get("/shortsrank")
@app.get("/studio")
async def serve_shortsrank_page():
    return FileResponse(FRONTEND_DIR / "shortsrank.html")


@app.post("/api/shortsrank/tts")
async def api_shortsrank_tts(req: TTSRequest, request: Request):
    check_rate_limit(f"sr_tts:{_client_ip(request)}", max_requests=30, window_seconds=60)
    try:
        return await generate_tts_voiceover(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Voiceover generation failed: {exc}") from exc


@app.post("/api/shortsrank/upload-media")
async def api_shortsrank_upload_media(request: Request, file: UploadFile = File(...)):
    check_rate_limit(f"sr_upload:{_client_ip(request)}", max_requests=40, window_seconds=60)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    try:
        return await asyncio.to_thread(save_uploaded_media_sync, file.filename or "clip.mp4", content)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Media upload failed: {exc}") from exc


@app.post("/api/shortsrank/import-link")
async def api_shortsrank_import_link(req: LinkImportRequest, request: Request):
    check_rate_limit(f"sr_import:{_client_ip(request)}", max_requests=25, window_seconds=60)
    try:
        return await import_link_media(req.url)
    except YouTubeExtractionError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Link import failed: {exc}") from exc


@app.get("/api/shortsrank/samples")
async def api_shortsrank_samples():
    try:
        return {"samples": await asyncio.to_thread(list_or_seed_samples_sync)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not load sample clips: {exc}") from exc


@app.post("/api/shortsrank/generate-ai")
async def api_shortsrank_generate_ai(req: GenerateAIShotRequest, request: Request):
    check_rate_limit(f"sr_ai:{_client_ip(request)}", max_requests=25, window_seconds=60)
    try:
        return await asyncio.to_thread(generate_ai_shot_sync, req)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI shot generation failed: {exc}") from exc


@app.post("/api/shortsrank/render")
async def api_shortsrank_render(req: ShortsRankRenderRequest, request: Request):
    check_rate_limit(f"sr_render:{_client_ip(request)}", max_requests=20, window_seconds=60)
    try:
        return await render_shortsrank_video(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"ShortsRank render failed: {exc}") from exc


@app.get("/api/shortsrank/media/{filename}")
async def serve_shortsrank_media(filename: str):
    safe_name = Path(filename).name
    target = SR_MEDIA_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Media file not found.")
    return FileResponse(path=str(target))


@app.get("/api/shortsrank/renders/{filename}")
async def serve_shortsrank_render(filename: str, download: int = 0):
    safe_name = Path(filename).name
    target = SR_RENDERS_DIR / safe_name
    if not target.exists():
        raise HTTPException(status_code=404, detail="Rendered file not found.")
    headers = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    return FileResponse(path=str(target), media_type="video/mp4", headers=headers)


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
else:
    @app.get("/")
    async def backend_root():
        return {"status": "ok", "service": "ShortCraft Backend", "health": "/api/health"}
