"""Error types. Every error carries a stable machine-readable code."""

from __future__ import annotations


class MadangError(Exception):
    """Base class for every error raised on purpose by this package."""

    code = "error"
    status = 400

    def __init__(self, message: str = "", **details):
        super().__init__(message or self.code)
        self.message = message or self.code
        self.details = details

    def to_dict(self) -> dict:
        body = {"code": self.code, "message": self.message}
        if self.details:
            body["details"] = self.details
        return body


class InvalidRequest(MadangError):
    code = "invalid_request"
    status = 400


class UnknownGame(MadangError):
    code = "unknown_game"
    status = 404


class InvalidOptions(MadangError):
    code = "invalid_options"
    status = 400


class IllegalMove(MadangError):
    code = "illegal_move"
    status = 400


class NotYourTurn(MadangError):
    code = "not_your_turn"
    status = 409


class MatchNotActive(MadangError):
    code = "match_not_active"
    status = 409


class MatchFull(MadangError):
    code = "match_full"
    status = 409


class NotFound(MadangError):
    code = "not_found"
    status = 404


class AuthError(MadangError):
    code = "unauthorized"
    status = 401


class Forbidden(MadangError):
    code = "forbidden"
    status = 403


class LimitExceeded(MadangError):
    code = "limit_exceeded"
    status = 429
