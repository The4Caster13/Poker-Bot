"""A Studio session: plays hands at a watchable speed and obeys the page's buttons."""

import json
import random
import threading
import traceback

from poker_bot.apps.studio.comparison import Comparison
from poker_bot.apps.studio.settings import STREET_LABELS, clean
from poker_bot.apps.studio.totals import Totals
from poker_bot.bots.roster import (
    MAIN_BOTS,
    OPPONENTS,
    apply_settings,
    make_main,
    make_opponents,
)
from poker_bot.core.cards import card_name
from poker_bot.core.stakes import BIG_BLIND
from poker_bot.paths import SETTINGS_FILE
from poker_bot.tables.rlcard_table import MAX_SEATS, Table

# How long to show each stage of a hand, relative to the chosen speed.
PAUSES = dict(deal=0.8, think=1.2, act=0.8, end=2.5)


class Studio:
    def __init__(self, settings):
        self.changed = threading.Condition()  # guards everything below
        self.settings, self.opponents, self.main = settings, list(OPPONENTS), "Hybrid"
        self.paused, self.steps, self.delay = False, 0, 0.8
        self.comparison = Comparison()
        self.commands = {
            "settings": self._change_settings,
            "play": self._play,
            "pause": self._pause,
            "step": self._step,
            "speed": self._change_speed,
            "restart": lambda message: self.restart(),
            "opponents": self._change_opponents,
            "main": self._change_main,
            "save": self._save,
            "test": self._start_comparison,
        }
        self.restart()

    def restart(self):
        seed = random.SystemRandom().randrange(1, 2**20)
        self.hero = make_main(self.main, self.settings, seed)
        opponents = make_opponents(self.opponents, seed, self.main)
        self.table = Table([self.hero, *opponents], seed)
        self.hand, self.error = self.table.play(), None
        self.totals = Totals(self.table.n)
        self.changes = []  # hands after which a slider moved
        self.advance()  # deal, so there is always a hand to show, even when paused

    # ------------------------------------------------------------ the game loop
    def loop(self):
        """Runs forever, on its own thread."""
        while True:
            with self.changed:
                while self.error or self.paused and not self.steps:
                    self.changed.wait()
                if self.steps:
                    self.steps -= 1
                try:
                    self.advance()
                except Exception as error:
                    self.error = f"{type(error).__name__}: {error}"
                    traceback.print_exc()
                if self.delay and not self.paused:
                    self.changed.wait(self.delay * PAUSES[self.stage])
            if not self.delay and self.stage == "end":
                threading.Event().wait(0.002)  # at full speed, let the page in between hands

    def advance(self):
        """Move on to the next stage: deal, think, act or end."""
        try:
            self.stage = next(self.hand)
        except StopIteration:
            self.hand = self.table.play()
            self.stage = next(self.hand)
        if self.stage == "deal":
            self.log, self.decision = [], None
        elif self.stage == "think":
            self.decision = self._describe_decision()
        elif self.stage == "act":
            action = self.table.hist[-1]
            seat = [bot.name for bot in self.table.bots].index(action.player)
            self.log.append((STREET_LABELS[action.street], action.player, self.table.last[seat]))
        elif self.stage == "end":
            self.totals.add(self.table)

    # ------------------------------------------------------------ what the page can do
    def command(self, message):
        action = self.commands.get(message.get("do"))
        if not action:
            raise ValueError("unknown command")
        with self.changed:
            action(message)
            self.changed.notify_all()

    def _play(self, message):
        self.paused, self.steps = False, 0

    def _pause(self, message):
        self.paused = True

    def _step(self, message):
        self.paused, self.steps = True, 1

    def _change_speed(self, message):
        self.delay = min(3.0, max(0.0, float(message["delay"])))

    def _change_settings(self, message):
        settings = clean(message["settings"])
        if settings == self.settings:
            return
        self.settings = settings
        apply_settings(self.hero, settings)
        hand = self.table.hand
        if hand and (not self.changes or self.changes[-1] != hand):
            self.changes.append(hand)
        if self.stage == "think":  # rethink the decision on screen right now
            self.table.think()
            self.decision = self._describe_decision()

    def _change_opponents(self, message):
        kinds = message["kinds"]
        if not 2 <= len(kinds) < MAX_SEATS or any(kind not in OPPONENTS for kind in kinds):
            raise ValueError(f"pick 2 to {MAX_SEATS - 1} opponents")
        self.opponents = list(kinds)
        self.restart()

    def _change_main(self, message):
        if message["name"] not in MAIN_BOTS:
            raise ValueError("unknown bot")
        self.main = message["name"]
        self.restart()

    def _save(self, message):
        SETTINGS_FILE.parent.mkdir(exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")

    def _start_comparison(self, message):
        if self.comparison.running:
            return
        self.comparison.prepare()
        choices = (dict(self.settings), list(self.opponents), self.main)
        threading.Thread(target=self.comparison.run, args=choices, daemon=True).start()

    # ------------------------------------------------------------ what the page sees
    def state(self):
        with self.changed:
            table, totals = self.table, self.totals
            over, reads = self.stage == "end", self.hero.report()
            names = [bot.name for bot in table.bots]
            last_change = self.changes[-1] if self.changes else None
            targets = [totals.target(i, name, reads.get(name)) for i, name in enumerate(names) if i]
            targets.sort(key=lambda target: -(target["fair"][0] or 0))
            return dict(
                stage=self.stage,
                seats=[self._describe_seat(i, over) for i in range(table.n)],
                board=[card_name(c) for c in table.board()],
                pot=sum(int(p.in_chips) for p in table.game.players) / BIG_BLIND,
                actor=table.actor,
                hand=table.hand + (0 if over else 1),
                log=self.log[-40:],
                evs=self.decision,
                paused=self.paused,
                delay=self.delay,
                settings=self.settings,
                opponents=self.opponents,
                main=self.main,
                error=self.error,
                odds=table.odds(),
                targets=targets,
                hero=totals.hero(last_change),
                stats=dict(
                    hands=totals.hands,
                    sinceHands=totals.hands - (last_change or 0),
                    players=[totals.player(i, name) for i, name in enumerate(names)],
                    changes=self.changes[-60:],
                    **totals.chart(),
                ),
                test=self.comparison.status,
            )

    def _describe_seat(self, seat, over):
        table = self.table
        player, name = table.game.players[seat], table.bots[seat].name
        return dict(
            name=name,
            cards=[card_name(c) for c in table.hole(seat)],
            stack=int(player.remained_chips) / BIG_BLIND,
            folded=table.folded(seat),
            bet=0 if over else int(table.game.round.raised[seat]) / BIG_BLIND,
            last=table.last.get(seat, ""),
            won=table.payoffs[seat] / BIG_BLIND if over else None,
            shown=name in table.shown,
            dealer=table.game.dealer_id == seat,
        )

    def _describe_decision(self):
        """The main bot's options and what it thinks each is worth."""
        view = self.table.view
        return dict(
            chosen=list(self.table.decision),
            pot=view.pot / BIG_BLIND,
            street=STREET_LABELS[view.street],
            equity=self.hero.equity,
            need=view.to_call / (view.pot + view.to_call),
            options=[
                dict(
                    kind=kind,
                    to=raise_to,
                    ev=None if value is None else value / BIG_BLIND,
                    label=self._option_label(view, kind, raise_to),
                )
                for kind, raise_to, value in sorted(self.hero.evs, key=lambda option: option[1])
            ],
        )

    @staticmethod
    def _option_label(view, kind, raise_to):
        if kind == "fold":
            return "Fold"
        if kind == "call":
            return f"Call {view.to_call / BIG_BLIND:g}" if view.to_call else "Check"
        amount = f"{raise_to / BIG_BLIND:g}"
        if raise_to == view.max_raise:
            return f"All in {amount}"
        return f"Raise to {amount}" if view.my_bet + view.to_call else f"Bet {amount}"
