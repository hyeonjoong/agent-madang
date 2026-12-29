"""Elo ratings and per-game leaderboards."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

INITIAL_RATING = 1000.0
K_FACTOR = 24.0


def expected_score(rating_a: float, rating_b: float) -> float:
    return 1.0 / (1.0 + 10.0 ** ((rating_b - rating_a) / 400.0))


class Leaderboard:
    """Ratings keyed by game and player id."""

    def __init__(self, k: float = K_FACTOR, initial: float = INITIAL_RATING):
        self.k = k
        self.initial = initial
        self.rows: Dict[str, Dict[str, Dict[str, Any]]] = {}

    def _row(self, game: str, player_id: str, name: str) -> Dict[str, Any]:
        table = self.rows.setdefault(game, {})
        row = table.get(player_id)
        if row is None:
            row = {
                "name": name, "rating": self.initial, "played": 0,
                "wins": 0, "draws": 0, "losses": 0, "score_sum": 0.0, "scored": 0,
            }
            table[player_id] = row
        row["name"] = name
        return row

    def record(
        self,
        game: str,
        player_ids: Sequence[str],
        names: Sequence[str],
        winners: Sequence[int],
        scores: Optional[Sequence[float]] = None,
    ) -> None:
        """Record one finished match. winners is a list of seats; empty means a draw.

        scores are the in-game points and only feed the average score column;
        pass None for matches that ended by forfeit.
        """
        if len(set(player_ids)) != len(player_ids):
            return  # self-play carries no rating information
        rows = [self._row(game, pid, name) for pid, name in zip(player_ids, names)]
        seats = range(len(rows))
        winner_set = set(winners)

        def outcome(seat: int) -> float:
            if not winner_set:
                return 0.5
            return 1.0 if seat in winner_set else 0.0

        old = [row["rating"] for row in rows]
        opponents = max(1, len(rows) - 1)
        for seat in seats:
            delta = 0.0
            for other in seats:
                if other == seat:
                    continue
                if seat in winner_set and other not in winner_set:
                    pair = 1.0
                elif other in winner_set and seat not in winner_set:
                    pair = 0.0
                else:
                    pair = 0.5
                delta += pair - expected_score(old[seat], old[other])
            row = rows[seat]
            row["rating"] = old[seat] + self.k * delta / opponents
            row["played"] += 1
            result = outcome(seat)
            if result == 1.0:
                row["wins"] += 1
            elif result == 0.5:
                row["draws"] += 1
            else:
                row["losses"] += 1
            if scores is not None:
                row["score_sum"] += float(scores[seat])
                row["scored"] += 1

    def table(self, game: str) -> List[Dict[str, Any]]:
        rows = []
        for player_id, row in self.rows.get(game, {}).items():
            rows.append({
                "name": row["name"],
                "rating": round(row["rating"], 1),
                "played": row["played"],
                "wins": row["wins"],
                "draws": row["draws"],
                "losses": row["losses"],
                "avg_score": round(row["score_sum"] / row["scored"], 2) if row["scored"] else None,
            })
        rows.sort(key=lambda r: (-r["rating"], -r["played"], r["name"]))
        for rank, row in enumerate(rows, 1):
            row["rank"] = rank
        return rows

    def to_dict(self) -> Dict[str, Any]:
        return {"k": self.k, "initial": self.initial, "rows": self.rows}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Leaderboard":
        board = cls(k=float(data.get("k", K_FACTOR)), initial=float(data.get("initial", INITIAL_RATING)))
        rows = data.get("rows", {})
        if not isinstance(rows, dict):
            raise ValueError("leaderboard rows must be an object")
        numeric = ("rating", "played", "wins", "draws", "losses", "score_sum", "scored")
        for game, table in rows.items():
            if not isinstance(table, dict):
                raise ValueError("leaderboard table for %r must be an object" % (game,))
            for row in table.values():
                if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                    raise ValueError("malformed leaderboard row")
                for key in numeric:
                    if isinstance(row.get(key), bool) or not isinstance(row.get(key), (int, float)):
                        raise ValueError("malformed leaderboard row")
        board.rows = rows
        return board
