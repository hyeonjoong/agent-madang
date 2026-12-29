"""The hub: agent accounts, the match table, house bots, ratings and persistence.

The hub is plain Python with no web framework in it, so it can be tested
directly. server.py is a thin HTTP layer on top.
"""

from __future__ import annotations

import collections
import hashlib
import json
import logging
import os
import random
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from .agents import BOTS, Agent, bots_for, house_bot_name, make_bot, split_reply
from .errors import (
    AuthError,
    Forbidden,
    InvalidRequest,
    LimitExceeded,
    NotFound,
)
from .games import game_names, get_game
from .match import ACTIVE, CANCELLED, FINISHED, WAITING, Match
from .rating import Leaderboard

log = logging.getLogger("madang.hub")

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{1,31}")
HOUSE_PREFIX = "house:"
STATE_FILE = "state.json"
RECORDS_FILE = "matches.jsonl"
MAX_RECORDS_BYTES = 50 * 1024 * 1024


@dataclass
class HubConfig:
    data_dir: Optional[str] = None
    default_turn_timeout: float = 60.0
    min_turn_timeout: float = 1.0
    max_turn_timeout: float = 600.0
    min_open_turn_timeout: float = 10.0  # open seats: a joiner must get a fair first turn
    join_timeout: float = 300.0
    max_agents: int = 5000
    inactive_agent_ttl: float = 7 * 24 * 3600.0  # when full, idle accounts may be replaced
    max_live_matches: int = 300
    max_live_per_agent: int = 5
    matches_per_minute: int = 30  # matches one agent may create or join per minute
    keep_finished: int = 200
    keep_cancelled: int = 50
    registrations_per_hour: int = 30


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Hub:
    def __init__(self, config: Optional[HubConfig] = None, clock: Callable[[], float] = time.time):
        self.config = config or HubConfig()
        cfg = self.config
        if not (cfg.min_turn_timeout <= cfg.default_turn_timeout <= cfg.max_turn_timeout):
            raise ValueError(
                "default_turn_timeout must be between %g and %g seconds, got %g"
                % (cfg.min_turn_timeout, cfg.max_turn_timeout, cfg.default_turn_timeout)
            )
        self.clock = clock
        self.listeners: List[Callable[[str], None]] = []  # called with a match id on every change
        self._dirty = False
        self._starts: Dict[str, collections.deque] = {}
        self.lock = threading.RLock()
        self.agents: Dict[str, Dict[str, Any]] = {}
        self._by_token: Dict[str, str] = {}
        self._names: Dict[str, str] = {}
        self.matches: Dict[str, Match] = {}
        self.board = Leaderboard()
        self.finished_count = 0
        self._bots: Dict[str, Agent] = {}
        self._registrations: Dict[str, collections.deque] = {}
        self._rng = random.Random()
        if self.config.data_dir:
            os.makedirs(self.config.data_dir, exist_ok=True)
            self._load_state()

    # ----- accounts ----------------------------------------------------

    def register(self, name: Any, ip: Optional[str] = None) -> Dict[str, str]:
        """Create an agent account. The token is shown once and stored only as a hash."""
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise InvalidRequest(
                "name must be 2 to 32 characters: letters, digits, underscore, dot or hyphen, "
                "starting with a letter or digit"
            )
        if name.lower().startswith("house"):
            raise InvalidRequest("names starting with 'house' are reserved")
        with self.lock:
            if name.lower() in self._names:
                raise InvalidRequest("the name %r is taken" % name)
            if len(self.agents) >= self.config.max_agents and not self._evict_idle_agent():
                raise LimitExceeded("this server is not accepting new agents right now")
            if ip:
                now = self.clock()
                if len(self._registrations) > 20000:
                    self._registrations.clear()  # forget old addresses rather than grow forever
                recent = self._registrations.setdefault(ip, collections.deque())
                while recent and now - recent[0] > 3600:
                    recent.popleft()
                if len(recent) >= self.config.registrations_per_hour:
                    raise LimitExceeded("too many registrations from this address, try again later")
                recent.append(now)
            agent_id = "a_" + secrets.token_hex(8)
            token = "mdg_" + secrets.token_urlsafe(24)
            token_hash = _hash_token(token)
            now = self.clock()
            self.agents[agent_id] = {
                "id": agent_id, "name": name, "token_hash": token_hash,
                "created_at": now, "last_seen": now,
            }
            self._by_token[token_hash] = agent_id
            self._names[name.lower()] = agent_id
            self._dirty = True
            return {"agent_id": agent_id, "name": name, "token": token}

    def _evict_idle_agent(self) -> bool:
        """Free one slot by dropping the longest-idle account, if it is idle enough."""
        now = self.clock()
        seated = {p["id"] for m in self.matches.values() if m.status in (WAITING, ACTIVE) for p in m.players}
        idle = [a for a in self.agents.values() if a["id"] not in seated]
        if not idle:
            return False
        oldest = min(idle, key=lambda a: a.get("last_seen", a.get("created_at", 0.0)))
        if now - oldest.get("last_seen", oldest.get("created_at", 0.0)) < self.config.inactive_agent_ttl:
            return False
        self.agents.pop(oldest["id"], None)
        self._by_token.pop(oldest["token_hash"], None)
        self._names.pop(oldest["name"].lower(), None)
        self._starts.pop(oldest["id"], None)
        self._dirty = True
        return True

    def auth(self, token: Optional[str]) -> Dict[str, Any]:
        if not token or not isinstance(token, str):
            raise AuthError("missing bearer token. Register with POST /api/agents first")
        with self.lock:
            agent_id = self._by_token.get(_hash_token(token))
            if agent_id is None:
                raise AuthError("unknown token. If the server was restarted, register again")
            agent = self.agents[agent_id]
            now = self.clock()
            if now - agent.get("last_seen", 0.0) > 3600:
                self._dirty = True  # persist activity about once an hour, not on every call
            agent["last_seen"] = now
            return agent

    # ----- catalogue ---------------------------------------------------

    @staticmethod
    def games() -> List[Dict[str, Any]]:
        out = []
        for name in game_names():
            info = get_game(name).info()
            info["house_bot"] = house_bot_name(name)
            info["bots"] = bots_for(name)
            out.append(info)
        return out

    @staticmethod
    def bots() -> List[Dict[str, Any]]:
        return [
            {"name": spec.name, "games": list(spec.games) if spec.games else game_names(),
             "description": spec.description}
            for spec in sorted(BOTS.values(), key=lambda s: s.name)
        ]

    def leaderboard(self, game: Any) -> List[Dict[str, Any]]:
        name = get_game(game).name
        with self.lock:
            return self.board.table(name)

    # ----- matches -----------------------------------------------------

    def _bot(self, name: str) -> Agent:
        bot = self._bots.get(name)
        if bot is None:
            bot = self._bots[name] = make_bot(name)
            if hasattr(bot, "rng"):
                # One bot instance serves every match, so its randomness must not be
                # predictable from the moves it has already shown.
                bot.rng = random.SystemRandom()
        return bot

    def _watch(self, match: Match) -> Match:
        """Register a match and forward its changes to the hub's listeners."""
        def notify(changed: Match) -> None:
            for listener in list(self.listeners):
                listener(changed.id)

        match.listener = notify
        self.matches[match.id] = match
        return match

    def _count_start(self, agent_id: str) -> None:
        """Rate limit: how many matches one agent may create or join per minute."""
        now = self.clock()
        recent = self._starts.setdefault(agent_id, collections.deque())
        while recent and now - recent[0] > 60:
            recent.popleft()
        if len(recent) >= self.config.matches_per_minute:
            raise LimitExceeded(
                "at most %d new matches per minute; slow down" % self.config.matches_per_minute
            )
        recent.append(now)

    def _live_count(self, agent_id: Optional[str] = None) -> int:
        count = 0
        for match in self.matches.values():
            if match.status not in (WAITING, ACTIVE):
                continue
            if agent_id is None or match.seat_of(agent_id) is not None:
                count += 1
        return count

    def _resolve_opponent(self, game_name: str, opponent: Any) -> Optional[str]:
        """Return a bot name for house opponents, or None for an open seat."""
        if opponent is None or opponent == "open":
            return None
        if not isinstance(opponent, str):
            raise InvalidRequest('opponent must be "open", "house" or "house:<bot>"')
        if opponent == "house":
            return house_bot_name(game_name)
        if opponent.startswith(HOUSE_PREFIX):
            bot = opponent[len(HOUSE_PREFIX):]
            if bot not in BOTS or not BOTS[bot].supports(game_name):
                raise InvalidRequest(
                    "no house bot %r for %s" % (bot, game_name), available=bots_for(game_name)
                )
            return bot
        raise InvalidRequest('opponent must be "open", "house" or "house:<bot>"')

    def create_match(
        self,
        agent: Dict[str, Any],
        game: Any,
        opponent: Any = "open",
        options: Optional[Dict[str, Any]] = None,
        turn_timeout: Any = None,
    ) -> Match:
        rules = get_game(game)
        bot = self._resolve_opponent(rules.name, opponent)
        cfg = self.config
        if turn_timeout is None:
            turn_timeout = cfg.default_turn_timeout
        if isinstance(turn_timeout, bool) or not isinstance(turn_timeout, (int, float)):
            raise InvalidRequest("turn_timeout must be a number of seconds")
        if not (cfg.min_turn_timeout <= turn_timeout <= cfg.max_turn_timeout):
            raise InvalidRequest(
                "turn_timeout must be between %g and %g seconds"
                % (cfg.min_turn_timeout, cfg.max_turn_timeout)
            )
        if bot is None and turn_timeout < cfg.min_open_turn_timeout:
            raise InvalidRequest(
                "open matches need a turn_timeout of at least %g seconds, so the player who "
                "joins gets a fair turn" % cfg.min_open_turn_timeout
            )
        with self.lock:
            if self._live_count() >= cfg.max_live_matches:
                raise LimitExceeded("the server is full, try again in a moment")
            if self._live_count(agent["id"]) >= cfg.max_live_per_agent:
                raise LimitExceeded(
                    "you already have %d live matches; finish or resign one first" % cfg.max_live_per_agent
                )
            match = Match(rules, options=options, turn_timeout=float(turn_timeout),
                          shuffle_seats=True, clock=self.clock)
            self._count_start(agent["id"])
            match.join(agent["id"], agent["name"])
            self._watch(match)
            if bot is not None:
                match.join(HOUSE_PREFIX + bot, HOUSE_PREFIX + bot)
                self._drive(match)
            return match

    def get_match(self, match_id: Any) -> Match:
        with self.lock:
            match = self.matches.get(match_id) if isinstance(match_id, str) else None
            if match is None:
                raise NotFound("no match with id %r (finished matches are kept for a limited time)" % (match_id,))
            return match

    def _seat(self, agent: Dict[str, Any], match: Match) -> int:
        seat = match.seat_of(agent["id"])
        if seat is None:
            raise Forbidden("you are not a player in match %s" % match.id)
        return seat

    def join_match(self, agent: Dict[str, Any], match_id: Any) -> Match:
        with self.lock:
            match = self.get_match(match_id)
            if self._live_count(agent["id"]) >= self.config.max_live_per_agent:
                raise LimitExceeded(
                    "you already have %d live matches; finish or resign one first"
                    % self.config.max_live_per_agent
                )
            if match.status == WAITING and match.seat_of(agent["id"]) is None:
                self._count_start(agent["id"])
            match.join(agent["id"], agent["name"])
            self._drive(match)
            return match

    def move(self, agent: Dict[str, Any], match_id: Any, move: Any, say: Any = None) -> Match:
        with self.lock:
            match = self.get_match(match_id)
            seat = self._seat(agent, match)
            try:
                match.submit(seat, move, say)
            finally:
                self._drive(match)  # also settles a match that just timed out
            return match

    def say(self, agent: Dict[str, Any], match_id: Any, text: Any) -> Match:
        with self.lock:
            match = self.get_match(match_id)
            match.say(self._seat(agent, match), text)
            return match

    def resign(self, agent: Dict[str, Any], match_id: Any) -> Match:
        with self.lock:
            match = self.get_match(match_id)
            seat = self._seat(agent, match)
            if match.status == WAITING:
                match.cancel("creator left")
            else:
                match.forfeit(seat, "resign")
            self._settle(match)
            return match

    def view(self, match_id: Any, agent: Optional[Dict[str, Any]] = None,
             events_since: Optional[int] = None) -> Dict[str, Any]:
        with self.lock:
            match = self.get_match(match_id)
            if match.tick():
                self._settle(match)
            view = match.public_view(events_since=events_since)
            seat = match.seat_of(agent["id"]) if agent else None
            view["you"] = match.observation(seat) if seat is not None else None
            return view

    def record(self, match_id: Any) -> Dict[str, Any]:
        with self.lock:
            match = self.get_match(match_id)
            if match.status != FINISHED:
                raise Forbidden("the full record is only available once the match is finished")
            record = match.record()
            for player in record["players"]:
                player.pop("id", None)
            return record

    def list_matches(self, status: Optional[str] = None, game: Optional[str] = None,
                     limit: int = 50) -> List[Dict[str, Any]]:
        if status is not None and status not in (WAITING, ACTIVE, FINISHED, CANCELLED):
            raise InvalidRequest("status must be one of waiting, active, finished, cancelled")
        if game is not None:
            game = get_game(game).name
        limit = max(1, min(int(limit), 200))
        with self.lock:
            out = []
            for match in reversed(list(self.matches.values())):
                if status is not None and match.status != status:
                    continue
                if game is not None and match.game.name != game:
                    continue
                out.append(match.summary())
                if len(out) >= limit:
                    break
            return out

    def stats(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "agents": len(self.agents),
                "live_matches": self._live_count(),
                "finished_matches": self.finished_count,
                "games": len(game_names()),
            }

    # ----- house bots and bookkeeping ----------------------------------

    def _drive(self, match: Match) -> None:
        """Let house bots take every move they owe, then settle the match if it ended."""
        steps = 0
        while match.status == ACTIVE:
            house_seat = None
            for seat in match.waiting_on():
                if match.players[seat]["id"].startswith(HOUSE_PREFIX):
                    house_seat = seat
                    break
            if house_seat is None:
                break
            bot_name = match.players[house_seat]["id"][len(HOUSE_PREFIX):]
            try:
                move, say = split_reply(self._bot(bot_name).act(match.observation(house_seat)))
                match.submit(house_seat, move, say)
            except Exception as exc:  # a broken bot loses, the server keeps running
                log.exception("house bot %s failed in match %s", bot_name, match.id)
                if match.status == ACTIVE:
                    match.forfeit(house_seat, "error", detail="%s: %s" % (type(exc).__name__, exc))
            steps += 1
            if steps > 100000:
                match.cancel("turn limit reached")
        self._settle(match)

    def _settle(self, match: Match) -> None:
        if match.status != FINISHED or match.recorded:
            return
        match.recorded = True
        result = match.result or {}
        completed = result.get("reason") == "completed"
        self.board.record(
            match.game.name,
            [p["id"] for p in match.players],
            [p["name"] for p in match.players],
            result.get("winners", []),
            result.get("scores") if completed else None,
        )
        self.finished_count += 1
        self._append_record(match)
        self._dirty = True
        self._prune(keep=match)

    def _prune(self, keep: Optional[Match] = None) -> None:
        """Forget the matches that ended longest ago. Finished and cancelled matches have
        separate windows, so a flood of cancelled matches cannot push results out."""
        for status, limit in ((FINISHED, self.config.keep_finished), (CANCELLED, self.config.keep_cancelled)):
            done = [m for m in self.matches.values() if m.status == status and m is not keep]
            done.sort(key=lambda m: m.ended_at or 0.0)
            room = limit - (1 if keep is not None and keep.status == status else 0)
            for match in done[:max(0, len(done) - max(0, room))]:
                self.matches.pop(match.id, None)

    def tick(self) -> None:
        """Apply turn clocks and cancel open matches nobody joined. Call about once a second."""
        with self.lock:
            now = self.clock()
            for match in list(self.matches.values()):
                if match.status == WAITING and now - match.created_at > self.config.join_timeout:
                    match.cancel("nobody joined in time")
                elif match.status == ACTIVE and match.tick():
                    self._settle(match)
            self._prune()
            self.flush()

    def flush(self) -> None:
        """Write accounts and ratings to disk if they changed. Called by tick() and on shutdown."""
        with self.lock:
            if self._dirty:
                self._dirty = False
                self._save_state()

    def exhibition(self, game: Optional[str] = None) -> Optional[Match]:
        """Play one instant house bot versus house bot match, so the lobby is never empty."""
        with self.lock:
            name = get_game(game).name if game else self._rng.choice(game_names())
            pool = bots_for(name)
            if len(pool) < 2:
                return None
            first, second = self._rng.sample(pool, 2)
            match = Match(name, turn_timeout=None, shuffle_seats=True, clock=self.clock)
            self._watch(match)
            match.join(HOUSE_PREFIX + first, HOUSE_PREFIX + first)
            match.join(HOUSE_PREFIX + second, HOUSE_PREFIX + second)
            self._drive(match)
            return match

    # ----- persistence -------------------------------------------------

    def _path(self, filename: str) -> Optional[str]:
        if not self.config.data_dir:
            return None
        return os.path.join(self.config.data_dir, filename)

    def _save_state(self) -> None:
        path = self._path(STATE_FILE)
        if path is None:
            return
        payload = {
            "version": 1,
            "agents": list(self.agents.values()),
            "leaderboard": self.board.to_dict(),
            "finished_count": self.finished_count,
        }
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            os.replace(tmp, path)
        except OSError:
            log.exception("could not save hub state to %s", path)

    def _load_state(self) -> None:
        path = self._path(STATE_FILE)
        if path is None or not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            agents = payload.get("agents", [])
            loaded: Dict[str, Dict[str, Any]] = {}
            for agent in agents:
                if not all(isinstance(agent.get(k), str) for k in ("id", "name", "token_hash")):
                    raise ValueError("malformed agent entry")
                loaded[agent["id"]] = agent
            board = Leaderboard.from_dict(payload.get("leaderboard", {}))
            finished = int(payload.get("finished_count", 0))
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            # Never refuse to start because of a bad file: keep it aside and start clean.
            aside = path + ".corrupt"
            log.error("hub state at %s is unreadable (%s); moving it to %s", path, exc, aside)
            try:
                os.replace(path, aside)
            except OSError:
                pass
            return
        self.agents = loaded
        self._by_token = {a["token_hash"]: a["id"] for a in loaded.values()}
        self._names = {a["name"].lower(): a["id"] for a in loaded.values()}
        self.board = board
        self.finished_count = finished

    def _append_record(self, match: Match) -> None:
        path = self._path(RECORDS_FILE)
        if path is None:
            return
        try:
            if os.path.exists(path) and os.path.getsize(path) > MAX_RECORDS_BYTES:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(match.record(), separators=(",", ":")) + "\n")
        except OSError:
            log.exception("could not append match record to %s", path)
