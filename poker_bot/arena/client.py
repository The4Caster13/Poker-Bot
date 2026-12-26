"""Runs Hybrid in the socket poker arena.

    python arena_bot.py                       (defaults: 127.0.0.1:9000)
    python arena_bot.py --host 10.0.0.5 --port 9100 --name Hunter
    python arena_bot.py --settings saved/my_settings.json
    python arena_bot.py --bot dissector       (the original bot)

Nothing about the game is fixed in the code. Blinds, stacks, seats, opponents, time limit and
our own name are read from the messages the arena sends, so they can change between runs or
even between hands. Connection settings come from the command line, then environment
variables (POKER_HOST, POKER_PORT, POKER_NAME, POKER_SAMPLES, POKER_SETTINGS), then defaults.

It needs arena_bot.py and the poker_bot folder. Python 3.8+, standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time

from poker_bot.arena.history import STREET_NUMBERS, replay
from poker_bot.bots.dissector import Dissector
from poker_bot.bots.hybrid import Hybrid
from poker_bot.core.cards import card
from poker_bot.core.game_view import View

BOTS = {"hybrid": Hybrid, "dissector": Dissector}
TIME_SHARE = 0.2  # never plan to use more than this share of the time limit
MIN_SAMPLES = 20
MAX_ERRORS_PRINTED = 5


def _cards(names):
    return tuple(card(name) for name in names)


class ArenaBot:
    """Translates between the arena's messages and the bot."""

    def __init__(self, name="Hybrid", samples=160, seed=None, bot=Hybrid):
        self.name, self.wanted_samples = name, samples
        self.brain = bot(name, samples=samples, seed=seed)
        self.time_limit, self.time_per_sample = 2.0, None  # seconds
        self.bb, self.errors = 100, 0

    # ------------------------------------------------------------ messages from the arena
    def welcome(self, message):
        self._rename(message.get("name", self.name))  # the arena may rename us
        rules = message.get("rules") or {}
        self.time_limit = float(rules.get("timeout") or self.time_limit)

    def decide(self, state):
        """Arena state in, arena reply out. A bug here costs one hand, never the run."""
        try:
            kind, raise_to = self._think(state)
            if kind == "raise" and state.get("can_raise"):
                low, high = state["min_raise_to"], state["max_raise_to"]
                return {"action": "raise", "amount": max(low, min(high, raise_to))}
            if kind == "fold" and state["to_call"]:
                return {"action": "fold"}
        except Exception as error:
            self._report_error("decide failed, playing safe", error)
            if state.get("to_call"):
                return {"action": "fold"}
        return {"action": "call" if state.get("to_call") else "check"}

    def hand_end(self, message):
        """Learn from a finished hand."""
        try:
            history, stacks = message["history"], message["stacks_before"]
            blinds = [h.get("amount") or 0 for h in history if h.get("action") == "big_blind"]
            bb = max(blinds, default=0) or self.bb
            actions, _ = replay(history, stacks, _cards(message["board"]), bb, len(stacks))
            for action in actions:
                self.brain.observe(action)
            shown = message.get("shown") or {}
            self.brain.end_hand({name: _cards(hole) for name, hole in shown.items()}, actions)
        except Exception as error:
            self._report_error("could not learn from a hand", error)

    # ------------------------------------------------------------ details
    def _rename(self, name):
        self.name = self.brain.name = name

    def _report_error(self, what, error):
        self.errors += 1
        if self.errors <= MAX_ERRORS_PRINTED:
            print(f"{what}: {error!r}", file=sys.stderr)

    def _think(self, state):
        """Ask the bot, simulating fewer hands if this computer is too slow for the limit."""
        start = time.perf_counter()
        if self.time_per_sample:
            affordable = int(TIME_SHARE * self.time_limit / self.time_per_sample)
            self.brain.samples = max(MIN_SAMPLES, min(self.wanted_samples, affordable))
        move = self.brain.act(self.view(state))
        latest = (time.perf_counter() - start) / self.brain.samples
        self.time_per_sample = max(latest, 0.9 * (self.time_per_sample or latest))
        return move

    def view(self, state):
        """The arena's state as the View the bots use."""
        me = state["you"]
        self._rename(me)
        self.bb = bb = state.get("big_blind") or self.bb
        players = {p["name"]: p for p in state["players"]}
        mine, board, history = players[me], _cards(state["board"]), state["history"]
        street = STREET_NUMBERS.get(state["street"], max(0, len(board) - 2))

        # Chips before the hand = chips now + chips put in. Finding out what was put in takes
        # a first replay, with stacks too big to matter.
        _, total = replay(history, {name: 10**12 for name in players}, board, bb, len(players))
        stacks = {name: p["stack"] + total[name] for name, p in players.items()}
        actions, _ = replay(history, stacks, board, bb, len(players))

        # Side pots: we can only win what each opponent put in up to our own maximum.
        my_most = total[me] + mine["stack"]
        out_of_reach = sum(max(0, paid - my_most) for paid in total.values())
        live = [
            (
                name,
                p["bet"],
                p["stack"],
                any(a.player == name and a.street == street for a in actions),
            )
            for name, p in players.items()
            if name != me and not p["folded"]
        ]
        min_raise = max_raise = None
        if state.get("can_raise"):  # betting more than anyone can match is pointless
            max_raise = min(state["max_raise_to"], max(bet + stack for _, bet, stack, _ in live))
            min_raise = min(state["min_raise_to"], max_raise)
        return View(
            me=me,
            hole=_cards(state["hole"]),
            board=board,
            street=street,
            pot=state["pot"] - out_of_reach,
            to_call=state["to_call"],
            my_bet=mine["bet"],
            stack=mine["stack"],
            min_raise=min_raise,
            max_raise=max_raise,
            bb=bb,
            live=live,
            history=actions,
            players=len(players),
        )


