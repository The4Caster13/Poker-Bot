"""Connects the bot to the poker arena and translates between their messages.

Nothing about the game is fixed here. Blinds, stacks, seats, opponents, time limit and our own
name are read from the arena's messages, so they can change between runs or even hands.
"""

from __future__ import annotations

import argparse
import json
import signal
import socket
import subprocess
import sys
import time

from matthews_poker_bot.cards import card
from matthews_poker_bot.history import STREET_NUMBERS, replay
from matthews_poker_bot.situation import View
from matthews_poker_bot.strategy import SAMPLES, MatthewsPokerBot

NAME = "Matthew's Poker Bot"
TIME_SHARE = 0.2  # never plan to use more than this share of the time limit
MIN_SAMPLES = 20
MAX_ERRORS_PRINTED = 5


def _cards(names):
    return tuple(card(name) for name in names)


class ArenaPlayer:
    """Translates between the arena's messages and the bot."""

    def __init__(self, name=NAME, seed=None):
        self.name = name
        self.bot = MatthewsPokerBot(seed)
        self.time_limit, self.time_per_sample = 2.0, None  # seconds
        self.bb, self.errors = 100, 0

    # ------------------------------------------------------------ messages from the arena
    def welcome(self, message):
        self.name = message.get("name", self.name)  # the arena may rename us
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
            shown = message.get("shown") or {}
            self.bot.learn(self.name, actions, {name: _cards(x) for name, x in shown.items()})
        except Exception as error:
            self._report_error("could not learn from a hand", error)

    # ------------------------------------------------------------ details
    def _report_error(self, what, error):
        self.errors += 1
        if self.errors <= MAX_ERRORS_PRINTED:
            print(f"{what}: {error!r}", file=sys.stderr)

    def _think(self, state):
        """Ask the bot, simulating fewer hands if this computer is too slow for the limit."""
        start = time.perf_counter()
        if self.time_per_sample:
            affordable = int(TIME_SHARE * self.time_limit / self.time_per_sample)
            self.bot.samples = max(MIN_SAMPLES, min(SAMPLES, affordable))
        move = self.bot.act(self.view(state))
        latest = (time.perf_counter() - start) / self.bot.samples
        self.time_per_sample = max(latest, 0.9 * (self.time_per_sample or latest))
        return move

    def view(self, state):
        """The arena's state as the View the bot uses."""
        self.name = me = state["you"]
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
            (name, p["bet"], p["stack"])
            for name, p in players.items()
            if name != me and not p["folded"]
        ]
        min_raise = max_raise = None
        if state.get("can_raise"):  # betting more than anyone can match is pointless
            max_raise = min(state["max_raise_to"], max(bet + stack for _, bet, stack in live))
            min_raise = min(state["min_raise_to"], max_raise)
        return View(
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
def connect(host, port, wait=60):
    """Keep trying for `wait` seconds, in case the arena starts after us."""
    deadline = time.monotonic() + wait
    while True:
        try:
            sock = socket.create_connection((host, port))
        except OSError as error:
            if time.monotonic() > deadline:
                sys.exit(f"Found no arena at {host}:{port} ({error}). Is it running?")
            time.sleep(0.5)
        else:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # send replies at once
            return sock


def start_copies(key, count):
    """The arena plays many matches at once, with a copy of the bot at each table."""
    command = [sys.executable, *sys.argv, "--key", key]
    return [subprocess.Popen(command) for _ in range(count)]


def play(player, sock, key=None):
    """Answer the arena's messages, one JSON object per line, until the run ends.

    key: only given to a copy, to join the first one's other tables.
    """

    def send(message):
        sock.sendall(json.dumps(message).encode() + b"\n")

    copies = []
    try:
        send({"type": "join", "name": player.name, "key": key})
        for line in sock.makefile("r", encoding="utf-8"):
            message = json.loads(line)
            kind = message.get("type")
            if kind == "act":
                send({"id": message.get("id"), **player.decide(message["state"])})
            elif kind == "hand_end":
                player.hand_end(message)
            elif kind == "welcome":
                player.welcome(message)
                if not key and message.get("key"):
                    copies = start_copies(message["key"], message.get("tables", 1) - 1)
            elif kind == "run_end":
                break
    except ConnectionError:
        pass  # the arena has stopped
    for copy in copies:
        copy.wait()


def main():
    parser = argparse.ArgumentParser(description="Plays Matthew's Poker Bot in the arena.")
    parser.add_argument("--name", default=NAME)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--key", help=argparse.SUPPRESS)
    args = parser.parse_args()
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Ctrl+C stops it at once, also on Windows
    play(ArenaPlayer(args.name), connect(args.host, args.port), args.key)
