"""PokerKit table, sparring bots and match runner.

    pip install pokerkit
    python pokerkit_table.py --hands 5000

To plug in your own bot, write a class with a .name and act(view) returning
("fold", 0), ("call", 0) (also means check) or ("raise", raise_to_amount).
observe(action) and end_hand(shown, history) are optional learning hooks.
"""
import argparse, json, random, statistics
from pokerkit import Automation as A, HoleCardsShowingOrMucking, NoLimitTexasHoldem
from dissector import Action, Dissector, View, card, evaluate, percentile, phase

AUTO = tuple(getattr(A, n) for n in (
    "ANTE_POSTING", "BET_COLLECTION", "BLIND_OR_STRADDLE_POSTING", "CARD_BURNING", "HOLE_DEALING",
    "BOARD_DEALING", "HOLE_CARDS_SHOWING_OR_MUCKING", "HAND_KILLING", "CHIPS_PUSHING", "CHIPS_PULLING"))
SB, BB, STACK = 50, 100, 10_000

def play_hand(seats):
    """seats[0] is the small blind, the last seat is the button. Returns chip results."""
    n = len(seats)
    st = NoLimitTexasHoldem.create_state(AUTO, True, 0, (SB, BB), BB, (STACK,) * n, n)
    ints = lambda cs: tuple(card(repr(c)) for c in cs)
    holes = [ints(h) for h in st.hole_cards]
    hist, acted = [], set()
    while st.status:
        i = st.actor_index
        me, board = seats[i], ints(c for row in st.board_cards for c in row)
        street = st.street_index
        call, pot = st.checking_or_calling_amount, st.total_pot_amount
        can = st.can_complete_bet_or_raise_to()
        lo = st.min_completion_betting_or_raising_to_amount if can else None
        hi = st.max_completion_betting_or_raising_to_amount if can else None
        live = [(seats[j].name, st.bets[j], st.stacks[j], (j, street) in acted)
                for j in range(n) if j != i and st.statuses[j]]
        v = View(me.name, holes[i], board, street, pot, call, st.bets[i], st.stacks[i], lo, hi, BB, live, hist, n)
        kind, to = me.act(v)
        size = call / max(1, pot - call)
        ph = phase(street, st.stacks[i] + st.bets[i], BB, n)
        invested = any(a.player == me.name and a.kind == "raise" and a.street == street for a in hist)
        if kind == "raise" and can:
            to = max(lo, min(hi, int(to)))
            size = (to - st.bets[i] - call) / (pot + call)
            st.complete_bet_or_raise_to(to)
        elif kind == "fold" and call > 0: st.fold()
        else:
            kind = "call" if call else "check"
            st.check_or_call()
        acted.add((i, street))
        a = Action(me.name, street, kind, size, board, call > 0, invested, ph)
        hist.append(a)
        for b in seats:
            if hasattr(b, "observe"): b.observe(a)
    # Only cards actually tabled are revealed; mucked hands stay hidden.
    shown = {seats[o.player_index].name: holes[o.player_index] for o in st.operations
             if isinstance(o, HoleCardsShowingOrMucking) and o.hole_cards}
    for b in seats:
        if hasattr(b, "end_hand"): b.end_hand(shown, hist)
    return {b.name: st.stacks[i] - STACK for i, b in enumerate(seats)}

# ---------------------------------------------------------------- sparring bots
class Bot:
    def __init__(self, name=None): self.name = name or type(self).__name__
    def bet(self, v, frac):
        if v.min_raise is None: return ("call", 0)
        return ("raise", v.my_bet + v.to_call + int(frac * (v.pot + v.to_call)))

class RuleBot(Bot):
    """Tight chart preflop, if/then rules postflop."""
    def act(self, v):
        p = percentile(v.hole, v.board)
        if v.street == 0:
            if v.to_call + v.my_bet <= v.bb:
                return self.bet(v, 1.0) if p > .80 else ("call", 0) if v.to_call == 0 else ("fold", 0)
            if p > .96: return self.bet(v, 1.0)
            return ("call", 0) if p > .87 and v.to_call < 12 * v.bb else ("fold", 0)
        led = any(a.player == self.name and a.kind == "raise" and a.street == 0 for a in v.history)
        if v.to_call == 0:
            return self.bet(v, .66) if p > .82 or led and v.street == 1 and random.random() < .6 else ("call", 0)
        if p > .95: return self.bet(v, .9)
        return ("call", 0) if p > (.72 if v.to_call < .5 * v.pot else .82) else ("fold", 0)

