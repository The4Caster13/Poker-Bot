"""Cards, hand evaluation and hand strength.

A card is a number from 0 to 51: rank = card // 4 (0 is a deuce, 12 an ace), suit = card % 4.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from functools import lru_cache
from itertools import combinations

RANKS = "23456789TJQKA"
SUITS = "cdhs"
DECK = range(52)


def card(name):
    """'As' -> 51"""
    return RANKS.index(name[0]) * 4 + SUITS.index(name[1])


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
    second, second_rank = groups[1]
    others = [rank for rank in ranks if rank != best]

    if most == 4:
        return _pack(QUADS, [best, others[0]])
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


class _Scores(dict):
    """Scores ignoring flushes, by rank key. Each is worked out the first time it is needed."""

    def __missing__(self, key):
        score = self[key] = _score_without_flush([key // 5**rank % 5 for rank in range(13)])
        return score


# Adding up one number per card gives a key that holds the count of every rank in its low
# 32 bits (as digits in base 5) and the count of every suit above that, 4 bits each. The suit
# counts start at 3, so five cards of a suit switch on that suit's highest bit.
RANK_BITS = (1 << 32) - 1
FLUSH_BITS = sum(8 << (32 + 4 * suit) for suit in range(4))
CARD_KEYS = [5 ** (c // 4) + (1 << (32 + 4 * (c % 4))) for c in DECK]
SCORES = _Scores()
_NO_CARDS = sum(3 << (32 + 4 * suit) for suit in range(4))


def key_of(cards):
    return _NO_CARDS + sum(CARD_KEYS[c] for c in cards)


def flush_score(cards):
    """Score 5 to 7 cards that hold a flush."""
    for suit in range(4):
        ranks = sorted((c // 4 for c in cards if c % 4 == suit), reverse=True)
        if len(ranks) >= 5:
            straight = _straight_top(ranks)
            return _pack(STRAIGHT_FLUSH, [straight]) if straight else _pack(FLUSH, ranks[:5])


def evaluate(board, hole, board_key):
    """Score 5 to 7 cards. Higher is better, and equal hands get equal scores.

    board_key is key_of(board), which callers work out once for many hands.
    """
    key = board_key + CARD_KEYS[hole[0]] + CARD_KEYS[hole[1]]
    if key & FLUSH_BITS:
        return flush_score((*board, *hole))
    return SCORES[key & RANK_BITS]


# ---------------------------------------------------------------- hand strength
# How each starting hand ranks, from 700 all-ins against a random hand. Divided by 2652, it is the
# share of all starting hands that it beats. Rows and columns run from deuce to ace: suited hands
# are at [high][low], the others at [low][high].
_STARTING_HANDS = (
    (1414, 36, 108, 156, 12, 84, 364, 468, 568, 1020, 1220, 1548, 1716),  # 2
    (204, 1602, 60, 324, 220, 188, 252, 620, 524, 680, 1148, 1636, 1956),  # 3
    (340, 380, 2090, 396, 276, 132, 420, 300, 876, 1116, 1284, 1548, 1924),  # 4
    (348, 680, 484, 2274, 836, 444, 740, 788, 876, 812, 1332, 1464, 2056),  # 5
    (508, 716, 540, 920, 2454, 596, 764, 920, 1184, 1020, 1584, 2016, 2192),  # 6
    (172, 236, 636, 700, 956, 2546, 652, 1060, 1088, 1252, 1432, 1892, 2136),  # 7
    (496, 496, 876, 968, 1020, 1132, 2574, 1308, 1368, 1368, 1772, 1668, 2488),  # 8
    (568, 548, 944, 980, 988, 968, 1492, 2586, 1740, 1492, 1860, 2168, 2292),  # 9
    (708, 724, 944, 1088, 1512, 1520, 1400, 1844, 2610, 1988, 2090, 2224, 2372),  # T
    (1164, 1184, 1448, 1268, 1400, 1684, 1908, 2120, 2036, 2598, 1808, 2320, 2512),  # J
    (1236, 1620, 1204, 1756, 1836, 1808, 1828, 1788, 2256, 2240, 2622, 2348, 2428),  # Q
    (1652, 1612, 1700, 1876, 1692, 1956, 2056, 2320, 2444, 2564, 2388, 2634, 2404),  # K
    (1956, 2112, 2016, 2208, 2264, 2248, 2472, 2152, 2536, 2464, 2556, 2528, 2646),  # A
)


def starting_strength(hole):
    """The share of all starting hands that this one beats (0 to 1)."""
    low, high = sorted(hole)
    if low % 4 == high % 4:
        low, high = high, low
    return _STARTING_HANDS[low // 4][high // 4] / 2652


STRENGTH_BINS = 10


@lru_cache(maxsize=16)
def strength_bins(board):
    """Strength of every possible hand on this board, in tenths: 0 is the weakest, 9 the best."""
    holes = list(combinations([c for c in DECK if c not in board], 2))
    if board:
        board_key = key_of(board)
        scores = [evaluate(board, hole, board_key) for hole in holes]
        ordered = sorted(scores)
        beaten = {  # ties count as half
            score: (bisect_left(ordered, score) + bisect_right(ordered, score)) / (2 * len(ordered))
            for score in set(scores)
        }
        strengths = [beaten[score] for score in scores]
    else:
        strengths = [starting_strength(hole) for hole in holes]

    bins = {}
    for (first, second), strength in zip(holes, strengths):
        tenth = min(STRENGTH_BINS - 1, int(strength * STRENGTH_BINS))
        bins[first, second] = bins[second, first] = tenth
    return bins
