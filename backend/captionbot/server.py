"""HTTP + WebSocket server for the desktop app.

REST is used for one-shot reads and writes; the WebSocket pushes subtitles,
audio level, status and settings to the settings window and the overlay.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .audio import AudioDeviceError, list_devices
from .languages import catalogue
from .pipeline import CaptionPipeline
from .settings import Settings, SettingsStore

log = logging.getLogger(__name__)


class Broadcaster:
    """Fan-out of pipeline events (from worker threads) to WebSocket clients."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[dict[str, Any]] | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._queue = asyncio.Queue(maxsize=1024)

    def emit(self, message: dict[str, Any]) -> None:
        loop, queue = self._loop, self._queue
        if loop is None or queue is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(queue.put_nowait, message)
        except (RuntimeError, asyncio.QueueFull):
            pass

    async def consume(self) -> None:
        assert self._queue is not None
        while True:
            message = await self._queue.get()
            for client in list(self._clients):
                try:
                    await client.send_json(message)
                except Exception:
                    self._clients.discard(client)

    def register(self, client: WebSocket) -> None:
        self._clients.add(client)

    def unregister(self, client: WebSocket) -> None:
        self._clients.discard(client)

    @property
    def client_count(self) -> int:
        return len(self._clients)


def create_app(
    settings_path: str | Path | None = None,
    *,
    auto_start: bool = False,
    pipeline: CaptionPipeline | None = None,
) -> FastAPI:
    store = SettingsStore(settings_path)
    settings: Settings = store.load()
    broadcaster = Broadcaster()
    pipe = pipeline or CaptionPipeline(settings, broadcaster.emit)
    consumer: asyncio.Task[None] | None = None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        nonlocal consumer
        broadcaster.bind(asyncio.get_running_loop())
        consumer = asyncio.create_task(broadcaster.consume())
        if auto_start:
            try:
                await asyncio.to_thread(pipe.start)
            except Exception:
                log.exception("auto start failed")
        try:
            yield
        finally:
            if consumer is not None:
                consumer.cancel()
            await asyncio.to_thread(pipe.close)

    app = FastAPI(title="CaptionBot backend", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.store = store
    app.state.broadcaster = broadcaster
    app.state.pipeline = pipe

    def snapshot() -> dict[str, Any]:
        try:
            devices: Any = list_devices()
        except AudioDeviceError as exc:
            devices = {"error": str(exc), "loopback": []}
        except Exception as exc:  # audio stack unavailable (not Windows, no device)
            devices = {"error": str(exc), "loopback": []}
        return {
            "type": "hello",
            "version": __version__,
            "status": pipe.status(),
            "settings": pipe.settings.model_dump(),
            "languages": catalogue(),
            "devices": devices,
        }

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "clients": broadcaster.client_count}

    @app.get("/api/devices")
    def devices() -> dict[str, Any]:
        try:
            return list_devices()
        except AudioDeviceError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"Audio devices unavailable: {exc}") from exc

    @app.get("/api/languages")
    def languages() -> list[dict[str, str]]:
        return catalogue()

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return pipe.settings.model_dump()

    @app.put("/api/settings")
    def put_settings(patch: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            new = pipe.update_settings(patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        store.save(new)
        return new.model_dump()

    @app.get("/api/status")
    def get_status() -> dict[str, Any]:
        return pipe.status()

    @app.post("/api/capture/start")
    async def start_capture() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(pipe.start)
        except Exception as exc:
            log.exception("start failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/capture/stop")
    async def stop_capture() -> dict[str, Any]:
        try:
            return await asyncio.to_thread(pipe.stop)
        except Exception as exc:
            log.exception("stop failed")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/subtitles/clear")
    def clear_subtitles() -> dict[str, bool]:
        pipe.clear()
        return {"cleared": True}

    async def handle_command(message: dict[str, Any]) -> dict[str, Any]:
        kind = str(message.get("type") or "").lower()
        if kind == "start":
            return {"type": "status", "status": await asyncio.to_thread(pipe.start)}
        if kind == "stop":
            return {"type": "status", "status": await asyncio.to_thread(pipe.stop)}
        if kind == "get_snapshot":
            return snapshot()
        if kind in ("update_settings", "update_settings_partial"):
            patch = message.get("settings")
            if not isinstance(patch, dict):
                raise ValueError("settings must be an object")
            try:
                new = pipe.update_settings(patch)
            except ValueError as exc:
                raise ValueError(str(exc)) from exc
            store.save(new)
            return {"type": "settings", "settings": new.model_dump()}
        if kind == "clear":
            pipe.clear()
            return {"type": "cleared"}
        if kind == "ping":
            return {"type": "pong"}
        raise ValueError(f"unknown message type: {kind}")

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        broadcaster.register(websocket)
        await websocket.send_json(snapshot())
        try:
            while True:
                try:
                    message = await websocket.receive_json()
                except Exception:
                    break
                if not isinstance(message, dict):
                    continue
                try:
                    reply = await handle_command(message)
                except ValueError as exc:
                    await websocket.send_json({"type": "error", "scope": "command", "message": str(exc), "fatal": False})
                    continue
                except Exception as exc:
                    log.exception("command failed")
                    await websocket.send_json({"type": "error", "scope": "command", "message": str(exc), "fatal": False})
                    continue
                await websocket.send_json(reply)
        except WebSocketDisconnect:
            pass
        except Exception:
            log.debug("websocket closed", exc_info=True)
        finally:
            broadcaster.unregister(websocket)

    @app.get("/")
    def root(request: Request) -> dict[str, Any]:
        return {"name": "CaptionBot backend", "version": __version__, "docs": str(request.url_for("swagger_ui_html"))}

    return app
