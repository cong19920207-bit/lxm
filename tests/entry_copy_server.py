"""Scoped loopback server for the browser test. Do not start the application lifespan."""
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend import database
from backend.routers.app import router as app_router
from backend.routers.admin import entry_copy, operation_logs
from tests.entry_copy_fixture import prepare


async def main():
    os.environ["ADMIN_JWT_SECRET"] = secrets.token_hex(32)
    os.environ["MEMORY_RUNTIME_ENVIRONMENT_ID"] = ""
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        engine, sessions, tokens = await prepare(Path(tmp) / "ui.sqlite")
        database.async_session_maker = sessions
        app = FastAPI()
        app.include_router(app_router)
        app.include_router(entry_copy.router, prefix="/api/admin/entry-copy")
        app.include_router(operation_logs.router, prefix="/api/admin")
        app.mount("/admin", StaticFiles(directory="admin"))
        app.mount("/static", StaticFiles(directory="frontend/static"))
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        job = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if job.done():
                    await job
                    raise RuntimeError("test server startup failed")
                await asyncio.sleep(0.01)
            print(json.dumps({"port": port, "tokens": tokens}), flush=True)
            await job
        finally:
            await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
