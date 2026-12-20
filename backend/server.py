"""Compatibility entrypoint for `uvicorn backend.server:app --port 8000`."""
from .main import create_app

app = create_app()
