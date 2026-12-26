"""What Dissector believes about one opponent, learned from their actions and shown cards."""

from __future__ import annotations

from collections import defaultdict

from poker_bot.core.cards import STRENGTH_BINS, strength_bin
from poker_bot.core.game_view import size_bucket

# Starting guesses, used until there is enough evidence.
FOLD_PRIOR = (0.35, 0.45, 0.52, 0.60)  # how often they fold to a small ... overbet
HANDS_PRIOR = {  # how strong their hand is when they do this, from the weakest tenth to the best
    "raise": (0.05, 0.05, 0.05, 0.05, 0.06, 0.07, 0.10, 0.14, 0.19, 0.24),
    "call": (0.02, 0.04, 0.06, 0.07, 0.11, 0.13, 0.16, 0.16, 0.14, 0.11),
    "check": (0.12, 0.12, 0.12, 0.12, 0.11, 0.11, 0.10, 0.08, 0.07, 0.05),
}
LARGE = 2  # size_bucket() from which a bet counts as big

# Noticing a change of style: compare this many recent actions with what the model expects.
DRIFT_WINDOW = 60
DRIFT_LIMIT = 4  # standard deviations
KEEP_AFTER_DRIFT = 0.15


class OpponentModel:
    """Counts what one opponent does. Old evidence fades a little with every new action."""

    def __init__(self, decay=0.997, fold_prior=FOLD_PRIOR):
        self.decay, self.fold_prior = decay, fold_prior
        self.folds = defaultdict(lambda: [0.0, 0.0])  # [folds, chances]
        self.raises = defaultdict(lambda: [0.0, 0.0])  # [raises, chances]
        self.hands = defaultdict(lambda: [0.0] * STRENGTH_BINS)  # hands shown, by strength
        self.recent = []  # recent surprises: (actual - expected, variance)
        self.resets, self.seen = 0, 0

    # ------------------------------------------------------------ learning
    def _count(self, cell, happened):
        cell[0] = cell[0] * self.decay + happened
        cell[1] = cell[1] * self.decay + 1

    def observe(self, action):
        """Learn from something they did."""
        self.seen += 1
        postflop, raised = action.street > 0, action.kind == "raise"
        self._count(self.raises[postflop, action.facing], raised)
        if not postflop:
            situation = (action.phase, action.invested)
            self._count(self.raises[("pre", *situation)], raised)
            self._count(self.raises[("in", *situation)], action.kind != "fold")
        if action.facing:
            size = size_bucket(action.size)
            for key in (
                (postflop,),
                (postflop, size, action.invested),
                (action.street, size, action.invested, action.phase),
            ):
                self._count(self.folds[key], action.kind == "fold")
        if postflop:
            self._check_for_drift(action)

    def _check_for_drift(self, action):
        """If their recent play after the flop stops matching the model, trust the model less."""
        chances = self.raises[True, action.facing][1]
        expected = self.raise_rate(True, action.facing)
        if chances < DRIFT_WINDOW:
            return
        self.recent.append(((action.kind == "raise") - expected, expected * (1 - expected)))
        if len(self.recent) < DRIFT_WINDOW:
            return
        self.recent = self.recent[-DRIFT_WINDOW:]
        surprise = sum(gap for gap, _ in self.recent)
        spread = (sum(variance for _, variance in self.recent) + 1e-6) ** 0.5
        if abs(surprise / spread) > DRIFT_LIMIT:
            for table in (self.folds, self.raises, self.hands):
                for cell in table.values():
                    cell[:] = [x * KEEP_AFTER_DRIFT for x in cell]
            self.recent, self.resets = [], self.resets + 1

    def reveal(self, actions, hole):
        """Learn what they held each time they acted, once their cards are shown."""
        for action in actions:
            if action.kind == "fold":
                continue
            strength = strength_bin(hole, action.board)
            key = (action.street > 0, action.kind, size_bucket(action.size) >= LARGE)
            for k in (key, key[:2]):
                cell = self.hands[k]
                cell[:] = [x * self.decay for x in cell]
                cell[strength] += 1

    # ------------------------------------------------------------ predicting
    def raise_rate(self, postflop, facing):
        raised, chances = self.raises[postflop, facing]
        return (raised + 2) / (chances + 8)

    def fold_chance(self, street, pot_fraction, invested, phase=""):
        """How likely they are to fold to a bet. Starts general, then gets more specific."""
        size, postflop = size_bucket(pot_fraction), street > 0
        if postflop:
            chance = self.fold_prior[size] - (0.12 if invested else 0)
        else:
            chance = 0.4 if invested else 0.68

        folded, chances = self.folds[(postflop,)]
        chance += ((folded + chance * 10) / (chances + 10) - chance) * 0.7  # overall tendency
        for key, weight in (
            ((postflop, size, invested), 8),
            ((street, size, invested, phase), 12),
        ):
            folded, chances = self.folds[key]
            chance = (folded + chance * weight) / (chances + weight)
        return min(0.97, max(0.02, chance))

    def evidence(self, street, pot_fraction, phase=""):
        """How often we have seen them face a bet like this."""
        return self.folds[street, size_bucket(pot_fraction), False, phase][1]

    def _preflop_guess(self, kind, phase, invested):
        """Someone who raises 15% of hands is mostly raising the top 15%."""
        general = HANDS_PRIOR[kind]
        raised, chances = self.raises["pre", phase, invested]
        played, _ = self.raises["in", phase, invested]
        if chances < 15 or kind == "check":
            return general
        raises, plays = (raised + 1) / (chances + 6), (played + 2) / (chances + 6)
        if kind == "raise":
            low, high = 1 - raises, 1.0
        else:
            low, high = 1 - max(plays, raises + 0.03), 1 - raises * 0.6
        width = max(high - low, 0.02)
        in_range = [
            max(0.0, min(high, (i + 1) / STRENGTH_BINS) - max(low, i / STRENGTH_BINS)) / width
            for i in range(STRENGTH_BINS)
        ]
        trust = 0.8 * chances / (chances + 20)
        return [trust * r + (1 - trust) * g for r, g in zip(in_range, general)]

    def hand_likelihood(self, postflop, kind, big, phase="", invested=False):
        """How much likelier each strength bin is, given this action (1 = tells us nothing)."""
        share = HANDS_PRIOR[kind] if postflop else self._preflop_guess(kind, phase, invested)
        for key, weight in (((postflop, kind), 8), ((postflop, kind, big), 10)):
            shown = self.hands[key]
            total = sum(shown)
            share = [
                (shown[i] + share[i] * weight) / (total + weight) for i in range(STRENGTH_BINS)
            ]
        return [x * STRENGTH_BINS for x in share]

    # ------------------------------------------------------------ explaining
    def report(self):
        """A readable summary of how they play after the flop."""
        folded, chances = self.folds[(True,)]
        folds = (folded + 4.5) / (chances + 10)
        bets, raises = self.raise_rate(True, False), self.raise_rate(True, True)
        big_bets = self.hand_likelihood(True, "raise", True)
        weak = sum(big_bets[:6]) / STRENGTH_BINS
        strong = sum(big_bets[8:]) / STRENGTH_BINS

        leaks = [
            advice
            for found, advice in (
                (folds > 0.55, "over-folds: bluff more"),
                (folds < 0.35, "calls too much: stop bluffing, value bet bigger"),
                (bets > 0.55, "bets too often: call down lighter"),
                (bets < 0.25, "passive: respect its bets"),
                (strong > 0.6, "big bets are nearly always strong: fold more"),
                (weak > 0.4, "big bets are often weak: call more"),
            )
            if found
        ]
        return dict(
            fold_to_bet=round(folds, 2),
            bets_when_checked_to=round(bets, 2),
            raises_vs_bet=round(raises, 2),
            big_bet_weak=round(weak, 2),
            big_bet_strong=round(strong, 2),
            actions_seen=self.seen,
            resets=self.resets,
            leaks=leaks or ["no clear leak"],
        )
