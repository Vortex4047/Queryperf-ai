import os
import tempfile
import time
from collections import defaultdict, deque
from pathlib import Path

# Keep temporary SQLite files writable on serverless platforms.
if not os.environ.get("TMPDIR"):
    os.environ["TMPDIR"] = tempfile.gettempdir()
if not os.environ.get("SQLITE_TMPDIR"):
    os.environ["SQLITE_TMPDIR"] = tempfile.gettempdir()

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from api.routes import (
    battle_arena, benchmark_distribution, cliff_detector_endpoint, dashboard,
    equivalence_test, health, history, index_overhead_endpoint,
    natural_language_copilot, optimize, router, schema_completions,
    transpile_sql, what_if_simulator,
)

BASE_DIR = Path(__file__).parent
app = FastAPI(title="QueryPerf AI", version="2.0.0")

allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
    max_age=600,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.include_router(router)

_requests: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def security_controls(request: Request, call_next):
    if request.method == "OPTIONS":
        return await call_next(request)
    if request.method not in {"GET", "POST"}:
        return JSONResponse({"detail": "Method not allowed."}, status_code=405)
    if request.method == "POST" and int(request.headers.get("content-length", "0") or 0) > 150_000:
        return JSONResponse({"detail": "Request body is too large."}, status_code=413)

    now, client = time.monotonic(), (request.client.host if request.client else "unknown")
    window = _requests[client]
    while window and window[0] < now - 60:
        window.popleft()
    if len(window) >= 60:
        return JSONResponse({"detail": "Too many requests. Please retry shortly."}, status_code=429)
    window.append(now)

    response = await call_next(request)
    response.headers.update({
        "Content-Security-Policy": (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "connect-src 'self'; "
            "img-src 'self' data:; "
            "font-src 'self' https://cdnjs.cloudflare.com https://fonts.gstatic.com; "
            "base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        ),
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Cache-Control": "no-store",
    })
    return response


