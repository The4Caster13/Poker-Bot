"""How the bot decides.

It starts from a cautious general guess, then learns how often each opponent folds to each bet
size and what they hold when they bet or call. For every decision it imagines many ways the
hand could finish and picks the action with the best expected value against those opponents.
At a table of FULL_TABLE or more, it plays fixed starting hands before the flop instead.

It only uses public information: actions, plus cards shown at showdown.
"""

from __future__ import annotations

import random
from collections import defaultdict

from matthews_poker_bot.cards import (
    CARD_KEYS,
    DECK,
    FLUSH_BITS,
    RANK_BITS,
    SCORES,
    STRENGTH_BINS,
    flush_score,
    key_of,
    starting_strength,
    strength_bins,
)
from matthews_poker_bot.opponents import HANDS_PRIOR, LARGE, OpponentModel
from matthews_poker_bot.situation import has_raised, phase, size_bucket

# ---------------------------------------------------------------- settings
SAMPLES = 160  # ways to finish the hand it imagines per decision: more is stronger but slower
SIZES = (0.35, 0.7, 1.1, 2.0)  # bets it considers, as a share of the pot
RISK = 0.22  # charge on chips bet, for the risk of being re-raised
CURIOSITY = 0.5  # bonus for bets that would teach it something, in big blinds
MEMORY = 0.997  # how much old evidence still counts after each new action
FOLD_PRIOR = (0.35, 0.45, 0.52, 0.60)  # first guess: how often they fold to a small ... overbet
# Share of its equity it expects to win, by street.
REALISE = (0.80, 0.88, 0.94, 1.0)  # when calling
REALISE_BET = (0.80, 0.88, 0.94, 1.0)  # when betting

FULL_TABLE = 7  # players dealt in, from which it plays fixed starting hands before the flop
OPEN_AT = 0.59  # there, if nobody has raised, it raises hands stronger than this (0 to 1)

SHORT_STACK = 15  # big blinds: at or below this, moving all in is always considered
OVERBET = 1.6  # bets above this share of the pot need evidence before they can be a bluff

ALL_IN = 1e9  # as a bet size: more than anyone has
FOLD, CALL = ("fold", 0), ("call", 0)  # CALL also means check


