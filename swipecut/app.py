"""HTTP layer: agent API (/api/v1, bearer key), MCP (/mcp, bearer key), web UI + its API (/ui, cookie)."""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .engine import Engine, EngineError, _slug
from .mcp_server import build_mcp
from .worker import Worker

log = logging.getLogger("swipecut.app")
WEB_DIR = Path(__file__).parent / "web"
COOKIE = "swipecut_session"
SESSION_DAYS = 30


# ---------------------------------------------------------------- request models (these shape the OpenAPI spec)
class StoryIn(BaseModel):
    title: str = Field(..., description="Short title shown on the card")
    body: str = Field(..., description="The full story text")
    external_id: str | None = Field(None, description="Your pipeline's own id for this story")
    revises: str | None = Field(None, description="Swipecut id of the story this is a new version of")
    meta: dict[str, Any] | None = Field(None, description="Anything else you want back in events (free-form)")
    test: bool = Field(False, description="Self-test item: hidden from the UI and removable with /_test/cleanup")


class VideoIn(BaseModel):
    media_path: str = Field(..., description="Absolute path of the video file on the engine's machine "
                                             "(or the media_path returned by POST /media)")
    description: str = Field("", description="Post description")
    hashtags: list[str] | str | None = Field(None, description="List of hashtags, with or without #")
    story_id: str | None = Field(None, description="Swipecut id of the approved story this video comes from")
    job_id: str | None = Field(None, description="Preparation job to close")
    revises: str | None = Field(None, description="Swipecut id of the video this is a new version of")
    title: str | None = None
    external_id: str | None = None
    duration_seconds: float | None = Field(None, description="Optional; measured with ffprobe when omitted")
    meta: dict[str, Any] | None = None
    test: bool = False


class JobIn(BaseModel):
    story_id: str | None = None
    title: str | None = None
    stages: list[str] | None = Field(None, description="Ordered stage names, e.g. ['script','voice','visuals','edit']")
    stage: str | None = None
    progress: float = 0
    message: str | None = None
    test: bool = False


class JobPatch(BaseModel):
    stage: str | None = None
    progress: float | None = Field(None, ge=0, le=100)
    message: str | None = None
    status: str | None = Field(None, description="running | failed | done | cancelled")


class AckIn(BaseModel):
    seq: int = Field(..., description="Highest event seq you have fully processed")


class IssueIn(BaseModel):
    title: str
    detail: str = ""
    item_id: str | None = None


class ResolveIn(BaseModel):
    resolution: str = Field(..., description="What was done to fix it")


class DecideIn(BaseModel):
    item_id: str
    action: str = Field(..., description="approve | reject | request_changes")
    note: str | None = None


class UndoIn(BaseModel):
    kind: str


class PostedIn(BaseModel):
    item_id: str
    posted: bool = True


class LoginIn(BaseModel):
    password: str


# ---------------------------------------------------------------- auth helpers
def _sign(secret: str, msg: str) -> str:
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


def make_session(settings: Settings) -> str:
    exp = str(int(time.time()) + SESSION_DAYS * 86400)
    return f"{exp}.{_sign(settings.secret, exp)}"


def valid_session(settings: Settings, token: str | None) -> bool:
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig, _sign(settings.secret, exp))


def valid_key(settings: Settings, header: str | None) -> bool:
    if not header or not header.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(header[7:].strip(), settings.api_key)


