"""Bridge package that exposes the backend FastAPI app from frontend/.

Running `uvicorn app.main:app --reload` from the frontend directory imports
this package first. We extend the package search path so Python can resolve the
real backend modules under ../backend/app.
"""

from __future__ import annotations

from pathlib import Path


_backend_app_dir = Path(__file__).resolve().parents[2] / "backend" / "app"
__path__ = [str(Path(__file__).resolve().parent)]

if _backend_app_dir.is_dir():
    __path__.append(str(_backend_app_dir))