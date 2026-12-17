$ErrorActionPreference = "Stop"
$BackendDir = Join-Path $PSScriptRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

if (-not (Test-Path $PythonExe)) {
    Write-Host "Creating Python virtual environment and installing dependencies..."
    python -m venv (Join-Path $BackendDir ".venv")
    & $PythonExe -m pip install -r (Join-Path $BackendDir "requirements.txt")
}

Write-Host "Starting ClipForge AI on http://127.0.0.1:8000 ..."
Push-Location $BackendDir
try {
    & $PythonExe -m uvicorn main:app --host 127.0.0.1 --port 8000
} finally {
    Pop-Location
}