# ---------------------------------------------------------------- the connection
def connect(host, port, wait):
    """Keep trying for `wait` seconds, in case the arena starts after us."""
    deadline = time.monotonic() + wait
    while True:
        try:
            return socket.create_connection((host, port))
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)


def play(bot, sock):
    """Answer the arena's messages, one JSON object per line, until the run ends."""

    def send(message):
        sock.sendall(json.dumps(message).encode() + b"\n")

    send({"type": "join", "name": bot.name})
    try:
        for line in sock.makefile("r", encoding="utf-8"):
            message = json.loads(line)
            kind = message.get("type")
            if kind == "act":
                send({"id": message.get("id"), **bot.decide(message["state"])})
            elif kind == "hand_end":
                bot.hand_end(message)
            elif kind == "welcome":
                bot.welcome(message)
            elif kind == "run_end":
                break
    except (KeyboardInterrupt, ConnectionError):
        pass


def parse_args():
    env = os.environ.get
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--name", default=env("POKER_NAME", "Hybrid"))
    parser.add_argument("--bot", default="hybrid", choices=tuple(BOTS))
    parser.add_argument("--host", default=env("POKER_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(env("POKER_PORT", "9000")))
    parser.add_argument(
        "--samples",
        type=int,
        default=int(env("POKER_SAMPLES", "160")),
        help="hands simulated per decision: fewer is faster, more is stronger",
    )
    parser.add_argument("--wait", type=float, default=60, help="seconds to keep trying to connect")
    parser.add_argument(
        "--settings",
        default=env("POKER_SETTINGS", ""),
        help="JSON file of settings saved in Studio (overrides --samples)",
    )
    parser.add_argument(
        "--report", default="", help="save the reads on each opponent to this JSON file"
    )
    return parser.parse_args()


def main():
    args = parse_args()
    bot = ArenaBot(args.name, args.samples, bot=BOTS[args.bot])
    if args.settings:
        with open(args.settings, encoding="utf-8") as file:
            saved = json.load(file)
        bot.brain.configure(**{k: x for k, x in saved.items() if k in bot.brain.TUNABLE})
        bot.wanted_samples = bot.brain.samples

    sock = connect(args.host, args.port, args.wait)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # send replies straight away
    play(bot, sock)

    report = json.dumps(bot.brain.report(), indent=2)
    print(report)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as file:
            file.write(report)


if __name__ == "__main__":
    main()
