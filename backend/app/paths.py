"""Where the backend keeps its own files (request/feedback logs, job history) — not the vault."""
from pathlib import Path

from .config import settings


def data_dir() -> Path:
    path = Path(settings.echovault_data_dir) if settings.echovault_data_dir else Path(__file__).parent.parent / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path
