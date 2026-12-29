"""The referee.

A Match owns one game between players: the seats, the state, moves that are
committed but not yet revealed, the clock and an append-only event log. Agents
never touch the state directly. They get observations and submit moves, and the
referee decides what is legal.
"""

from __future__ import annotations

import copy
import random
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from .errors import (
    Forbidden,
    InvalidRequest,
    LimitExceeded,
    MatchFull,
    MatchNotActive,
    NotYourTurn,
)
from .games import get_game

MAX_SAY_LENGTH = 280
MAX_LEGAL_MOVES_LISTED = 128
CHAT_TAIL = 20
MAX_SAYS_PER_SEAT = 60

WAITING = "waiting"
ACTIVE = "active"
FINISHED = "finished"
CANCELLED = "cancelled"


def clean_say(text: Any) -> Optional[str]:
    """Validate table talk. Returns None for empty input."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise InvalidRequest("say must be a string")
    text = "".join(ch if ch.isprintable() else " " for ch in text).strip()
    if not text:
        return None
    if len(text) > MAX_SAY_LENGTH:
        raise InvalidRequest("say is limited to %d characters" % MAX_SAY_LENGTH)
    return text


class Match:
    def __init__(
        self,
        game,
        options: Optional[Dict[str, Any]] = None,
        seed: Optional[int] = None,
        match_id: Optional[str] = None,
        turn_timeout: Optional[float] = None,
        shuffle_seats: bool = False,
        clock: Callable[[], float] = time.time,
    ):
        self.game = get_game(game)
        self.options = self.game.resolve_options(options)
        if seed is None:
            seed = random.SystemRandom().randrange(2 ** 31)
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise InvalidRequest("seed must be an integer")
        self.seed = seed
        self.id = match_id or uuid.uuid4().hex[:12]
        self.turn_timeout = turn_timeout
        self.shuffle_seats = shuffle_seats
        self.clock = clock
        # Deadlines run on a monotonic timer so a wall-clock step cannot end matches.
        # A custom clock (tests) drives both.
        self.timer = time.monotonic if clock is time.time else clock
        self.created_at = clock()
        self.ended_at: Optional[float] = None
        self.listener: Optional[Callable[["Match"], None]] = None
        self.players: List[Dict[str, str]] = []
        self.status = WAITING
        self.state: Optional[Dict[str, Any]] = None
        self.pending: Dict[int, Any] = {}
        self.deadline: Optional[float] = None
        self.result: Optional[Dict[str, Any]] = None
        self.events: List[Dict[str, Any]] = []
        self.recorded = False
        self.lock = threading.RLock()
        self._emit("created", game=self.game.name, options=self.options)

    # ----- event log ---------------------------------------------------

    def _emit(self, kind: str, **data: Any) -> None:
        event = {"seq": len(self.events), "t": round(self.clock(), 3), "type": kind}
        event.update(copy.deepcopy(data))
        self.events.append(event)
        if self.listener is not None:
            try:
                self.listener(self)
            except Exception:  # a broken listener must never break the match
                pass

    @property
    def version(self) -> int:
        """Grows by one with every event. Use it to detect changes."""
        return len(self.events)

    # ----- seating -----------------------------------------------------

    def join(self, player_id: str, name: str) -> None:
        with self.lock:
            if self.status != WAITING:
                raise MatchFull("match %s is not open for joining" % self.id)
            if any(p["id"] == player_id for p in self.players):
                raise Forbidden("you are already seated in this match")
            self.players.append({"id": player_id, "name": name})
            self._emit("joined", name=name)
            if len(self.players) == self.game.players:
                self._start()

    def _start(self) -> None:
        rng = random.Random(self.seed)
        if self.shuffle_seats:
            rng.shuffle(self.players)
        self.state = self.game.new_state(self.options, rng)
        self.status = ACTIVE
        self._emit("started", players=[p["name"] for p in self.players])
        self._arm_deadline()
        if self.game.is_over(self.state):  # a game that is over at birth
            self._finish("completed")

    def seat_of(self, player_id: str) -> Optional[int]:
        for seat, player in enumerate(self.players):
            if player["id"] == player_id:
                return seat
        return None

    # ----- clock -------------------------------------------------------

    def _arm_deadline(self) -> None:
        self.deadline = None if self.turn_timeout is None else self.timer() + self.turn_timeout

    def tick(self, now: Optional[float] = None) -> bool:
        """Apply the turn clock. Returns True when the match just ended on time."""
        with self.lock:
            if self.status != ACTIVE or self.deadline is None:
                return False
            if (self.timer() if now is None else now) <= self.deadline:
                return False
            late = self.waiting_on()
            self._finish("timeout", losers=late)
            return True

    # ----- play --------------------------------------------------------

    def waiting_on(self) -> List[int]:
        """Seats that still owe a move this turn."""
        if self.status != ACTIVE:
            return []
        return [seat for seat in self.game.to_move(self.state) if seat not in self.pending]

    def submit(self, seat: int, move: Any, say: Any = None) -> None:
        with self.lock:
            self.tick()
            if self.status != ACTIVE:
                raise MatchNotActive("match %s is %s" % (self.id, self.status))
            if seat not in self.game.to_move(self.state):
                raise NotYourTurn("it is not seat %d's turn" % seat)
            if seat in self.pending:
                raise NotYourTurn("seat %d already moved this turn; waiting for the other side" % seat)
            canon = self.game.normalize(self.state, seat, move)
            text = clean_say(say)
            if text and self._may_say(seat):
                self._emit("say", seat=seat, text=text)
            self.pending[seat] = canon
            if len(self.pending) < len(self.game.to_move(self.state)):
                # Simultaneous turn: the move stays sealed until everyone is in.
                self._emit("committed", seat=seat)
                return
            moves, self.pending = self.pending, {}
            self.state = self.game.step(self.state, moves)
            self._emit("turn", moves={str(s): m for s, m in sorted(moves.items())})
            if self.game.is_over(self.state):
                self._finish("completed")
            else:
                self._arm_deadline()

    def say(self, seat: int, text: Any) -> None:
        """Table talk without a move."""
        with self.lock:
            if self.status != ACTIVE:
                raise MatchNotActive("match %s is %s" % (self.id, self.status))
            cleaned = clean_say(text)
            if cleaned:
                if not self._may_say(seat):
                    raise LimitExceeded("table talk is limited to %d messages per player per match"
                                        % MAX_SAYS_PER_SEAT)
                self._emit("say", seat=seat, text=cleaned)

    def _may_say(self, seat: int) -> bool:
        """Cap table talk so one player cannot grow the event log without bound."""
        said = sum(1 for e in self.events if e["type"] == "say" and e["seat"] == seat)
        return said < MAX_SAYS_PER_SEAT

    def forfeit(self, seat: int, reason: str = "resign", detail: Optional[str] = None) -> None:
        with self.lock:
            if self.status != ACTIVE:
                raise MatchNotActive("match %s is %s" % (self.id, self.status))
            self._finish(reason, losers=[seat], detail=detail)

    def cancel(self, reason: str = "cancelled") -> None:
        with self.lock:
            if self.status in (FINISHED, CANCELLED):
                return
            self.status = CANCELLED
            self.deadline = None
            self.pending = {}
            self.ended_at = self.clock()
            self._emit("cancelled", reason=reason)

    def _finish(self, reason: str, losers: Optional[List[int]] = None, detail: Optional[str] = None) -> None:
        seats = list(range(len(self.players)))
        scores = self.game.scores(self.state)
        if reason == "completed":
            best = max(scores)
            winners = [] if all(s == best for s in scores) else [i for i in seats if scores[i] == best]
            forfeit: List[int] = []
        else:
            forfeit = sorted(losers or [])
            winners = [i for i in seats if i not in forfeit]
            if len(winners) == len(seats):
                winners = []
        self.result = {"reason": reason, "winners": winners, "scores": scores, "forfeit": forfeit}
        if detail:
            self.result["detail"] = str(detail)[:500]
        self.status = FINISHED
        self.deadline = None
        self.pending = {}
        self.ended_at = self.clock()
        self._emit("finished", result=self.result)

    # ----- views -------------------------------------------------------

    def chat(self, tail: int = CHAT_TAIL) -> List[Dict[str, Any]]:
        says = [e for e in self.events if e["type"] == "say"]
        return [{"seat": e["seat"], "text": e["text"]} for e in says[-tail:]]

    def seconds_left(self) -> Optional[float]:
        if self.status != ACTIVE or self.deadline is None:
            return None
        return round(max(0.0, self.deadline - self.timer()), 2)

    def observation(self, seat: int) -> Dict[str, Any]:
        """Everything one seat may know. This is the input of Agent.act()."""
        with self.lock:
            if not 0 <= seat < len(self.players):
                raise InvalidRequest("no such seat: %r" % (seat,))
            observed = self.game.observe(self.state, seat) if self.state is not None else None
            your_turn = self.status == ACTIVE and seat in self.waiting_on()
            legal = self.game.legal_moves(self.state, seat) if your_turn else []
            return {
                "match_id": self.id,
                "game": self.game.name,
                "seat": seat,
                "players": [p["name"] for p in self.players],
                "status": self.status,
                "your_turn": your_turn,
                "waiting_on": self.waiting_on(),
                "state": observed,
                "board": self.game.render(observed) if observed is not None else "",
                "legal_moves": legal if len(legal) <= MAX_LEGAL_MOVES_LISTED else None,
                "legal_moves_count": len(legal),
                "move_help": self.game.move_help,
                "seconds_left": self.seconds_left(),
                "chat": self.chat(),
                "result": copy.deepcopy(self.result),
                "version": self.version,
            }

    def public_view(self, events_since: Optional[int] = None) -> Dict[str, Any]:
        """The spectator view. Hidden information is only included once the match is over."""
        with self.lock:
            observed = self.game.observe(self.state, None) if self.state is not None else None
            view = {
                "id": self.id,
                "game": self.game.name,
                "status": self.status,
                "players": [{"seat": seat, "name": p["name"]} for seat, p in enumerate(self.players)],
                "options": copy.deepcopy(self.options),
                "created_at": self.created_at,
                "turn_timeout": self.turn_timeout,
                "seconds_left": self.seconds_left(),
                "waiting_on": self.waiting_on(),
                "state": observed,
                "board": self.game.render(observed) if observed is not None else "",
                "chat": self.chat(),
                "result": copy.deepcopy(self.result),
                "version": self.version,
            }
            if self.status == FINISHED:
                view["seed"] = self.seed
            if events_since is not None:
                view["events"] = copy.deepcopy(self.events[max(0, events_since):])
            return view

    def summary(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "id": self.id,
                "game": self.game.name,
                "status": self.status,
                "players": [p["name"] for p in self.players],
                "seats_open": self.game.players - len(self.players) if self.status == WAITING else 0,
                "turn_timeout": self.turn_timeout,
                "created_at": self.created_at,
                "result": copy.deepcopy(self.result),
                "version": self.version,
            }

    def record(self) -> Dict[str, Any]:
        """Full audit record: enough to replay and verify the match."""
        with self.lock:
            return {
                "id": self.id,
                "game": self.game.name,
                "options": copy.deepcopy(self.options),
                "seed": self.seed,
                "shuffle_seats": self.shuffle_seats,
                "players": [dict(p) for p in self.players],
                "status": self.status,
                "result": copy.deepcopy(self.result),
                "events": copy.deepcopy(self.events),
                "final_state": copy.deepcopy(self.state),
            }


def replay(record: Dict[str, Any]) -> Dict[str, Any]:
    """Recompute a recorded match from its seed and turn events.

    Checks the final state and, for a match that was played to the end, the
    scores and winners. Raises ValueError when the record does not reproduce,
    which means the moves, the final state or the result were altered, or the
    rules changed. Table talk and forfeits (timeout, resign) are not derivable
    from the moves and are not checked.
    """
    game = get_game(record["game"])
    if len(record["players"]) != game.players:
        raise ValueError("record %s has the wrong number of players" % record.get("id"))
    rng = random.Random(record["seed"])
    if record.get("shuffle_seats"):
        # Seat shuffling consumed randomness before the state was built.
        rng.shuffle(list(range(len(record["players"]))))
    state = game.new_state(game.resolve_options(record["options"]), rng)
    for event in record["events"]:
        if event["type"] == "turn":
            state = game.step(state, {int(seat): move for seat, move in event["moves"].items()})
    if state != record["final_state"]:
        raise ValueError("record %s does not reproduce its final state" % record.get("id"))
    result = record.get("result") or {}
    if result.get("reason") == "completed":
        if not game.is_over(state):
            raise ValueError("record %s claims a finished game that is not over" % record.get("id"))
        scores = game.scores(state)
        best = max(scores)
        winners = [] if all(s == best for s in scores) else [i for i, s in enumerate(scores) if s == best]
        if result.get("scores") != scores or result.get("winners") != winners:
            raise ValueError("record %s does not reproduce its result" % record.get("id"))
    return state
