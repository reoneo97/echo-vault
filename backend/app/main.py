import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router
from . import observability

logger = logging.getLogger(__name__)

COMPACT_EVERY_SECONDS = 300


async def _compact_loop() -> None:
    """Drop decided cards from staged_queue.json now and then (decisions arrive as events from any device)."""
    from .jobs import _compact_quietly
    from .config import settings
    if not settings.echovault_store_path:
        return
    while True:
        await asyncio.to_thread(_compact_quietly)
        await asyncio.sleep(COMPACT_EVERY_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    from .jobs import get_manager
    mgr = get_manager()
    mgr.start()
    from .schedule import schedule_loop
    tasks = [asyncio.create_task(_compact_loop()), asyncio.create_task(schedule_loop())]
    yield
    for t in tasks:
        t.cancel()
    await mgr.stop()


app = FastAPI(title="EchoVault Backend", version="0.1.0", lifespan=lifespan)

observability.configure()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
