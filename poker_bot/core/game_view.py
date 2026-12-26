"""What a player can see: the actions so far, and the situation when it is their turn."""

from __future__ import annotations

from dataclasses import dataclass

STREETS = ("preflop", "flop", "turn", "river")
BOARD_CARDS = (0, 3, 4, 5)  # community cards out on each street


@dataclass
class Action:
    player: str
    street: int  # 0 preflop, 1 flop, 2 turn, 3 river
    kind: str  # fold / check / call / raise
    size: float  # the bet, or the bet faced, as a fraction of the pot
    board: tuple
    facing: bool  # was there a bet to call?
    invested: bool  # had they already bet or raised this street?
    phase: str = ""  # see phase()


@dataclass
class View:
    """Everything a bot knows when it has to act. All amounts are in chips."""

    me: str
    hole: tuple
    board: tuple
    street: int
    pot: int  # everything in the middle, including current bets
    to_call: int  # already capped by our stack
    my_bet: int  # our chips in front of us this street
    stack: int  # chips behind
    min_raise: int | None  # smallest legal "raise to", None if raising is not allowed
    max_raise: int | None
    bb: int
    live: list  # opponents still in: (name, bet this street, stack, has acted)
    history: list  # Actions this hand
    players: int = 4  # how many were dealt in


def phase(street, chips, bb, players):
    """Play before the flop changes with short stacks and few players, so learn those apart."""
    if street:
        return ""
    return ("short" if chips <= 12 * bb else "deep") + ("-few" if players <= 3 else "-full")


def size_bucket(pot_fraction):
    """0 small, 1 medium, 2 large, 3 overbet."""
    if pot_fraction <= 0.45:
        return 0
    if pot_fraction <= 0.85:
        return 1
    return 2 if pot_fraction <= 1.6 else 3


def has_raised(history, player, street):
    """Has this player bet or raised on this street?"""
    return any(a.player == player and a.kind == "raise" and a.street == street for a in history)
