"""Dissector: a no-limit hold'em bot that studies its opponents.

It starts from a cautious general guess, then learns how often each opponent folds to each bet
size and what they hold when they bet or call. For every decision it imagines many ways the
hand could finish and picks the action with the best expected value against those opponents.

It only uses public information: actions, plus cards shown at showdown. Standard library only.
"""

from __future__ import annotations

import random
from collections import defaultdict

from poker_bot.bots.opponent_model import FOLD_PRIOR, HANDS_PRIOR, LARGE, OpponentModel
from poker_bot.core.cards import DECK, STRENGTH_BINS, evaluate, strength_bin
from poker_bot.core.game_view import has_raised, phase, size_bucket

ALL_IN = 1e9  # as a bet size: more than anyone has
SHORT_STACK = 15  # big blinds: at or below this, moving all in is always considered
OVERBET = 1.6  # bets above this share of the pot need evidence before they can be a bluff


class Dissector:
    SIZES = (0.35, 0.7, 1.1, 2.0)  # bets it considers, as a share of the pot
    REALISE = (0.80, 0.88, 0.94, 1.0)  # share of its equity it expects to win, by street
    REALISE_BET = (0.80, 0.88, 0.94, 1.0)  # the same, when it is the one betting
    RISK = 0.22  # charge on chips bet, for the risk of being re-raised

    # Settings that can be changed at any time: public name -> attribute.
    TUNABLE = dict(
        samples="samples",
        probe="probe",
        decay="decay",
        fold_prior="fold_prior",
        risk="RISK",
        sizes="SIZES",
        realise="REALISE",
        realise_bet="REALISE_BET",
    )

    def __init__(self, name="Dissector", samples=260, adapt=True, probe=0.5, seed=None):
        self.name = name
        self.samples = samples  # ways to finish the hand it imagines per decision
        self.adapt = adapt  # whether it learns about opponents
        self.probe = probe  # bonus for bets that would teach it something
        self.rng = random.Random(seed)
        self.decay, self.fold_prior = 0.997, FOLD_PRIOR
        self.models = defaultdict(lambda: OpponentModel(self.decay, self.fold_prior))

        # About the last decision, for the web apps.
        self.equity = None  # estimated chance of winning the pot
        self.evs = []  # (kind, raise to, expected value or None if ruled out)
        self.deals = []  # see _imagine_deals()

    # ------------------------------------------------------------ settings
    def configure(self, **settings):
        """Change settings between any two decisions. Everything learned so far is kept."""
        for key, value in settings.items():
            if key not in self.TUNABLE:
                raise ValueError(f"unknown setting: {key}")
            current = getattr(self, self.TUNABLE[key])
            if isinstance(current, tuple):
                value = tuple(float(x) for x in value)
                if len(value) != len(current):
                    raise ValueError(f"{key} needs {len(current)} values")
            else:
                value = type(current)(value)
            setattr(self, self.TUNABLE[key], value)
        for model in self.models.values():
            model.decay, model.fold_prior = self.decay, self.fold_prior

    def settings(self):
        values = {key: getattr(self, attribute) for key, attribute in self.TUNABLE.items()}
        return {key: list(x) if isinstance(x, tuple) else x for key, x in values.items()}

    # ------------------------------------------------------------ learning, called by the table
    def observe(self, action):
        if self.adapt and action.player != self.name:
            self.models[action.player].observe(action)

    def end_hand(self, shown, history):
        if not self.adapt:
            return
        for player, hole in shown.items():
            if player != self.name:
                self.models[player].reveal([a for a in history if a.player == player], hole)

    def report(self):
        return {name: model.report() for name, model in self.models.items()}

    # ------------------------------------------------------------ deciding
    def act(self, view):
        """Returns ("fold", 0), ("call", 0), which also means check, or ("raise", raise to)."""
        self.deals = self._imagine_deals(view)
        best, best_value = ("fold", 0), 0.0
        value = self._value_of_call(view)
        self.evs = [("fold", 0, 0.0)] if view.to_call > 0 else []
        self.evs.append(("call", 0, value))
        if view.to_call == 0 or value > best_value:
            best, best_value = ("call", 0), value

        for raise_to in self._raise_options(view):
            value = self._value_of_raise(view, raise_to)
            self.evs.append(("raise", raise_to, value))
            if value is not None and value > best_value:
                best, best_value = ("raise", raise_to), value
        return best

    def _raise_options(self, view):
        """The different amounts worth considering, as legal "raise to" totals."""
        if view.min_raise is None:
            return []
        sizes = self.SIZES
        if view.max_raise <= SHORT_STACK * view.bb:
            sizes += (ALL_IN,)
        options = []
        for size in sizes:
            extra = min(size * (view.pot + view.to_call), view.max_raise)
            raise_to = int(view.my_bet + view.to_call + extra)
            raise_to = max(view.min_raise, min(view.max_raise, raise_to))
            if raise_to > 0.6 * view.max_raise:  # most of the stack: put it all in
                raise_to = view.max_raise
            if raise_to not in options:
                options.append(raise_to)
        return options

    def _imagine_deals(self, view):
        """Deal the opponents hands and finish the board, many times.

        Each deal is (weight, our score, opponents), where the weight says how well the
        opponents' cards fit what they have done, and each opponent is
        (score, strength on the current board, a random number that decides if they stay in).
        """
        deck = [c for c in DECK if c not in view.hole and c not in view.board]
        board_left, opponents = 5 - len(view.board), len(view.live)
        clues = [self._clues(view, name) for name, *_ in view.live]
        deals = []
        for _ in range(self.samples):
            dealt = self.rng.sample(deck, board_left + 2 * opponents)
            board = (*view.board, *dealt[:board_left])
            my_score, weight, others = evaluate((*board, *view.hole)), 1.0, []
            for i in range(opponents):
                first = board_left + 2 * i
                hole = (dealt[first], dealt[first + 1])
                for board_then, likelihood in clues[i]:
                    weight *= likelihood[strength_bin(hole, board_then)]
                score = evaluate((*board, *hole))
                others.append((score, strength_bin(hole, view.board), self.rng.random()))
            deals.append((weight, my_score, others))
        return deals

    def _clues(self, view, name):
        """What an opponent's actions this hand say: (board at the time, likelihood by strength)."""
        model = self.models[name]
        return [
            (
                a.board,
                model.hand_likelihood(
                    a.street > 0, a.kind, size_bucket(a.size) >= LARGE, a.phase, a.invested
                ),
            )
            for a in view.history
            if a.player == name and a.kind in HANDS_PRIOR
        ]

    def _value_of_call(self, view):
        """Expected value of calling or checking. Also sets self.equity."""
        # Players still to act may fold behind us, so they only sometimes compete.
        stay_chances = []
        for name, bet, stack, _ in view.live:
            owes = view.to_call + view.my_bet - bet
            if owes <= 0 or stack == 0:
                stay_chances.append(1.0)
                continue
            fold_chance = self.models[name].fold_chance(
                view.street,
                owes / max(1, view.pot + view.to_call - owes),
                has_raised(view.history, name, view.street),
                phase(view.street, stack + bet, view.bb, view.players),
            )
            stay_chances.append(1 - fold_chance)

        won = total = 0.0
        for weight, my_score, others in self.deals:
            win, sharing = 1, 1
            for (score, _, luck), stay_chance in zip(others, stay_chances):
                if luck < stay_chance:
                    if score > my_score:
                        win = 0
                        break
                    sharing += score == my_score
            won += weight * win / sharing
            total += weight
        self.equity = won / total if total else 0
        all_in = view.to_call >= view.stack
        realise = 1.0 if all_in else self.REALISE[view.street]
        return self.equity * realise * (view.pot + view.to_call) - view.to_call

    def _value_of_raise(self, view, raise_to):
        """Expected value of raising, or None for a huge bluff we have no evidence for."""
        added = raise_to - view.my_bet
        pot_fraction = (added - view.to_call) / max(1, view.pot + view.to_call)
        callers, bonus, needs_evidence = [], 0.0, False
        for name, bet, stack, _ in view.live:
            if stack == 0:  # already all in, so they cannot fold
                callers.append((1.0, [1.0] * STRENGTH_BINS, 0, bet))
                continue
            model, cost = self.models[name], min(stack, raise_to - bet)
            invested = has_raised(view.history, name, view.street)
            size = cost / max(1, view.pot + added - cost)
            their_phase = phase(view.street, stack + bet, view.bb, view.players)
            evidence = model.evidence(view.street, size, their_phase)
            if view.street and pot_fraction > OVERBET and evidence < 12:
                needs_evidence = True
            fold_chance = model.fold_chance(view.street, size, invested, their_phase)
            likelihood = model.hand_likelihood(
                view.street > 0, "call", size_bucket(size) >= LARGE, their_phase, invested
            )
            callers.append((1 - fold_chance, likelihood, cost, bet + cost))
            if self.adapt:  # bets against players we know little about teach us something
                bonus += self.probe * view.bb / (1 + evidence) ** 0.5 / len(view.live)

        value = total = called = called_and_won = 0.0
        all_in = raise_to >= view.max_raise
        realise = 1.0 if all_in else self.REALISE_BET[view.street]
        for weight, my_score, others in self.deals:
            pot, win, sharing, any_call = view.pot + added, 1, 1, False
            highest = view.my_bet + view.to_call
            for (score, strength, luck), (call_chance, likelihood, cost, bet) in zip(
                others, callers
            ):
                if luck < call_chance * likelihood[strength]:
                    any_call = True
                    pot += cost
                    highest = max(highest, bet)
                    if score > my_score:
                        win = 0
                    sharing += score == my_score
            total += weight
            if any_call:
                returned = max(0, raise_to - highest)  # chips nobody could match come back
                result = win / sharing * realise * (pot - returned) - (added - returned)
                if win:
                    called_and_won += weight / sharing
                called += weight
            else:
                result = view.pot
            value += weight * result
        if not total:
            return None
        if needs_evidence and called and called_and_won / called < 0.5:
            return None
        return value / total + bonus - self.RISK * added
