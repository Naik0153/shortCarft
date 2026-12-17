from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from models import (
    AnalyzeRequest,
    AnalyzeResponse,
    BatchRenderRequest,
    JobStatusResponse,
    PreviewRequest,
    RenderRequest,
    TranslateCaptionsRequest,
    TranslateCaptionsResponse,
)
from render_service import (
    CLIPS_DIR,
    JOBS,
    RENDERS_DIR,
    prepare_preview_clip,
    save_uploaded_audio,
    start_batch_render_jobs,
    start_render_job,
)
from youtube_service import analyze_youtube_video, translate_transcript_segments

app = FastAPI(title="ShortCraft Studio — Turn YouTube Videos into Shorts", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.post("/api/analyze", response_model=AnalyzeResponse)
async def api_analyze(req: AnalyzeRequest):
    try:
        return await analyze_youtube_video(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to analyze YouTube video: {exc}")


@app.post("/api/translate-captions", response_model=TranslateCaptionsResponse)
async def api_translate_captions(req: TranslateCaptionsRequest):
    try:
        return await translate_transcript_segments(req)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Caption translation failed: {exc}")


@app.post("/api/upload-audio")
async def api_upload_audio(file: UploadFile = File(...)):
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty.")
    ext = Path(file.filename or "voice.webm").suffix or ".webm"
    audio_id = save_uploaded_audio(content, ext)
    return {"audio_id": audio_id}


@app.post("/api/preview-clip")
async def api_preview_clip(req: PreviewRequest):
    try:
        preview_url = await prepare_preview_clip(req)
        return {"preview_url": preview_url}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to prepare preview clip: {exc}")


@app.post("/api/render", response_model=JobStatusResponse)
async def api_render(req: RenderRequest):
    if req.end <= req.start + 1.0:
        raise HTTPException(status_code=400, detail="Clip duration must be at least 1 second.")
    return await start_render_job(req)


@app.post("/api/render/batch", response_model=list[JobStatusResponse])
async def api_batch_render(req: BatchRenderRequest):
    if not req.clips:
        raise HTTPException(status_code=400, detail="No clips provided for batch export.")
    for c in req.clips:
        if c.end <= c.start + 1.0:
            raise HTTPException(status_code=400, detail=f"Clip '{c.title}' must be at least 1 second.")
    return await start_batch_render_jobs(req)


@app.get("/api/jobs/{job_id}", response_model=JobStatusResponse)
async def api_job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Render job not found.")
    return job


@app.get("/api/media/clips/{filename}")
async def get_clip_media(filename: str):
    safe_name = Path(filename).name
    file_path = CLIPS_DIR / safe_name
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Clip preview not found.")
    return FileResponse(file_path, media_type="video/mp4")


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


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
