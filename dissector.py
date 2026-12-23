"""Dissector: an opponent-modelling no-limit hold'em bot for PokerKit simulations.

It starts from a cautious generic model, probes each opponent, learns how often they
fold to each bet size and what they hold when they bet or call, then picks the action
with the best estimated EV against those specific opponents.

It only uses public information: actions, plus cards shown at showdown. Standard library only.
  pokerkit_table.py  plays it on PokerKit
  arena_bot.py       plays it in the socket arena
"""
from __future__ import annotations      # keeps this file working on Python 3.8+

import random
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations

# ---------------------------------------------------------------- cards / evaluator
# Card = int 0..51, rank = c // 4 (0 = deuce), suit = c % 4.
RANKS, SUITS = "23456789TJQKA", "cdhs"
def card(s): return RANKS.index(s[0]) * 4 + SUITS.index(s[1])

_LOW = (1 << 32) - 1
_BASE = sum(3 << (32 + 4 * s) for s in range(4))
_FLUSH = sum(8 << (32 + 4 * s) for s in range(4))
VAL = [5 ** (c // 4) + (1 << (32 + 4 * (c % 4))) for c in range(52)]

def _straight(ranks):
    m = 0
    for r in ranks: m |= 1 << (r + 1)
    if m >> 13 & 1: m |= 1                      # ace also plays low
    for hi in range(13, 3, -1):
        if (m >> (hi - 4)) & 31 == 31: return hi
    return 0

def _pack(cat, rs):
    v = cat
    for i in range(5): v = v * 16 + (rs[i] + 1 if i < len(rs) else 0)
    return v

def _rank_value(cnt):
    by = sorted(((n, r) for r, n in enumerate(cnt) if n), reverse=True)
    rs = [r for r in range(12, -1, -1) if cnt[r]]
    n0, r0 = by[0]
    if n0 == 4: return _pack(7, [r0, max(r for r in rs if r != r0)])
    if n0 == 3 and len(by) > 1 and by[1][0] >= 2: return _pack(6, [r0, by[1][1]])
    st = _straight(rs)
    if st: return _pack(4, [st])
    if n0 == 3: return _pack(3, [r0] + [r for r in rs if r != r0][:2])
    if n0 == 2 and len(by) > 1 and by[1][0] == 2:
        p = [r0, by[1][1]]
        return _pack(2, p + [max(r for r in rs if r not in p)])
    if n0 == 2: return _pack(1, [r0] + [r for r in rs if r != r0][:3])
    return _pack(0, rs[:5])

def _build():
    table, cnt = {}, [0] * 13
    def rec(r, left, key):
        if left == 0: table[key] = _rank_value(cnt); return
        if r == 13: return
        for n in range(min(4, left) + 1):
            cnt[r] = n
            rec(r + 1, left - n, key + n * 5 ** r)
        cnt[r] = 0
    for size in (5, 6, 7): rec(0, size, 0)
    return table
TABLE = _build()

def evaluate(cards):
    """Higher is better. Works for 5, 6 or 7 cards."""
    t = _BASE
    for c in cards: t += VAL[c]
    if t & _FLUSH:
        for s in range(4):
            fl = sorted((c // 4 for c in cards if c % 4 == s), reverse=True)
            if len(fl) >= 5:
                st = _straight(fl)
                return _pack(8, [st]) if st else _pack(5, fl[:5])
    return TABLE[t & _LOW]

def _preflop_table():
    rng, score = random.Random(7), {}
    for a in range(13):
        for b in range(a + 1):
            for suited in ((False,) if a == b else (False, True)):
                h = (a * 4, b * 4 + (0 if suited else 1))
                deck = [c for c in range(52) if c not in h]
                w = 0
                for _ in range(700):
                    d = rng.sample(deck, 7)
                    x, y = evaluate([*h, *d[2:]]), evaluate(d)
                    w += (x > y) + .5 * (x == y)
                score[a, b, suited] = w
    combos = sorted(score[_cls(h)] for h in combinations(range(52), 2))
    return {k: (bisect_left(combos, v) + bisect_right(combos, v)) / 2652 for k, v in score.items()}
def _cls(h):
    a, b = h
    if a // 4 < b // 4: a, b = b, a
    return a // 4, b // 4, a % 4 == b % 4
PREFLOP = _preflop_table()

@lru_cache(maxsize=256)
def _board_scores(board):
    rest = [c for c in range(52) if c not in board]
    return sorted(evaluate((*board, *h)) for h in combinations(rest, 2))

def percentile(hole, board):
    """Share of all hands this one currently beats (0..1)."""
    if not board: return PREFLOP[_cls(hole)]
    s, v = _board_scores(board), evaluate((*board, *hole))
    return (bisect_left(s, v) + bisect_right(s, v)) / (2 * len(s))

BINS = 10
@lru_cache(maxsize=64)
def _bins(board): return {}
def strength_bin(hole, board):
    cache = _bins(board)
    b = cache.get(hole)
    if b is None: b = cache[hole] = min(BINS - 1, int(percentile(hole, board) * BINS))
    return b

# ---------------------------------------------------------------- table interface
def phase(street, chips, bb, players):
    """Preflop play changes with short stacks and few players, so learn those separately."""
    if street: return ""
    return ("short" if chips <= 12 * bb else "deep") + ("-few" if players <= 3 else "-full")

@dataclass
class Action:
    player: str
    street: int            # 0 preflop, 1 flop, 2 turn, 3 river
    kind: str              # fold / check / call / raise
    size: float            # bet or bet faced, as a fraction of the pot
    board: tuple
    facing: bool           # was there a bet to call?
    invested: bool         # had they already bet or raised this street?
    phase: str = ""        # see phase()

@dataclass
class View:
    me: str
    hole: tuple
    board: tuple
    street: int
    pot: int               # everything in the middle, including current bets
    to_call: int           # already capped by our stack
    my_bet: int            # our chips in front of us this street
    stack: int             # chips behind
    min_raise: int | None  # smallest legal "raise to", None if raising is illegal
    max_raise: int | None
    bb: int
    live: list             # opponents still in: (name, bet_this_street, stack, acted)
    history: list          # Actions this hand
    players: int = 4       # how many were dealt in

# ---------------------------------------------------------------- opponent model
def size_bucket(x): return 0 if x <= .45 else 1 if x <= .85 else 2 if x <= 1.6 else 3
FOLD_PRIOR = (.35, .45, .52, .60)
SHAPE_PRIOR = {"raise": (.05, .05, .05, .05, .06, .07, .10, .14, .19, .24),
               "call": (.02, .04, .06, .07, .11, .13, .16, .16, .14, .11),
               "check": (.12, .12, .12, .12, .11, .11, .10, .08, .07, .05)}

class OpponentModel:
    """Everything the bot believes about one opponent. Old evidence fades."""
    def __init__(self, decay=.997):
        self.decay = decay
        self.folds = defaultdict(lambda: [0., 0.])          # [folds, chances]
        self.shape = defaultdict(lambda: [0.] * BINS)       # hands shown, by strength
        self.freq = defaultdict(lambda: [0., 0.])           # [raises, chances]
        self.recent, self.resets, self.seen = [], 0, 0

    def _bump(self, cell, hit):
        cell[0] = cell[0] * self.decay + hit
        cell[1] = cell[1] * self.decay + 1

    def observe(self, a):
        self.seen += 1
        post = a.street > 0
        raised = a.kind == "raise"
        self._bump(self.freq[post, a.facing], raised)
        if not post:
            self._bump(self.freq["pre", a.phase, a.invested], raised)
            self._bump(self.freq["in", a.phase, a.invested], a.kind != "fold")
        if a.facing:
            f, b = a.kind == "fold", size_bucket(a.size)
            for k in ((post,), (post, b, a.invested), (a.street, b, a.invested, a.phase)):
                self._bump(self.folds[k], f)
        if post: self._drift(a)

    def _drift(self, a):
        """If the last 60 postflop actions stop matching the model, distrust the model."""
        n, p = self.freq[True, a.facing][1], self.rate(True, a.facing)
        if n < 60: return
        self.recent.append(((a.kind == "raise") - p, p * (1 - p)))
        if len(self.recent) < 60: return
        self.recent = self.recent[-60:]
        z = sum(d for d, _ in self.recent) / (sum(v for _, v in self.recent) + 1e-6) ** .5
        if abs(z) > 4:
            for table in (self.folds, self.freq, self.shape):
                for cell in table.values(): cell[:] = [x * .15 for x in cell]
            self.recent, self.resets = [], self.resets + 1

    def reveal(self, actions, hole):
        for a in actions:
            if a.kind == "fold": continue
            b = strength_bin(hole, a.board)
            k = (a.street > 0, a.kind, size_bucket(a.size) >= 2)
            for key in (k, k[:2]):
                cell = self.shape[key]
                cell[:] = [x * self.decay for x in cell]
                cell[b] += 1

    def rate(self, post, facing):
        r, n = self.freq[post, facing]
        return (r + 2) / (n + 8)

    def fold_prob(self, street, frac, invested, ph=""):
        b, post = size_bucket(frac), street > 0
        f, n = self.folds[(post,)]
        p = FOLD_PRIOR[b] - (.12 if invested else 0) if post else .4 if invested else .68
        p += ((f + p * 10) / (n + 10) - p) * .7               # overall tendency
        for k, w in (((post, b, invested), 8), ((street, b, invested, ph), 12)):
            f, n = self.folds[k]
            p = (f + p * w) / (n + w)
        return min(.97, max(.02, p))

    def evidence(self, street, frac, ph=""): return self.folds[street, size_bucket(frac), False, ph][1]

    def _preflop_prior(self, kind, ph, invested):
        """Someone who raises 15% of hands is mostly raising the top 15%."""
        base = SHAPE_PRIOR[kind]
        (r, n), (c, _) = self.freq["pre", ph, invested], self.freq["in", ph, invested]
        if n < 15 or kind == "check": return base
        raises, plays = (r + 1) / (n + 6), (c + 2) / (n + 6)
        lo, hi = (1 - raises, 1.) if kind == "raise" else (1 - max(plays, raises + .03), 1 - raises * .6)
        width = max(hi - lo, .02)
        top = [max(0., min(hi, (i + 1) / BINS) - max(lo, i / BINS)) / width for i in range(BINS)]
        w = .8 * n / (n + 20)
        return [w * t + (1 - w) * b for t, b in zip(top, base)]

    def density(self, post, kind, big, ph="", invested=False):
        """How much likelier each strength bin is, given this action (1 = no info)."""
        p = SHAPE_PRIOR[kind] if post else self._preflop_prior(kind, ph, invested)
        for k, w in (((post, kind), 8), ((post, kind, big), 10)):
            c = self.shape[k]; n = sum(c)
            p = [(c[i] + p[i] * w) / (n + w) for i in range(BINS)]
        return [x * BINS for x in p]

    # ---- human-readable read on the opponent
    def report(self):
        f, n = self.folds[(True,)]
        fold = (f + 4.5) / (n + 10)
        agg, agg_vs = self.rate(True, False), self.rate(True, True)
        big = self.density(True, "raise", True)
        weak, strong = sum(big[:6]) / BINS, sum(big[8:]) / BINS
        leaks = []
        if fold > .55: leaks.append("over-folds: bluff more")
        if fold < .35: leaks.append("calls too much: stop bluffing, value bet bigger")
        if agg > .55: leaks.append("bets too often: call down lighter")
        if agg < .25: leaks.append("passive: respect its bets")
        if strong > .6: leaks.append("big bets are nearly always strong: fold more")
        if weak > .4: leaks.append("big bets are often weak: call more")
        return dict(fold_to_bet=round(fold, 2), bets_when_checked_to=round(agg, 2),
                    raises_vs_bet=round(agg_vs, 2), big_bet_weak=round(weak, 2),
                    big_bet_strong=round(strong, 2), actions_seen=self.seen,
                    resets=self.resets, leaks=leaks or ["no clear leak"])

# ---------------------------------------------------------------- the bot
class Dissector:
    SIZES = (.35, .7, 1.1, 2.0)
    REALISE = (.80, .88, .94, 1.0)    # share of raw equity we expect to win, by street
    REALISE_BET = (.80, .88, .94, 1.0)  # same, when we have the initiative
    RISK = .22                        # charge on chips bet, for being re-raised

    def __init__(self, name="Dissector", samples=260, adapt=True, probe=.5, seed=None):
        self.name, self.samples, self.adapt, self.probe = name, samples, adapt, probe
        self.rng = random.Random(seed)
        self.models = defaultdict(OpponentModel)

    # -- learning hooks, called by the table
    def observe(self, a):
        if self.adapt and a.player != self.name: self.models[a.player].observe(a)

    def end_hand(self, shown, history):
        if not self.adapt: return
        for p, hole in shown.items():
            if p != self.name:
                self.models[p].reveal([a for a in history if a.player == p], hole)

    # -- deciding
    def act(self, v):
        S = self._sample(v)
        realise, lead = self.REALISE[v.street], self.REALISE_BET[v.street]
        best, best_ev = ("fold", 0), 0.
        ev = self._ev_passive(v, S, realise)
        if v.to_call == 0 or ev > best_ev: best, best_ev = ("call", 0), ev
        if v.min_raise is not None:
            seen = set()
            sizes = self.SIZES + ((1e9,) if v.max_raise <= 15 * v.bb else ())   # short: consider all-in
            for frac in sizes:
                to = int(v.my_bet + v.to_call + min(frac * (v.pot + v.to_call), v.max_raise))
                to = max(v.min_raise, min(v.max_raise, to))
                if to > .6 * v.max_raise: to = v.max_raise
                if to in seen: continue
                seen.add(to)
                ev = self._ev_raise(v, S, to, lead)
                if ev is not None and ev > best_ev: best, best_ev = ("raise", to), ev
        return best

    def _sample(self, v):
        """Deal opponents hands and a runout, weighted by what their actions imply."""
        rng, me = self.rng, v.hole
        deck = [c for c in range(52) if c not in me and c not in v.board]
        need, k = 5 - len(v.board), len(v.live)
        acts = []
        for name, *_ in v.live:
            m, lines = self.models[name], []
            for a in v.history:
                if a.player == name and a.kind in SHAPE_PRIOR:
                    lines.append((a.board, m.density(a.street > 0, a.kind, size_bucket(a.size) >= 2, a.phase, a.invested)))
            acts.append(lines)
        out = []
        for _ in range(self.samples):
            d = rng.sample(deck, need + 2 * k)
            board = (*v.board, *d[:need])
            mine, w, opp = evaluate((*board, *me)), 1., []
            for i in range(k):
                h = (d[need + 2 * i], d[need + 2 * i + 1])
                for b, dens in acts[i]:
                    w *= dens[strength_bin(h, b)]
                opp.append((evaluate((*board, *h)), strength_bin(h, v.board), rng.random()))
            out.append((w, mine, opp))
        return out

    @staticmethod
    def _invested(v, name):
        return any(a.player == name and a.kind == "raise" and a.street == v.street for a in v.history)

    def _ev_passive(self, v, S, realise):
        # Players still to act may fold behind us, so they only sometimes compete.
        stay = []
        for name, bet, stack, acted in v.live:
            owes = v.to_call + v.my_bet - bet
            stay.append(1. if owes <= 0 or stack == 0 else 1 - self.models[name].fold_prob(
                v.street, owes / max(1, v.pot + v.to_call - owes), self._invested(v, name),
                phase(v.street, stack + bet, v.bb, v.players)))
        num = den = 0.
        for w, mine, opp in S:
            ties, win = 1, 1
            for (o, _, u), p in zip(opp, stay):
                if u < p:
                    if o > mine: win = 0; break
                    ties += o == mine
            num += w * win / ties; den += w
        eq = num / den if den else 0
        r = 1. if v.to_call >= v.stack else realise
        return eq * r * (v.pot + v.to_call) - v.to_call

    def _ev_raise(self, v, S, to, realise):
        add = to - v.my_bet
        frac = (add - v.to_call) / max(1, v.pot + v.to_call)
        info, bonus, cautious = [], 0., False
        for name, bet, stack, acted in v.live:
            if stack == 0:                             # already all-in: cannot fold
                info.append((1., [1.] * BINS, 0, bet)); continue
            m, cost, inv = self.models[name], min(stack, to - bet), self._invested(v, name)
            size, ph = cost / max(1, v.pot + add - cost), phase(v.street, stack + bet, v.bb, v.players)
            n = m.evidence(v.street, size, ph)
            if v.street and frac > 1.6 and n < 12: cautious = True
            f = m.fold_prob(v.street, size, inv, ph)
            info.append((1 - f, m.density(v.street > 0, "call", size_bucket(size) >= 2, ph, inv), cost, bet + cost))
            if self.adapt: bonus += self.probe * v.bb / (1 + n) ** .5 / len(v.live)
        # Oversized bluffs need evidence first; without it only value-jam.
        num = den = called = calledw = 0.
        for w, mine, opp in S:
            pot, win, ties, any_call = v.pot + add, 1, 1, False
            most = v.my_bet + v.to_call
            for (o, b, u), (p, dens, cost, total) in zip(opp, info):
                if u < p * dens[b]:
                    any_call = True; pot += cost; most = max(most, total)
                    if o > mine: win = 0
                    ties += o == mine
            den += w
            if any_call:
                r = 1. if to >= v.max_raise else realise
                back = max(0, to - most)               # uncalled chips come back
                x = win / ties * r * (pot - back) - (add - back)
                if win: called += w / ties
                calledw += w
            else: x = v.pot
            num += w * x
        if not den: return None
        if cautious and calledw and called / calledw < .5: return None
        return num / den + bonus - self.RISK * add           # small charge for being re-raised

    def report(self): return {k: m.report() for k, m in self.models.items()}
