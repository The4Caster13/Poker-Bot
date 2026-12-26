"""Hybrid: at a full table, BalancedBot before the flop and Dissector after it.

Testing showed that BalancedBot's choice of starting hands helps at full tables, while
Dissector's reads on its opponents pay off after the flop. BalancedBot never loosens up for
small tables, where Dissector alone did clearly better, so with fewer than FULL_TABLE players
dealt in, Hybrid is simply Dissector. Standard library only, so it runs in the arena.
"""

from __future__ import annotations

from poker_bot.bots.dissector import Dissector
from poker_bot.core.cards import percentile


def balanced(view, rng, open_at=0.74):
    """BalancedBot's move: a hand-made imitation of solver play, not a solved strategy.

    It defends often enough that bluffing it does not pay, and bets a mix of good hands and
    bluffs. open_at: when nobody has raised yet, raise hands ranked above this (0 to 1).
    """
    strength, luck = percentile(view.hole, view.board), rng.random()
    if view.street == 0:
        return _balanced_preflop(view, strength, luck, open_at)
    if view.to_call == 0:
        return _balanced_checked_to(view, strength, luck, rng)
    return _balanced_facing_bet(view, strength, luck)


def _bet(view, pot_fraction):
    if view.min_raise is None:
        return ("call", 0)
    extra = int(pot_fraction * (view.pot + view.to_call))
    return ("raise", view.my_bet + view.to_call + extra)


def _balanced_preflop(view, strength, luck, open_at):
    nobody_raised = view.to_call + view.my_bet <= view.bb
    if nobody_raised:
        if strength > open_at:
            return _bet(view, 0.9)
        return ("call", 0) if view.to_call == 0 else ("fold", 0)
    bluff = 0.80 < strength < 0.84 and luck < 0.35
    if strength > 0.95 or bluff:
        return _bet(view, 1.0)
    if strength > 0.82 and view.to_call < 14 * view.bb:
        return ("call", 0)
    return ("fold", 0)


def _balanced_checked_to(view, strength, luck, rng):
    opponents = len(view.live)
    size = 0.75 if luck < 0.6 else 0.4
    if strength > 0.80 + 0.04 * opponents:
        return _bet(view, size)
    if strength < 0.35 and rng.random() < 0.30 / opponents:  # bluff
        return _bet(view, size)
    return ("call", 0)


def _balanced_facing_bet(view, strength, luck):
    # The share of hands to defend so that bluffs do not profit. Players facing a bet already
    # hold better hands than average, so the cut-off is moved up.
    defend = (view.pot - view.to_call) / view.pot
    cutoff = 1 - defend * 0.72
    bluff = strength < cutoff and luck < 0.05
    if strength > 0.955 or bluff:
        return _bet(view, 0.8)
    if strength > cutoff + 0.06 * (len(view.live) - 1):
        return ("call", 0)
    return ("fold", 0)


class Hybrid(Dissector):
    FULL_TABLE = 7  # players dealt in
    OPEN_AT = 0.59  # see balanced(). Highest score in open_raise_test (it was 0.74)

    # edge: at a full table, stay with BalancedBot's plan after the flop too, unless
    # Dissector's move looks better by more than this share of the pot (0 = never stay).
    TUNABLE = {**Dissector.TUNABLE, "edge": "edge"}

    def __init__(self, name="Hybrid", edge=0.0, **options):
        super().__init__(name, **options)
        self.edge = edge

    def act(self, view):
        if view.players < self.FULL_TABLE:
            return super().act(view)
        plan = balanced(view, self.rng, self.OPEN_AT)
        best = super().act(view)  # also works out self.evs, which the web apps show
        if view.street and not self.edge:
            return best

        plan, plan_value = self._value_of_plan(view, plan)
        if view.street == 0:
            return plan
        best_value = next(value for *move, value in self.evs if tuple(move) == best)
        worth_leaving = self.edge * (view.pot + view.to_call)
        if plan_value is not None and best_value - plan_value <= worth_leaving:
            return plan
        return best

    def _value_of_plan(self, view, plan):
        """BalancedBot's move as a legal move, with its expected value."""
        kind, raise_to = plan
        if kind != "raise":
            return plan, next(value for k, _, value in self.evs if k == kind)
        plan = ("raise", max(view.min_raise, min(view.max_raise, raise_to)))
        value = next((value for *move, value in self.evs if tuple(move) == plan), None)
        if value is None:
            value = self._value_of_raise(view, plan[1])
            self.evs = [option for option in self.evs if option[:2] != plan]
            self.evs.append((*plan, value))
        return plan, value
