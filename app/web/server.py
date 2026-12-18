'''Entry point: one FastAPI app serves the API, the pages and their assets.

There is no separate frontend service. The pages are static HTML, CSS and JavaScript in
`app/web/static/`, mounted by the same process that runs the agents, so the whole
product ships as one image and talks to Postgres through `DATABASE_URL`.
'''

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import (
    APP_TITLE,
    DATABASE_URL,
    EXECUTE_MODEL,
    GITHUB_URL,
    SERVER_HOST,
    SERVER_PORT,
    logger,
)
from app.web.api import API
from app.web.docs import documentation_html
from app.web.security import AUTH_SERVICE, optional_user
from backend.utils.chat_models import check_llm_connectivity
from backend.db import (
    close_async_pool,
    close_postgres_checkpointer,
    get_async_pool,
    get_postgres_checkpointer,
)

STATIC_ROOT = Path(__file__).resolve().parent / "static"

# Page name -> file. `/workspace` is the only one that needs a session.
PAGES = {
    "login": "login.html",
    "workspace": "workspace.html",
}
NO_CACHE = {"Cache-Control": "no-cache"}


class RevalidatedStatic(StaticFiles):
    """Static files that browsers must revalidate (Safari otherwise serves stale JS)."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


@asynccontextmanager
async def _lifespan(_: FastAPI):
    '''Open the database, verify the schema and probe the model service before taking requests.

    Doing this at startup rather than lazily means a misconfigured `DATABASE_URL`
    fails on boot with one clear error, instead of surfacing as a broken sign-in later.
    The model service is probed the same way but **not** fatally: a wrong base URL, a
    missing key or a model id the service does not serve then shows up as one line in
    the log rather than several layers inside the first user's run, while the service
    being briefly unreachable does not stop the app from serving its pages.

    Parameters:
    ---------
    _ (FastAPI): the app, which this hook does not need.

    Returns:
    ----------
    lifespan (async generator): yields once the pool is open and the schema applied.
    '''

    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is not set. Set it in .env or the container environment.")
    await get_async_pool()
    await AUTH_SERVICE.repo.ensure_schema()
    await get_postgres_checkpointer()
    await check_llm_connectivity(EXECUTE_MODEL)
    logger.info("%s ready on %s:%s", APP_TITLE, SERVER_HOST, SERVER_PORT)
    try:
        yield
    finally:
        await close_postgres_checkpointer()
        await close_async_pool()


def _page(name: str) -> FileResponse:
    # Pages are small and change with deploys; the assets they load are cached.
    return FileResponse(STATIC_ROOT / PAGES[name], headers=NO_CACHE)


def create_fastapi_app() -> FastAPI:
    application = FastAPI(title=APP_TITLE, lifespan=_lifespan, docs_url=None, redoc_url=None)
    application.include_router(API)

    @application.get("/", include_in_schema=False)
    async def root(request: Request) -> Response:
        user = await optional_user(request)
        return RedirectResponse("/workspace" if user else "/login", status_code=302)

    @application.get("/login", include_in_schema=False)
    async def login_page(request: Request) -> Response:
        if await optional_user(request):
            return RedirectResponse("/workspace", status_code=302)
        return _page("login")

    @application.get("/workspace", include_in_schema=False)
    async def workspace_page(request: Request) -> Response:
        if not await optional_user(request):
            return RedirectResponse("/login", status_code=302)
        return _page("workspace")

    @application.get("/documentation", include_in_schema=False)
    async def documentation_page() -> Response:
        return HTMLResponse(documentation_html(), headers=NO_CACHE)

    @application.get("/resources", include_in_schema=False)
    async def resources_redirect() -> Response:
        # The Resources page became part of the documentation; keep old links working.
        return RedirectResponse("/documentation#resources", status_code=301)

    @application.get("/github", include_in_schema=False)
    async def github_redirect() -> Response:
        return RedirectResponse(GITHUB_URL, status_code=302)

    @application.get("/health", include_in_schema=False)
    async def health() -> dict:
        return {"status": "ok"}

    application.mount("/static", RevalidatedStatic(directory=STATIC_ROOT), name="static")
    return application


def launch() -> None:
    uvicorn.run(create_fastapi_app(), host=SERVER_HOST, port=SERVER_PORT, log_level="info")


__all__ = ["create_fastapi_app", "launch"]
