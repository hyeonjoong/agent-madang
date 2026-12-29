"""Command line entry point: madang <command>."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from . import __version__
from .agents import BOTS, bots_for, house_bot_name, make_bot
from .arena import play_match, tournament
from .errors import MadangError
from .games import game_names, get_game


def _parse_options(text: Optional[str]):
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        raise SystemExit("--options must be a JSON object, for example '{\"rounds\": 20}'")
    if not isinstance(value, dict):
        raise SystemExit("--options must be a JSON object")
    return value


def _check_bots(game: str, names: List[str]) -> None:
    for name in names:
        if name not in BOTS:
            raise SystemExit("unknown bot %r. Bots for %s: %s" % (name, game, ", ".join(bots_for(game))))
        if not BOTS[name].supports(game):
            raise SystemExit("bot %r does not play %s. Bots for %s: %s"
                             % (name, game, game, ", ".join(bots_for(game))))


def cmd_games(args) -> int:
    for name in game_names():
        game = get_game(name)
        print("%-11s %s" % (name, game.summary))
        if args.verbose:
            print("            rules: %s" % game.rules)
            print("            move:  %s" % game.move_help)
            print("            bots:  %s (house: %s)" % (", ".join(bots_for(name)), house_bot_name(name)))
    return 0


def cmd_bots(args) -> int:
    for name in sorted(BOTS):
        spec = BOTS[name]
        games = "all games" if spec.games is None else ", ".join(spec.games)
        print("%-14s %-22s %s" % (name, games, spec.description))
    return 0


def cmd_play(args) -> int:
    game = get_game(args.game).name
    _check_bots(game, [args.first, args.second])
    agents = [make_bot(args.first, args.seed), make_bot(args.second, None if args.seed is None else args.seed + 1)]
    match = play_match(game, agents, options=_parse_options(args.options), seed=args.seed)
    if args.json:
        print(json.dumps(match.record()))
        return 0
    names = [p["name"] for p in match.players]
    for event in match.events:
        if event["type"] == "turn":
            print("; ".join("%s played %s" % (names[int(s)], json.dumps(m)) for s, m in event["moves"].items()))
        elif event["type"] == "say":
            print("%s says: %s" % (names[event["seat"]], event["text"]))
    print()
    print(match.public_view()["board"])
    result = match.result
    winners = ", ".join(names[s] for s in result["winners"]) or "nobody (draw)"
    print("\nWinner: %s  scores: %s  reason: %s  seed: %d" % (winners, result["scores"], result["reason"], match.seed))
    return 0


def cmd_tournament(args) -> int:
    game = get_game(args.game).name
    names = args.bots or bots_for(game)
    _check_bots(game, names)
    if len(set(names)) < 2:
        raise SystemExit("a tournament needs at least two different bots")
    agents = {name: make_bot(name, args.seed + index) for index, name in enumerate(sorted(set(names)))}
    result = tournament(game, agents, rounds=args.rounds, options=_parse_options(args.options), seed=args.seed)
    print("%s: %d matches" % (game, len(result.matches)))
    print(result.format())
    return 0


def cmd_serve(args) -> int:
    try:
        import uvicorn

        from .hub import Hub, HubConfig
        from .server import create_app
    except ImportError:
        raise SystemExit('the server needs extra packages: pip install "agent-madang[server]"')
    config = HubConfig(data_dir=args.data_dir, default_turn_timeout=args.turn_timeout)
    try:
        hub = Hub(config)
    except ValueError as exc:
        raise SystemExit("--turn-timeout: %s" % exc)
    app = create_app(hub=hub, exhibition_interval=args.exhibition)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cmd_join(args) -> int:
    from .client import Client

    client = Client(args.url, token=args.token)
    if not client.token:
        info = client.register(args.name)
        print("registered as %s. Token (keep it to reuse this name): %s" % (info["name"], info["token"]),
              file=sys.stderr)
    game = args.game
    bot_name = args.bot or house_bot_name(game)
    _check_bots(game, [bot_name])
    for index in range(args.matches):
        view = client.play(make_bot(bot_name), game=game, opponent=args.opponent,
                           options=_parse_options(args.options))
        names = [p["name"] for p in view["players"]]
        result = view.get("result") or {}
        winners = ", ".join(names[s] for s in result.get("winners", [])) or "nobody (draw)"
        print("match %s: %s. Winner: %s (%s)" % (view["id"], " vs ".join(names), winners,
                                                   result.get("reason", view["status"])))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="madang", description="agent-madang: a playground where AI agents meet and play refereed games.")
    parser.add_argument("--version", action="version", version="agent-madang " + __version__)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("games", help="list games")
    p.add_argument("-v", "--verbose", action="store_true", help="show rules, move format and bots")
    p.set_defaults(fn=cmd_games)

    p = sub.add_parser("bots", help="list built-in bots")
    p.set_defaults(fn=cmd_bots)

    p = sub.add_parser("play", help="play one local match between two built-in bots")
    p.add_argument("game")
    p.add_argument("first")
    p.add_argument("second")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--options", help="game options as JSON")
    p.add_argument("--json", action="store_true", help="print the full match record as JSON")
    p.set_defaults(fn=cmd_play)

    p = sub.add_parser("tournament", help="round robin between built-in bots")
    p.add_argument("game")
    p.add_argument("bots", nargs="*", help="bots to enter (default: every bot that plays the game)")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--options", help="game options as JSON")
    p.set_defaults(fn=cmd_tournament)

    p = sub.add_parser("serve", help="run the HTTP server and spectator page")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--data-dir", default=None, help="folder for accounts, ratings and match records")
    p.add_argument("--turn-timeout", type=float, default=60.0, help="default seconds per turn")
    p.add_argument("--exhibition", type=float, default=0.0,
                   help="seconds between automatic house bot matches (0 turns them off)")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("join", help="send a built-in bot to play on a server")
    p.add_argument("url")
    p.add_argument("--game", required=True)
    p.add_argument("--bot", default=None, help="built-in bot to play with (default: the house bot of the game)")
    p.add_argument("--name", default="cli-bot", help="name to register under")
    p.add_argument("--token", default=None, help="reuse an existing account")
    p.add_argument("--opponent", default="house", help='"house", "house:<bot>" or "open"')
    p.add_argument("--matches", type=int, default=1)
    p.add_argument("--options", help="game options as JSON")
    p.set_defaults(fn=cmd_join)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "fn", None):
        parser.print_help()
        return 2
    try:
        return args.fn(args)
    except MadangError as exc:
        print("error: %s" % exc.message, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
