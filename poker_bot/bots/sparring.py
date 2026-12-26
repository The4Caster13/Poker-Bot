"""Practice bots with different styles, for the main bots to play against.

To add your own, write a class with a .name and act(view) that returns ("fold", 0),
("call", 0), which also means check, or ("raise", raise_to). The learning hooks
observe(action) and end_hand(shown, history) are optional. Then list it in roster.py.
"""

import random

from poker_bot.bots.hybrid import balanced
from poker_bot.core.cards import DECK, evaluate, percentile
from poker_bot.core.game_view import has_raised

FOLD, CALL = ("fold", 0), ("call", 0)


class Bot:
    def __init__(self, name=None):
        self.name = name or type(self).__name__

    def bet(self, view, pot_fraction):
        if view.min_raise is None:
            return CALL
        extra = int(pot_fraction * (view.pot + view.to_call))
        return ("raise", view.my_bet + view.to_call + extra)


class RuleBot(Bot):
    """Few starting hands, and simple rules after the flop."""

    def act(self, view):
        strength = percentile(view.hole, view.board)
        if view.street == 0:
            return self._preflop(view, strength)
        if view.to_call == 0:
            raised_preflop = has_raised(view.history, self.name, 0)
            follow_up = raised_preflop and view.street == 1
            if strength > 0.82 or follow_up and random.random() < 0.6:
                return self.bet(view, 0.66)
            return CALL
        if strength > 0.95:
            return self.bet(view, 0.9)
        needed = 0.72 if view.to_call < 0.5 * view.pot else 0.82
        return CALL if strength > needed else FOLD

    def _preflop(self, view, strength):
        nobody_raised = view.to_call + view.my_bet <= view.bb
        if nobody_raised:
            if strength > 0.80:
                return self.bet(view, 1.0)
            return CALL if view.to_call == 0 else FOLD
        if strength > 0.96:
            return self.bet(view, 1.0)
        return CALL if strength > 0.87 and view.to_call < 12 * view.bb else FOLD


class EquityBot(Bot):
    """Estimates its chance of beating random hands and compares it with the price."""

    SAMPLES = 120

    def act(self, view):
        equity, even_share = self._equity(view), 1 / (len(view.live) + 1)
        if equity > even_share * 1.45 and equity > 0.42 and random.random() < 0.85:
            return self.bet(view, 0.6)
        if view.to_call == 0:
            return self.bet(view, 0.6) if random.random() < 0.06 else CALL
        price = view.to_call / (view.pot + view.to_call)
        return CALL if equity > price + 0.03 else FOLD

    def _equity(self, view):
        deck = [c for c in DECK if c not in view.hole and c not in view.board]
        opponents, board_left, won = len(view.live), 5 - len(view.board), 0.0
        for _ in range(self.SAMPLES):
            dealt = random.sample(deck, board_left + 2 * opponents)
            board = (*view.board, *dealt[:board_left])
            mine = evaluate((*board, *view.hole))
            best = max(
                evaluate((*board, dealt[board_left + 2 * i], dealt[board_left + 2 * i + 1]))
                for i in range(opponents)
            )
            won += (mine > best) + 0.5 * (mine == best)
        return won / self.SAMPLES


class BalancedBot(Bot):
    """Plays the balanced() strategy from hybrid.py on its own, without any reads."""

    def act(self, view):
        return balanced(view, random)


class CallingStation(Bot):
    """Calls with almost anything and rarely bets."""

    def act(self, view):
        strength = percentile(view.hole, view.board)
        if view.to_call == 0:
            return self.bet(view, 0.5) if strength > 0.9 else CALL
        return CALL if strength > (0.35 if view.street == 0 else 0.4) else FOLD


class Maniac(Bot):
    """Bets and raises constantly, often with nothing."""

    def act(self, view):
        strength, luck = percentile(view.hole, view.board), random.random()
        if luck < 0.5 and strength > 0.25:
            return self.bet(view, random.choice((0.7, 1.0, 1.4)))
        return CALL if view.to_call == 0 or strength > 0.5 else FOLD


class Switcher(Bot):
    """Changes personality every 700 hands to try to break the opponent model."""

    HANDS_PER_STYLE = 700

    def __init__(self, name=None):
        super().__init__(name)
        self.hands = 0
        self.styles = [RuleBot(self.name), Maniac(self.name), CallingStation(self.name)]

    def act(self, view):
        return self.styles[self.hands // self.HANDS_PER_STYLE % len(self.styles)].act(view)

    def end_hand(self, *_):
        self.hands += 1
