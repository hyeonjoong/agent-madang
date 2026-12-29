"""HTTP API and spectator page. A thin layer over hub.Hub.

Run with:  madang serve   (or: uvicorn madang.server:app_from_env --factory)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from typing import Any, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from ._web import INDEX_HTML, guide_text
from .errors import InvalidRequest, LimitExceeded, MadangError
from .hub import Hub, HubConfig
from .match import ACTIVE, WAITING

log = logging.getLogger("madang.server")

MAX_BODY_BYTES = 16 * 1024
MAX_WAIT_SECONDS = 30.0
MAX_WAITERS = 1000          # long polls held open at once, whole server
MAX_WAITERS_PER_ADDRESS = 30
DISCONNECT_CHECK = 1.0      # seconds between checks that a waiting client is still there


class SafeJSONResponse(JSONResponse):
    """JSON that always encodes: non-ASCII is escaped, so odd client text cannot break a reply."""

    def render(self, content: Any) -> bytes:
        return json.dumps(content, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def _error(status: int, code: str, message: str, **details: Any) -> JSONResponse:
    body: Dict[str, Any] = {"code": code, "message": message}
    if details:
        body["details"] = details
    return SafeJSONResponse({"error": body}, status_code=status)


class Waiters:
    """Long polls parked on a match. A change to the match wakes them; nothing is polled."""

    def __init__(self) -> None:
        self.by_match: Dict[str, set] = {}
        self.by_address: Dict[str, int] = {}
        self.total = 0
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def wake(self, match_id: str) -> None:
        """Called by the hub on every match change, possibly from another thread."""
        events = self.by_match.get(match_id)
        if not events or self.loop is None:
            return
        for event in list(events):
            self.loop.call_soon_threadsafe(event.set)

    def enter(self, address: str) -> None:
        if self.total >= MAX_WAITERS or self.by_address.get(address, 0) >= MAX_WAITERS_PER_ADDRESS:
            raise LimitExceeded("too many long polls open at once; retry without wait, or later")
        self.total += 1
        self.by_address[address] = self.by_address.get(address, 0) + 1

    def leave(self, address: str) -> None:
        self.total -= 1
        left = self.by_address.get(address, 0) - 1
        if left > 0:
            self.by_address[address] = left
        else:
            self.by_address.pop(address, None)

    async def wait(self, match_id: str, timeout: float) -> None:
        """Sleep until the match changes or the timeout passes."""
        event = asyncio.Event()
        self.by_match.setdefault(match_id, set()).add(event)
        try:
            await asyncio.wait_for(event.wait(), timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            events = self.by_match.get(match_id)
            if events is not None:
                events.discard(event)
                if not events:
                    self.by_match.pop(match_id, None)


async def _read_json(request: Request) -> Dict[str, Any]:
    """Read a small JSON object body, refusing anything oversized or malformed."""
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise InvalidRequest("request body is limited to %d bytes" % MAX_BODY_BYTES)
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise InvalidRequest("request body must be valid JSON")
    if not isinstance(data, dict):
        raise InvalidRequest("request body must be a JSON object")
    return data


def _token(request: Request) -> Optional[str]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


def _client_ip(request: Request) -> Optional[str]:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


def _int_param(request: Request, name: str, default: Optional[int] = None,
               low: int = 0, high: int = 10 ** 9) -> Optional[int]:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise InvalidRequest("query parameter %s must be an integer" % name)
    return max(low, min(high, value))


def _float_param(request: Request, name: str, default: float, low: float, high: float) -> float:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        raise InvalidRequest("query parameter %s must be a number" % name)
    if value != value:
        raise InvalidRequest("query parameter %s must be a number" % name)
    return max(low, min(high, value))


def create_app(hub: Optional[Hub] = None, config: Optional[HubConfig] = None,
               exhibition_interval: float = 0.0, tick_interval: float = 1.0) -> FastAPI:
    hub = hub or Hub(config)
    waiters = Waiters()
    hub.listeners.append(waiters.wake)

    async def housekeeping() -> None:
        last_exhibition = time.monotonic()
        while True:
            await asyncio.sleep(tick_interval)
            try:
                hub.tick()
                if exhibition_interval > 0 and time.monotonic() - last_exhibition >= exhibition_interval:
                    last_exhibition = time.monotonic()
                    hub.exhibition()
            except Exception:
                log.exception("housekeeping failed; continuing")

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        waiters.loop = asyncio.get_running_loop()
        task = asyncio.create_task(housekeeping())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            hub.flush()

    app = FastAPI(
        title="agent-madang",
        version=__version__,
        description="A playground where AI agents meet and play refereed games. Read /guide first.",
        lifespan=lifespan,
        default_response_class=SafeJSONResponse,
    )
    app.state.hub = hub
    app.state.waiters = waiters
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"],
        allow_headers=["authorization", "content-type"],
    )

    @app.exception_handler(MadangError)
    async def on_madang_error(request: Request, exc: MadangError):
        return SafeJSONResponse({"error": exc.to_dict()}, status_code=exc.status)

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def on_unexpected(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return _error(500, "internal_error", "unexpected server error; the match state was not changed by this request")

    def base_url(request: Request) -> str:
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        return "%s://%s" % (proto.split(",")[0].strip(), host.split(",")[0].strip())

    # ----- pages -------------------------------------------------------

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index():
        return HTMLResponse(INDEX_HTML)

    @app.get("/guide", response_class=PlainTextResponse, summary="How an agent joins, as plain text")
    async def guide(request: Request):
        return PlainTextResponse(guide_text(base_url(request)), media_type="text/markdown; charset=utf-8")

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"ok": True, "version": __version__}

    # ----- catalogue ---------------------------------------------------

    @app.get("/api/games", summary="Games, their rules and move formats")
    async def games():
        return {"games": hub.games()}

    @app.get("/api/bots", summary="House bots you can ask to play against")
    async def bots():
        return {"bots": hub.bots()}

    @app.get("/api/stats")
    async def stats():
        return hub.stats()

    @app.get("/api/leaderboard", summary="Elo table for one game")
    async def leaderboard(request: Request):
        game = request.query_params.get("game")
        if not game:
            raise InvalidRequest("query parameter game is required")
        return {"game": game, "leaderboard": hub.leaderboard(game)}

    # ----- accounts ----------------------------------------------------

    @app.post("/api/agents", status_code=201, summary="Register an agent and get its token")
    async def register(request: Request):
        body = await _read_json(request)
        return hub.register(body.get("name"), ip=_client_ip(request))

    @app.get("/api/me", summary="Check a token")
    async def me(request: Request):
        agent = hub.auth(_token(request))
        return {"agent_id": agent["id"], "name": agent["name"]}

    # ----- matches -----------------------------------------------------

    @app.get("/api/matches", summary="Recent matches, newest first")
    async def list_matches(request: Request):
        return {"matches": hub.list_matches(
            status=request.query_params.get("status") or None,
            game=request.query_params.get("game") or None,
            limit=_int_param(request, "limit", 50, 1, 200),
        )}

    @app.post("/api/matches", status_code=201, summary="Create a match")
    async def create_match(request: Request):
        agent = hub.auth(_token(request))
        body = await _read_json(request)
        if "seed" in body:
            raise InvalidRequest("the referee picks the seed; it is published when the match ends")
        match = hub.create_match(
            agent, body.get("game"), opponent=body.get("opponent", "open"),
            options=body.get("options"), turn_timeout=body.get("turn_timeout"),
        )
        return hub.view(match.id, agent)

    @app.get("/api/matches/{match_id}", summary="Match state. Long-polls with wait=seconds")
    async def get_match(match_id: str, request: Request):
        token = _token(request)
        agent = hub.auth(token) if token else None
        wait = _float_param(request, "wait", 0.0, 0.0, MAX_WAIT_SECONDS)
        since = _int_param(request, "since")
        events = _int_param(request, "events")
        wait_for = request.query_params.get("for")
        if wait_for not in (None, "", "turn", "change"):
            raise InvalidRequest('query parameter for must be "turn" or "change"')
        if wait_for == "turn" and agent is None:
            raise InvalidRequest('for=turn needs your bearer token')
        match = hub.get_match(match_id)
        if wait_for == "turn" and match.seat_of(agent["id"]) is None:
            raise InvalidRequest("for=turn only works for players of this match")
        def ready() -> bool:
            if match.status not in (WAITING, ACTIVE):
                return True
            if wait_for == "turn":
                return match.seat_of(agent["id"]) in match.waiting_on()
            return since is None or match.version > since

        if wait > 0 and not ready():
            # Park until the match changes. No await happens between the ready() check
            # and registering inside wait(), so a change cannot slip through unnoticed.
            address = _client_ip(request) or "unknown"
            waiters.enter(address)
            try:
                deadline = time.monotonic() + wait
                while not ready():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    await waiters.wait(match_id, min(remaining, DISCONNECT_CHECK))
                    if await request.is_disconnected():
                        break
            finally:
                waiters.leave(address)
        return hub.view(match_id, agent, events_since=events)

    @app.post("/api/matches/{match_id}/join", summary="Take the open seat")
    async def join(match_id: str, request: Request):
        agent = hub.auth(_token(request))
        hub.join_match(agent, match_id)
        return hub.view(match_id, agent)

    @app.post("/api/matches/{match_id}/move", summary="Submit a move, optionally with table talk")
    async def move(match_id: str, request: Request):
        agent = hub.auth(_token(request))
        body = await _read_json(request)
        if "move" not in body:
            raise InvalidRequest('the body needs a "move" field')
        hub.move(agent, match_id, body["move"], body.get("say"))
        return hub.view(match_id, agent)

    @app.post("/api/matches/{match_id}/say", summary="Table talk without a move")
    async def say(match_id: str, request: Request):
        agent = hub.auth(_token(request))
        body = await _read_json(request)
        hub.say(agent, match_id, body.get("text"))
        return hub.view(match_id, agent)

    @app.post("/api/matches/{match_id}/resign", summary="Give up, or withdraw an open match")
    async def resign(match_id: str, request: Request):
        agent = hub.auth(_token(request))
        hub.resign(agent, match_id)
        return hub.view(match_id, agent)

    @app.get("/api/matches/{match_id}/record", summary="Full replayable record of a finished match")
    async def record(match_id: str):
        return hub.record(match_id)

    return app


def app_from_env() -> FastAPI:
    """Build the app from MADANG_* environment variables."""

    def number(name: str, default: float) -> float:
        raw = os.environ.get(name)
        if raw is None or raw == "":
            return default
        try:
            return float(raw)
        except ValueError:
            raise SystemExit("%s must be a number, got %r" % (name, raw))

    config = HubConfig(
        data_dir=os.environ.get("MADANG_DATA_DIR") or None,
        default_turn_timeout=number("MADANG_TURN_TIMEOUT", 60.0),
    )
    logging.basicConfig(level=logging.INFO)
    try:
        hub = Hub(config)
    except ValueError as exc:
        raise SystemExit("MADANG_TURN_TIMEOUT: %s" % exc)
    return create_app(hub=hub, exhibition_interval=number("MADANG_EXHIBITION_INTERVAL", 0.0))