class EquityBot(Bot):
    """Monte Carlo equity against random hands, compared with pot odds."""
    def act(self, v):
        deck = [c for c in range(52) if c not in v.hole and c not in v.board]
        k, need, w, N = len(v.live), 5 - len(v.board), 0., 120
        for _ in range(N):
            d = random.sample(deck, need + 2 * k)
            b = (*v.board, *d[:need]); m = evaluate((*b, *v.hole))
            o = max(evaluate((*b, d[need + 2 * i], d[need + 2 * i + 1])) for i in range(k))
            w += (m > o) + .5 * (m == o)
        eq, fair = w / N, 1 / (k + 1)
        if eq > fair * 1.45 and eq > .42 and random.random() < .85: return self.bet(v, .6)
        if v.to_call == 0: return self.bet(v, .6) if random.random() < .06 else ("call", 0)
        return ("call", 0) if eq > v.to_call / (v.pot + v.to_call) + .03 else ("fold", 0)

class BalancedBot(Bot):
    """Hand-made imitation of solver play: defends at minimum defence frequency against
    bets and bets a balanced mix of value and bluffs. NOT a solved strategy."""
    def act(self, v):
        p, r = percentile(v.hole, v.board), random.random()
        if v.street == 0:
            if v.to_call + v.my_bet <= v.bb:
                return self.bet(v, .9) if p > .74 else ("call", 0) if v.to_call == 0 else ("fold", 0)
            if p > .95 or .80 < p < .84 and r < .35: return self.bet(v, 1.0)
            return ("call", 0) if p > .82 and v.to_call < 14 * v.bb else ("fold", 0)
        k = len(v.live)
        if v.to_call == 0:
            f = .75 if r < .6 else .4
            if p > .80 + .04 * k: return self.bet(v, f)
            if p < .35 and random.random() < .30 / k: return self.bet(v, f)
            return ("call", 0)
        # Ranges facing a bet are already stronger than random, so shift the MDF cutoff up.
        mdf = (v.pot - v.to_call) / v.pot
        cut = 1 - mdf * .72
        if p > .955 or p < cut and r < .05: return self.bet(v, .8)
        return ("call", 0) if p > cut + .06 * (k - 1) else ("fold", 0)

class CallingStation(Bot):
    def act(self, v):
        p = percentile(v.hole, v.board)
        if v.to_call == 0: return self.bet(v, .5) if p > .9 else ("call", 0)
        return ("call", 0) if p > (.35 if v.street == 0 else .4) else ("fold", 0)

class Maniac(Bot):
    def act(self, v):
        p, r = percentile(v.hole, v.board), random.random()
        if r < .5 and p > .25: return self.bet(v, random.choice((.7, 1.0, 1.4)))
        return ("call", 0) if v.to_call == 0 or p > .5 else ("fold", 0)

class Switcher(Bot):
    """Changes personality every 700 hands to try to break the opponent model."""
    def __init__(self, name=None):
        super().__init__(name); self.h = 0
        self.modes = [RuleBot(self.name), Maniac(self.name), CallingStation(self.name)]
    def act(self, v): return self.modes[self.h // 700 % 3].act(v)
    def end_hand(self, *_): self.h += 1

# ---------------------------------------------------------------- matches
def match(bots, hands, seed=None):
    """Seats rotate every hand and stacks reset to 100bb. Returns per-hand results in bb."""
    random.seed(seed)
    log = {b.name: [] for b in bots}
    for h in range(hands):
        k = h % len(bots)
        for name, x in play_hand(bots[k:] + bots[:k]).items(): log[name].append(x / BB)
    return log

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hands", type=int, default=5000); ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    hero = Dissector(seed=a.seed)
    log = match([hero, RuleBot(), EquityBot(), BalancedBot()], a.hands, a.seed)
    print(f"{'bot':14}{'bb/100':>9}{'+/- 95%':>9}")
    for n, x in log.items():
        print(f"{n:14}{100*statistics.mean(x):9.1f}{196*statistics.stdev(x)/len(x)**.5:9.1f}")
    print(json.dumps(hero.report(), indent=2))
