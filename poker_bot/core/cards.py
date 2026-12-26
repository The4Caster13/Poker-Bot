"""Cards, hand evaluation and hand strength.

A card is a number from 0 to 51: rank = card // 4 (0 is a deuce, 12 an ace), suit = card % 4.
"""

from __future__ import annotations

import random
from bisect import bisect_left, bisect_right
from functools import lru_cache
from itertools import combinations

RANKS = "23456789TJQKA"
SUITS = "cdhs"
DECK = range(52)


def card(name):
    """'As' -> 51"""
    return RANKS.index(name[0]) * 4 + SUITS.index(name[1])


def card_name(number):
    """51 -> 'As'"""
    return RANKS[number // 4] + SUITS[number % 4]


# ---------------------------------------------------------------- scoring a hand
# Hand categories, from worst to best.
HIGH_CARD, PAIR, TWO_PAIR, TRIPS, STRAIGHT, FLUSH, FULL_HOUSE, QUADS, STRAIGHT_FLUSH = range(9)


def _straight_top(ranks):
    """Rank of the highest card of a straight, or 0 if there is none."""
    mask = 0
    for rank in ranks:
        mask |= 1 << (rank + 1)
    if mask >> 13 & 1:
        mask |= 1  # an ace also plays low
    for top in range(13, 3, -1):
        if (mask >> (top - 4)) & 0b11111 == 0b11111:
            return top
    return 0


def _pack(category, ranks):
    """Combine the category and up to five ranks into one number that sorts correctly."""
    score = category
    for i in range(5):
        score = score * 16 + (ranks[i] + 1 if i < len(ranks) else 0)
    return score


def _score_without_flush(counts):
    """Score a hand from how many cards it has of each rank."""
    groups = sorted(((n, rank) for rank, n in enumerate(counts) if n), reverse=True)
    ranks = [rank for rank in range(12, -1, -1) if counts[rank]]
    most, best = groups[0]
    second, second_rank = groups[1] if len(groups) > 1 else (0, None)
    others = [rank for rank in ranks if rank != best]

    if most == 4:
        return _pack(QUADS, [best, max(others)])
    if most == 3 and second >= 2:
        return _pack(FULL_HOUSE, [best, second_rank])
    straight = _straight_top(ranks)
    if straight:
        return _pack(STRAIGHT, [straight])
    if most == 3:
        return _pack(TRIPS, [best] + others[:2])
    if most == 2 and second == 2:
        kicker = max(rank for rank in others if rank != second_rank)
        return _pack(TWO_PAIR, [best, second_rank, kicker])
    if most == 2:
        return _pack(PAIR, [best] + others[:3])
    return _pack(HIGH_CARD, ranks[:5])


# Adding up one number per card gives a key that holds the count of every rank in its low
# 32 bits (as digits in base 5) and the count of every suit above that, 4 bits each. The suit
# counts start at 3, so five cards of a suit switch on that suit's highest bit.
_RANK_BITS = (1 << 32) - 1
_START = sum(3 << (32 + 4 * suit) for suit in range(4))
_FLUSH_BITS = sum(8 << (32 + 4 * suit) for suit in range(4))
_CARD_KEYS = [5 ** (c // 4) + (1 << (32 + 4 * (c % 4))) for c in DECK]


def _build_score_table():
    """Scores for every combination of ranks in 5, 6 or 7 cards, ignoring flushes."""
    table, counts = {}, [0] * 13

    def fill(rank, cards_left, key):
        if cards_left == 0:
            table[key] = _score_without_flush(counts)
            return
        if rank == 13:
            return
        for n in range(min(4, cards_left) + 1):
            counts[rank] = n
            fill(rank + 1, cards_left - n, key + n * 5**rank)
        counts[rank] = 0

    for size in (5, 6, 7):
        fill(0, size, 0)
    return table


_SCORES = _build_score_table()


def evaluate(cards):
    """Score 5, 6 or 7 cards. Higher is better, and equal hands get equal scores."""
    key = _START
    for c in cards:
        key += _CARD_KEYS[c]
    if key & _FLUSH_BITS:
        for suit in range(4):
            ranks = sorted((c // 4 for c in cards if c % 4 == suit), reverse=True)
            if len(ranks) >= 5:
                straight = _straight_top(ranks)
                return _pack(STRAIGHT_FLUSH, [straight]) if straight else _pack(FLUSH, ranks[:5])
    return _SCORES[key & _RANK_BITS]


# ---------------------------------------------------------------- hand strength
STARTING_HAND_DEALS = 700


def _starting_hand(hole):
    """The type of a starting hand, such as ace-king suited: (high rank, low rank, suited)."""
    high, low = hole
    if high // 4 < low // 4:
        high, low = low, high
    return high // 4, low // 4, high % 4 == low % 4


def _rank_starting_hands():
    """Share of all starting hands that each type beats, from all-ins against a random hand."""
    rng, wins = random.Random(7), {}
    for high in range(13):
        for low in range(high + 1):
            for suited in (False,) if high == low else (False, True):
                hole = (high * 4, low * 4 + (0 if suited else 1))
                deck = [c for c in DECK if c not in hole]
                won = 0
                for _ in range(STARTING_HAND_DEALS):
                    dealt = rng.sample(deck, 7)  # two for the opponent, five for the board
                    mine, theirs = evaluate([*hole, *dealt[2:]]), evaluate(dealt)
                    won += (mine > theirs) + 0.5 * (mine == theirs)
                wins[high, low, suited] = won
    everyone = sorted(wins[_starting_hand(hole)] for hole in combinations(DECK, 2))
    return {hand: _share_beaten(everyone, won) for hand, won in wins.items()}


def _share_beaten(ordered, value):
    """Share of the ordered values that are below this one, counting ties as half."""
    return (bisect_left(ordered, value) + bisect_right(ordered, value)) / (2 * len(ordered))


STARTING_HANDS = _rank_starting_hands()


@lru_cache(maxsize=256)
def _all_scores(board):
    """The scores of every possible hand on this board, in order."""
    unseen = [c for c in DECK if c not in board]
    return sorted(evaluate((*board, *hole)) for hole in combinations(unseen, 2))


def percentile(hole, board):
    """Hand strength: the share of all possible hands this one beats right now (0 to 1)."""
    if not board:
        return STARTING_HANDS[_starting_hand(hole)]
    return _share_beaten(_all_scores(board), evaluate((*board, *hole)))


STRENGTH_BINS = 10


@lru_cache(maxsize=64)
def _bins_seen(board):
    return {}


def strength_bin(hole, board):
    """Hand strength in tenths: 0 is the weakest tenth of hands, 9 the strongest."""
    seen = _bins_seen(board)
    found = seen.get(hole)
    if found is None:
        tenth = int(percentile(hole, board) * STRENGTH_BINS)
        found = seen[hole] = min(STRENGTH_BINS - 1, tenth)
    return found
