"""ASGI entry point loaded by Uvicorn."""

from strmsync.web.app import create_app

app = create_app()
