"""Turns the bot's decision into a suggestion, and remembers finished hands."""

import json
import os
import sys
import threading

from poker_bot.apps.advisor.hand import ME, UNIT, Hand, position_names
from poker_bot.arena.client import ArenaBot
from poker_bot.bots.dissector import Dissector
from poker_bot.bots.hybrid import Hybrid
from poker_bot.core.cards import percentile
from poker_bot.core.game_view import STREETS

BOTS = {"Hybrid": Hybrid, "Dissector": Dissector}
SAMPLES = 600  # more than in the arena: there is no clock here
ENOUGH_ACTIONS = 30  # before this, the bot barely knows an opponent
SAVED_FIELDS = ("players", "sb", "bb", "ante", "button", "hole", "board", "actions", "shown")


class Advisor:
    """Answers the page. Learns from saved hands, so reads are still there next time."""

    def __init__(self, save_file):
        self.lock, self.save_file = threading.Lock(), save_file
        self.hands = self._load()
        self._relearn()

    def handle(self, path, message):
        actions = {
            "/api/state": lambda: self._state(message),
            "/api/finish": lambda: self._finish(message),
            "/api/undo-save": self._undo_save,
            "/api/forget": self._forget,
        }
        if path not in actions:
            raise ValueError("not found")
        with self.lock:
            return actions[path]()

    # ------------------------------------------------------------ remembering hands
    def _load(self):
        hands = []
        if self.save_file.exists():
            for line in self.save_file.read_text(encoding="utf-8").splitlines():
                try:
                    entered = json.loads(line)
                    Hand(entered)
                    hands.append(entered)
                except (ValueError, KeyError, TypeError, IndexError) as error:
                    print(f"Skipped a saved hand: {error}", file=sys.stderr)
        return hands

    def _write(self):
        temporary = self.save_file.with_suffix(".tmp")
        temporary.write_text(
            "".join(json.dumps(hand) + "\n" for hand in self.hands), encoding="utf-8"
        )
        os.replace(temporary, self.save_file)

    def _relearn(self):
        self.bots = {name: ArenaBot("You", SAMPLES, bot=bot) for name, bot in BOTS.items()}
        for entered in self.hands:
            self._learn(entered)

    def _learn(self, entered):
        hand = Hand(entered)
        for bot in self.bots.values():
            bot.name = bot.brain.name = hand.names[ME]
            bot.hand_end(hand.arena_result())

    def _finish(self, message):
        """Save the hand, learn from it, and work out the new stacks."""
        hand = Hand(message)
        stacks, winners = hand.payout(message.get("winners"))
        if message.get("actions"):
            entered = {key: message[key] for key in SAVED_FIELDS if key in message}
            self.save_file.parent.mkdir(exist_ok=True)
            with open(self.save_file, "a", encoding="utf-8") as file:
                file.write(json.dumps(entered) + "\n")
            self.hands.append(entered)
            self._learn(entered)
        return dict(
            stacks=stacks and [x / UNIT for x in stacks],
            winners=[hand.names[i] for i in winners],
            saved=len(self.hands),
        )

    def _undo_save(self):
        if self.hands:
            self.hands.pop()
            self._write()
            self._relearn()
        return dict(saved=len(self.hands))

    def _forget(self):
        self.hands = []
        self._write()
        self._relearn()
        return dict(saved=0)

    # ------------------------------------------------------------ describing the hand
    def _state(self, message):
        """Everything the page shows, including the advice when it is your turn."""
        hand, bot = Hand(message), self.bots[message.get("bot", "Hybrid")]
        acting = hand.actor is not None
        limits = hand.raise_limits() if acting else None
        my_turn = hand.actor == ME and len(hand.hole) == 2
        return dict(
            street=STREETS[hand.street],
            pot=sum(hand.total) / UNIT,
            actor=hand.actor,
            need=hand.need,
            over=hand.over,
            here=hand.actions_this_street,
            toCall=hand.to_call(hand.actor) / UNIT if acting else 0,
            min=limits and limits[0] / UNIT,
            max=limits and limits[1] / UNIT,
            top=max(hand.bet) / UNIT,
            foldsToMe=hand.folds_to_me(),
            positions=position_names(hand.n),
            live=hand.live(),
            players=self._players(hand, bot.brain.models),
            log=[
                dict(
                    street=entry["street"],
                    player=entry["player"],
                    action=entry["action"].replace("_", " "),
                    amount=entry["amount"] / UNIT,
                )
                for entry in hand.history
            ],
            advice=self._advise(hand, bot) if my_turn else None,
            saved=len(self.hands),
        )

    @staticmethod
    def _players(hand, models):
        positions = position_names(hand.n)
        return [
            dict(
                name=name,
                stack=hand.left[i] / UNIT,
                bet=hand.bet[i] / UNIT,
                folded=hand.folded[i],
                last=hand.last[i],
                position=positions[(i - hand.button) % hand.n],
                read=models[name].report() if i != ME and name in models else None,
            )
            for i, name in enumerate(hand.names)
        ]

    # ------------------------------------------------------------ advising
    def _advise(self, hand, bot):
        state, brain = hand.arena_state(), bot.brain
        # The same situation always gets the same answer.
        brain.rng.seed(repr((state["hole"], state["board"], state["history"])))
        view = bot.view(state)
        kind, raise_to = brain.act(view)
        if kind == "fold" and not view.to_call:
            kind = "call"

        options = [
            dict(
                label=_label(hand, view, k, to),
                ev=None if value is None else value / hand.bb,
                chosen=k == kind and (k != "raise" or to == raise_to),
            )
            for k, to, value in sorted(brain.evs, key=lambda option: option[1])
        ]
        return dict(
            label=_label(hand, view, kind, raise_to),
            kind=kind,
            to=_round_raise(hand, view, raise_to) / UNIT if kind == "raise" else None,
            options=options,
            win=brain.equity,
            need=_price(view) if view.to_call else None,
            why=_reasons(hand, view, brain),
        )