class MatthewsPokerBot:
    def __init__(self, seed=None):
        self.samples = SAMPLES
        self.rng = random.Random(seed)
        self.opponents = defaultdict(lambda: OpponentModel(MEMORY, FOLD_PRIOR))

    def learn(self, me, actions, shown):
        """Learn from a finished hand. shown: the cards seen at showdown, by player."""
        for action in actions:
            if action.player != me:
                self.opponents[action.player].observe(action)
        for player, hole in shown.items():
            if player != me:
                self.opponents[player].reveal([a for a in actions if a.player == player], hole)

    def act(self, view):
        """Returns FOLD, CALL or ("raise", raise to)."""
        if view.street == 0 and view.players >= FULL_TABLE:
            return self._starting_hand_plan(view)

        deals = self._imagine_deals(view)
        best, best_value = FOLD, 0.0
        value = self._value_of_call(view, deals)
        if view.to_call == 0 or value > best_value:
            best, best_value = CALL, value
        for raise_to in self._raise_options(view):
            value = self._value_of_raise(view, deals, raise_to)
            if value is not None and value > best_value:
                best, best_value = ("raise", raise_to), value
        return best

    # ------------------------------------------------------------ fixed starting hands
    def _starting_hand_plan(self, view):
        strength = starting_strength(view.hole)
        if view.to_call + view.my_bet <= view.bb:  # nobody has raised
            if strength > OPEN_AT:
                return self._raise_by(view, 0.9)
            return CALL if view.to_call == 0 else FOLD
        bluff = 0.80 < strength < 0.84 and self.rng.random() < 0.35
        if strength > 0.95 or bluff:
            return self._raise_by(view, 1.0)
        if strength > 0.82 and view.to_call < 14 * view.bb:
            return CALL
        return FOLD

    @staticmethod
    def _raise_by(view, pot_fraction):
        if view.min_raise is None:
            return CALL
        extra = int(pot_fraction * (view.pot + view.to_call))
        raise_to = view.my_bet + view.to_call + extra
        return ("raise", max(view.min_raise, min(view.max_raise, raise_to)))

    # ------------------------------------------------------------ imagining the rest of the hand
    def _imagine_deals(self, view):
        """Deal the opponents hands and finish the board, many times.

        Each deal is (weight, our score, opponents), where the weight says how well the
        opponents' cards fit what they have done, and each opponent is
        (score, strength on the current board, a random number that decides if they stay in).
        """
        sample, chance = self.rng.sample, self.rng.random
        deck = [c for c in DECK if c not in view.hole and c not in view.board]
        board_left = 5 - len(view.board)
        cards_needed = board_left + 2 * len(view.live)
        clues = [self._clues(view, name) for name, *_ in view.live]
        strength_now, known_key = strength_bins(view.board), key_of(view.board)
        my_key = CARD_KEYS[view.hole[0]] + CARD_KEYS[view.hole[1]]

        # This is the busiest loop, so cards.evaluate() is written out here.
        deals = []
        for _ in range(self.samples):
            dealt = sample(deck, cards_needed)
            board, board_key = (*view.board, *dealt[:board_left]), known_key
            for c in dealt[:board_left]:
                board_key += CARD_KEYS[c]
            key = board_key + my_key
            if key & FLUSH_BITS:
                my_score = flush_score((*board, *view.hole))
            else:
                my_score = SCORES[key & RANK_BITS]

            weight, others, position = 1.0, [], board_left
            for their_clues in clues:
                first, second = hole = (dealt[position], dealt[position + 1])
                position += 2
                for strength_then, likelihood in their_clues:
                    weight *= likelihood[strength_then[hole]]
                key = board_key + CARD_KEYS[first] + CARD_KEYS[second]
                if key & FLUSH_BITS:
                    score = flush_score((*board, first, second))
                else:
                    score = SCORES[key & RANK_BITS]
                others.append((score, strength_now[hole], chance()))
            deals.append((weight, my_score, others))
        return deals

    def _clues(self, view, name):
        """What an opponent's actions this hand say, as (strength of every hand on the board at
        the time, how likely each strength is)."""
        model = self.opponents[name]
        return [
            (
                strength_bins(a.board),
                model.hand_likelihood(
                    a.street > 0, a.kind, size_bucket(a.size) >= LARGE, a.phase, a.invested
                ),
            )
            for a in view.history
            if a.player == name and a.kind in HANDS_PRIOR
        ]

    # ------------------------------------------------------------ expected values
    def _value_of_call(self, view, deals):
        """Expected value of calling or checking."""
        # Players still to act may fold behind us, so they only sometimes compete.
        stay_chances = []
        for name, bet, stack in view.live:
            owes = view.to_call + view.my_bet - bet
            if owes <= 0 or stack == 0:
                stay_chances.append(1.0)
                continue
            fold_chance = self.opponents[name].fold_chance(
                view.street,
                owes / max(1, view.pot + view.to_call - owes),
                has_raised(view.history, name, view.street),
                phase(view.street, stack + bet, view.bb, view.players),
            )
            stay_chances.append(1 - fold_chance)

        won = total = 0.0
        for weight, my_score, others in deals:
            win, sharing = 1, 1
            for (score, _, luck), stay_chance in zip(others, stay_chances):
                if luck < stay_chance:
                    if score > my_score:
                        win = 0
                        break
                    sharing += score == my_score
            won += weight * win / sharing
            total += weight
        equity = won / total if total else 0
        # No more betting is possible if we, or all our opponents, have no chips left.
        all_in = view.to_call >= view.stack or all(stack == 0 for _, _, stack in view.live)
        realise = 1.0 if all_in else REALISE[view.street]
        return equity * realise * (view.pot + view.to_call) - view.to_call

    def _raise_options(self, view):
        """The different amounts worth considering, as legal "raise to" totals."""
        if view.min_raise is None:
            return []
        sizes = SIZES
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

    def _value_of_raise(self, view, deals, raise_to):
        """Expected value of raising, or None for a huge bluff we have no evidence for."""
        added = raise_to - view.my_bet
        pot_fraction = (added - view.to_call) / max(1, view.pot + view.to_call)
        callers, bonus, needs_evidence = [], 0.0, False
        for name, bet, stack in view.live:
            if stack == 0:  # already all in, so they cannot fold
                callers.append(([1.0] * STRENGTH_BINS, 0, bet))
                continue
            model, cost = self.opponents[name], min(stack, raise_to - bet)
            invested = has_raised(view.history, name, view.street)
            size = cost / max(1, view.pot + added - cost)
            their_phase = phase(view.street, stack + bet, view.bb, view.players)
            evidence = model.evidence(view.street, size, their_phase)
            if view.street and pot_fraction > OVERBET and evidence < 12:
                needs_evidence = True
            call_chance = 1 - model.fold_chance(view.street, size, invested, their_phase)
            likelihood = model.hand_likelihood(
                view.street > 0, "call", size_bucket(size) >= LARGE, their_phase, invested
            )
            callers.append(([call_chance * x for x in likelihood], cost, bet + cost))
            # Bets against players we know little about teach us something.
            bonus += CURIOSITY * view.bb / (1 + evidence) ** 0.5 / len(view.live)

        value = total = called = called_and_won = 0.0
        all_in = raise_to >= view.max_raise
        realise = 1.0 if all_in else REALISE_BET[view.street]
        for weight, my_score, others in deals:
            pot, win, sharing, any_call = view.pot + added, 1, 1, False
            highest = view.my_bet + view.to_call
            for (score, strength, luck), (call_chances, cost, bet) in zip(others, callers):
                if luck < call_chances[strength]:
                    any_call = True
                    pot += cost
                    if bet > highest:
                        highest = bet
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
        return value / total + bonus - RISK * added