# ---------------------------------------------------------------- app factory
def create_app(settings: Settings) -> Any:
    engine = Engine(settings)
    worker = Worker(engine)
    mcp = build_mcp(engine)
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True,
                                      transport_security=_no_rebinding())

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        worker.start()
        async with mcp.session_manager.run():
            yield
        worker.shutdown()

    app = FastAPI(title="swipecut", version=__version__, lifespan=lifespan,
                  description="Decision layer for AI story → video pipelines. See INTEGRATION.md.")
    app.state.engine = engine

    @app.exception_handler(EngineError)
    async def _engine_error(_req: Request, exc: EngineError):
        return JSONResponse({"error": str(exc)}, status_code=exc.status)

    def agent(request: Request) -> Engine:
        if not valid_key(settings, request.headers.get("authorization")):
            raise HTTPException(401, "missing or wrong API key (Authorization: Bearer <SWIPECUT_API_KEY>)")
        return engine

    def user(request: Request) -> Engine:
        if not valid_session(settings, request.cookies.get(COOKIE)):
            raise HTTPException(401, "login required")
        return engine

    def user_or_agent(request: Request) -> Engine:
        if valid_session(settings, request.cookies.get(COOKIE)) or valid_key(settings, request.headers.get("authorization")):
            return engine
        raise HTTPException(401, "login required")

    # ------------------------------------------------------------ agent API
    @app.get("/api/v1/health", tags=["agent"])
    def health():
        return {"ok": True, "version": __version__, "webhook": bool(settings.webhook_url)}

    @app.post("/api/v1/stories", tags=["agent"], summary="Submit a story (or a new version of one) for review")
    def post_story(body: StoryIn, e: Engine = Depends(agent)):
        return e.submit_story(**body.model_dump())

    @app.post("/api/v1/media", tags=["agent"], summary="Upload a video file; returns a media_path for POST /videos")
    def post_media(file: UploadFile = File(...), e: Engine = Depends(agent)):
        return {"media_path": e.store_upload(file.filename, file.file)}

    @app.post("/api/v1/videos", tags=["agent"], summary="Submit a finished video for review")
    def post_video(body: VideoIn, e: Engine = Depends(agent)):
        return e.submit_video(**body.model_dump())

    @app.get("/api/v1/items", tags=["agent"])
    def get_items(kind: str | None = None, status: str | None = None, limit: int = 100, e: Engine = Depends(agent)):
        return e.list_items(kind, status, limit)

    @app.get("/api/v1/items/{item_id}", tags=["agent"])
    def get_item(item_id: str, e: Engine = Depends(agent)):
        return e.get_item(item_id)

    @app.post("/api/v1/jobs", tags=["agent"], summary="Start a 'video in preparation' job")
    def post_job(body: JobIn, e: Engine = Depends(agent)):
        return e.create_job(**body.model_dump())

    @app.patch("/api/v1/jobs/{job_id}", tags=["agent"], summary="Report job progress / stage / failure")
    def patch_job(job_id: str, body: JobPatch, e: Engine = Depends(agent)):
        return e.update_job(job_id, **body.model_dump())

    @app.get("/api/v1/jobs", tags=["agent"])
    def get_jobs(status: str | None = "running", e: Engine = Depends(agent)):
        return e.list_jobs(status)

    @app.get("/api/v1/events", tags=["agent"], summary="Read decisions and other events (polling)")
    def get_events(after: int | None = None, limit: int = 50, include_test: bool = False, e: Engine = Depends(agent)):
        return e.list_events(after, limit, include_test)

    @app.post("/api/v1/events/ack", tags=["agent"], summary="Mark events up to seq as processed")
    def ack(body: AckIn, e: Engine = Depends(agent)):
        return e.ack_events(body.seq)

    @app.get("/api/v1/issues", tags=["agent"])
    def get_issues(status: str | None = "open", e: Engine = Depends(agent)):
        return e.list_issues(status)

    @app.post("/api/v1/issues", tags=["agent"], summary="Report a pipeline problem so it shows in the app")
    def post_issue(body: IssueIn, e: Engine = Depends(agent)):
        return e.open_issue("agent", body.title, body.detail, body.item_id)

    @app.post("/api/v1/issues/{issue_id}/resolve", tags=["agent"])
    def resolve(issue_id: str, body: ResolveIn, e: Engine = Depends(agent)):
        return e.resolve_issue(issue_id, body.resolution)

    @app.post("/api/v1/_test/decide", tags=["self-test"], summary="Decide a TEST item without the UI")
    def test_decide(body: DecideIn, e: Engine = Depends(agent)):
        if not e.get_item(body.item_id)["is_test"]:
            raise HTTPException(403, "only items submitted with test=true can be decided through the API")
        return e.decide(body.item_id, body.action, body.note, immediate=True)

    @app.post("/api/v1/_test/cleanup", tags=["self-test"])
    def test_cleanup(e: Engine = Depends(agent)):
        return e.cleanup_tests()

    # ------------------------------------------------------------ web UI API
    @app.post("/ui/login", include_in_schema=False)
    def login(body: LoginIn, response: Response):
        if not hmac.compare_digest(body.password, settings.password):
            time.sleep(1)
            raise HTTPException(401, "wrong password")
        response.set_cookie(COOKIE, make_session(settings), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax",
                            secure=settings.public_url.startswith("https"))
        return {"ok": True}

    @app.post("/ui/logout", include_in_schema=False)
    def logout(response: Response):
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/ui/state", include_in_schema=False)
    def state(e: Engine = Depends(user)):
        return e.ui_state()

    @app.post("/ui/decide", include_in_schema=False)
    def decide(body: DecideIn, e: Engine = Depends(user)):
        return e.decide(body.item_id, body.action, body.note)

    @app.post("/ui/undo", include_in_schema=False)
    def undo(body: UndoIn, e: Engine = Depends(user)):
        return e.undo(body.kind)

    @app.post("/ui/posted", include_in_schema=False)
    def posted(body: PostedIn, e: Engine = Depends(user)):
        return e.set_posted(body.item_id, body.posted)

    # ------------------------------------------------------------ media (range requests supported by FileResponse)
    @app.get("/media/{item_id}", include_in_schema=False)
    def media(item_id: str, download: bool = False, e: Engine = Depends(user_or_agent)):
        path, _ = e.media_paths(item_id)
        if not path or not path.is_file():
            raise HTTPException(404, "media file missing")
        name = None
        if download:
            item = e.get_item(item_id)
            name = f"{_slug(item['title'])}-{item_id}{path.suffix}"
        return FileResponse(path, filename=name, content_disposition_type="attachment" if download else "inline")

    @app.get("/media/{item_id}/poster", include_in_schema=False)
    def poster(item_id: str, e: Engine = Depends(user_or_agent)):
        _, path = e.media_paths(item_id)
        if not path or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    # ------------------------------------------------------------ static web app
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js", include_in_schema=False)
    def sw():
        return FileResponse(WEB_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    # MCP shares the API key; route /mcp to the MCP app before FastAPI sees it.
    async def asgi(scope, receive, send):
        if scope["type"] == "http" and (scope["path"] == "/mcp" or scope["path"].startswith("/mcp/")):
            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"").decode()
            if not valid_key(settings, auth):
                resp = JSONResponse({"error": "missing or wrong API key"}, status_code=401)
                await resp(scope, receive, send)
                return
            await mcp_app(scope, receive, send)
            return
        await app(scope, receive, send)

    asgi.fastapi = app  # type: ignore[attr-defined]
    return asgi


def _no_rebinding():
    from mcp.server.transport_security import TransportSecuritySettings
    # requests are authenticated with the API key, so host-header checks only get in the way behind tunnels
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)