def _price(view):
    """The share of the time a call has to win to break even."""
    return view.to_call / (view.pot + view.to_call)


def _round_raise(hand, view, raise_to):
    """Nobody bets 7.283: use round numbers within the legal range."""
    low, high = hand.raise_limits()  # the bot may aim lower, at the most an opponent can pay
    unit = hand.sb or hand.bb
    if raise_to < view.max_raise:
        raise_to = round(raise_to / unit) * unit
    return max(low, min(high, raise_to))


def _label(hand, view, kind, raise_to):
    if kind == "fold":
        return "Fold"
    if kind == "call":
        return f"Call {view.to_call / UNIT:g}" if view.to_call else "Check"
    raise_to = _round_raise(hand, view, raise_to)
    if raise_to >= hand.bet[ME] + hand.left[ME]:
        return f"All in ({raise_to / UNIT:g})"
    return f"{'Raise to' if max(hand.bet) else 'Bet'} {raise_to / UNIT:g}"


def _reasons(hand, view, brain):
    """Why the bot suggests this, in sentences."""
    strength = percentile(view.hole, view.board)
    reasons = [f"Your hand is currently stronger than {strength:.0%} of all possible hands."]

    fixed_plan = isinstance(brain, Hybrid) and hand.n >= Hybrid.FULL_TABLE and hand.street == 0
    wins = f"It thinks you win about {brain.equity:.0%} of the time"
    if fixed_plan:
        reasons.append(
            f"With {Hybrid.FULL_TABLE} or more players, Hybrid follows BalancedBot's fixed "
            "starting hands, so it may not pick the highest value below."
        )
    elif view.to_call:
        reasons.append(
            f"{wins}. Calling needs {_price(view):.0%} to break even, "
            "before allowing for later betting."
        )
    else:
        reasons.append(f"{wins}, and checking is free.")

    unknown = [
        name
        for name, *_ in view.live
        if name not in brain.models or brain.models[name].seen < ENOUGH_ACTIONS
    ]
    if unknown:
        if len(unknown) < len(view.live):
            who = "It barely knows " + ", ".join(unknown)
        else:
            who = "It doesn't know these opponents yet"
        reasons.append(f"{who}, so it is relying on general guesses about them.")
    return reasons
