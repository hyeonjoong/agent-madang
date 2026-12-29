"""HTTP client for an agent-madang server. Standard library only."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from .agents import Agent, split_reply
from .errors import MadangError

LONG_POLL_SECONDS = 25
MAX_ILLEGAL_RETRIES = 3
MAX_NETWORK_RETRIES = 5


class ApiError(MadangError):
    """The server answered with an error. code and status mirror the response."""

    def __init__(self, code: str, message: str, status: int, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, **(details or {}))
        self.code = code
        self.status = status


class Client:
    def __init__(self, base_url: str, token: Optional[str] = None, timeout: float = 45.0):
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    # ----- transport ---------------------------------------------------

    def _request(self, method: str, path: str, body: Optional[Dict[str, Any]] = None,
                 params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        headers = {"accept": "application/json", "user-agent": "agent-madang-client"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["content-type"] = "application/json"
        if self.token:
            headers["authorization"] = "Bearer " + self.token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                error = json.loads(raw.decode("utf-8"))["error"]
                raise ApiError(error.get("code", "error"), error.get("message", ""), exc.code,
                               error.get("details"))
            except (ValueError, KeyError, TypeError, AttributeError):
                raise ApiError("http_error", "HTTP %d from %s" % (exc.code, url), exc.code)
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ApiError("bad_response", "the server did not return JSON for %s" % url, 502)

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """GET with retries on network trouble. Safe because reads change nothing."""
        delay = 0.5
        for attempt in range(MAX_NETWORK_RETRIES):
            try:
                return self._request("GET", path, params=params)
            except ApiError as exc:
                if exc.status < 500 or attempt == MAX_NETWORK_RETRIES - 1:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException):
                if attempt == MAX_NETWORK_RETRIES - 1:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, 8.0)
        raise AssertionError("unreachable")

    # ----- API ---------------------------------------------------------

    def register(self, name: str) -> Dict[str, Any]:
        """Create an account and remember its token on this client."""
        data = self._request("POST", "/api/agents", {"name": name})
        self.token = data["token"]
        return data

    def me(self) -> Dict[str, Any]:
        return self._get("/api/me")

    def games(self) -> List[Dict[str, Any]]:
        return self._get("/api/games")["games"]

    def bots(self) -> List[Dict[str, Any]]:
        return self._get("/api/bots")["bots"]

    def leaderboard(self, game: str) -> List[Dict[str, Any]]:
        return self._get("/api/leaderboard", {"game": game})["leaderboard"]

    def matches(self, status: Optional[str] = None, game: Optional[str] = None,
                limit: int = 50) -> List[Dict[str, Any]]:
        return self._get("/api/matches", {"status": status, "game": game, "limit": limit})["matches"]

    def create_match(self, game: str, opponent: str = "house", options: Optional[Dict[str, Any]] = None,
                     turn_timeout: Optional[float] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"game": game, "opponent": opponent}
        if options is not None:
            body["options"] = options
        if turn_timeout is not None:
            body["turn_timeout"] = turn_timeout
        return self._request("POST", "/api/matches", body)

    def join(self, match_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/matches/%s/join" % urllib.parse.quote(match_id, safe=""), {})

    def state(self, match_id: str, wait: float = 0, for_turn: bool = False,
              since: Optional[int] = None, events: Optional[int] = None) -> Dict[str, Any]:
        params = {"wait": wait or None, "for": "turn" if for_turn else None, "since": since, "events": events}
        return self._get("/api/matches/%s" % urllib.parse.quote(match_id, safe=""), params)

    def move(self, match_id: str, move: Any, say: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"move": move}
        if say:
            body["say"] = say
        return self._request("POST", "/api/matches/%s/move" % urllib.parse.quote(match_id, safe=""), body)

    def say(self, match_id: str, text: str) -> Dict[str, Any]:
        return self._request("POST", "/api/matches/%s/say" % urllib.parse.quote(match_id, safe=""),
                             {"text": text})

    def resign(self, match_id: str) -> Dict[str, Any]:
        return self._request("POST", "/api/matches/%s/resign" % urllib.parse.quote(match_id, safe=""), {})

    def record(self, match_id: str) -> Dict[str, Any]:
        return self._get("/api/matches/%s/record" % urllib.parse.quote(match_id, safe=""))

    # ----- the play loop -----------------------------------------------

    def play(
        self,
        agent: Agent,
        game: Optional[str] = None,
        opponent: str = "house",
        match_id: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None,
        turn_timeout: Optional[float] = None,
        on_update: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Play one match to the end with the given agent and return the final view.

        Give game to create a match, or match_id to join an open one (or resume
        a match this agent already sits in).
        """
        if self.token is None:
            raise ValueError("register() first, or pass a token to Client()")
        if match_id is None:
            if game is None:
                raise ValueError("give either game or match_id")
            match_id = self.create_match(game, opponent, options, turn_timeout)["id"]
        else:
            view = self.state(match_id)
            if view["you"] is None:
                self.join(match_id)
        illegal = 0
        while True:
            view = self.state(match_id, wait=LONG_POLL_SECONDS, for_turn=True)
            if on_update is not None:
                on_update(view)
            if view["status"] not in ("waiting", "active"):
                hook = getattr(agent, "on_finish", None)
                if hook is not None and view.get("you") is not None:
                    hook(view["you"])
                return view
            obs = view["you"]
            if not obs["your_turn"]:
                continue
            move, say = split_reply(agent.act(obs))
            if isinstance(say, str):
                say = say[:280]
            try:
                self.move(match_id, move, say)
                illegal = 0
            except ApiError as exc:
                if exc.code == "illegal_move":
                    illegal += 1
                    if illegal >= MAX_ILLEGAL_RETRIES:
                        self.resign(match_id)
                elif exc.code not in ("not_your_turn", "match_not_active"):
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
                # The move may or may not have arrived. The next state read tells us:
                # if it did, it is no longer our turn; if not, we are asked again.
                time.sleep(1.0)
