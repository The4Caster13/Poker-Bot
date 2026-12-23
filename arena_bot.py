"""Runs Dissector in the socket poker arena.

    python arena_bot.py                       (defaults: 127.0.0.1:9000)
    python arena_bot.py --host 10.0.0.5 --port 9100 --name Hunter

Nothing about the game is hardcoded. Blinds, stacks, seats, opponents, time limit and our
own name are read from the messages the arena sends, so they can change between runs or
even between hands. Connection settings come from the command line, then environment
variables (POKER_HOST, POKER_PORT, POKER_NAME, POKER_SAMPLES), then defaults.

Keep dissector.py in the same folder. Python 3.8+, standard library only.
"""
from __future__ import annotations

import argparse, json, os, socket, sys, time
from dissector import Action, Dissector, View, card, phase

STREETS = {"preflop": 0, "flop": 1, "turn": 2, "river": 3}
BOARD_LEN = (0, 3, 4, 5)

def replay(history, stacks, board, bb, dealt):
    """Rebuild pot, prices and context for each action. stacks = chips before the hand.
    Returns (actions, chips put in by each player over the whole hand)."""
    left, total, bet = dict(stacks), {p: 0 for p in stacks}, {p: 0 for p in stacks}
    street, raised, out = 0, set(), []
    for h in history:
        p, kind, amt = h.get("player"), h.get("action"), h.get("amount") or 0
        if p not in total: continue
        s = STREETS.get(h.get("street"), street)
        if s != street:
            street, raised, bet = s, set(), {q: 0 for q in bet}
        pot = sum(total.values())
        call = max(0, min(max(bet.values()) - bet[p], left[p]))
        if kind not in ("fold", "check", "call", "raise", "bet"):       # blinds, antes, straddles
            x = min(amt, left[p]); left[p] -= x; total[p] += x
            if "ante" not in str(kind): bet[p] += x
            continue
        if kind == "bet": kind = "raise"
        size, x = call / max(1, pot - call), 0
        if kind == "raise":
            x = max(0, min(amt - bet[p], left[p]))
            size = max(0, x - call) / max(1, pot + call)
        elif kind == "call": x = min(amt or call, left[p])
        out.append(Action(p, street, kind, size, tuple(board[:BOARD_LEN[street]]), call > 0,
                          p in raised, phase(street, left[p] + bet[p], bb, dealt)))
        if kind == "raise": raised.add(p)
        left[p] -= x; total[p] += x; bet[p] += x
    return out, total

class ArenaBot:
    def __init__(self, name="Dissector", samples=160, seed=None):
        self.name, self.want = name, samples
        self.brain = Dissector(name, samples=samples, seed=seed)
        self.limit, self.per_sample = 2.0, None
        self.bb, self.errors = 100, 0

    def welcome(self, m):
        self.name = self.brain.name = m.get("name", self.name)          # the arena may rename us
        self.limit = float((m.get("rules") or {}).get("timeout") or self.limit)

    def decide(self, s):
        """Arena state in, arena reply out. A bug here costs one hand, never the run."""
        try:
            t = time.perf_counter()
            if self.per_sample:          # never plan to use over a fifth of the time limit
                self.brain.samples = max(20, min(self.want, int(.2 * self.limit / self.per_sample)))
            kind, to = self.brain.act(self.view(s))
            x = (time.perf_counter() - t) / self.brain.samples
            self.per_sample = max(x, .9 * (self.per_sample or x))
            if kind == "raise" and s.get("can_raise"):
                lo, hi = s["min_raise_to"], s["max_raise_to"]
                return {"action": "raise", "amount": max(lo, min(hi, to))}
            if kind == "fold" and s["to_call"]: return {"action": "fold"}
        except Exception as e:
            self.errors += 1
            if self.errors <= 5: print(f"decide failed, playing safe: {e!r}", file=sys.stderr)
            if s.get("to_call"): return {"action": "fold"}
        return {"action": "call" if s.get("to_call") else "check"}

    def view(self, s):
        self.name = self.brain.name = me = s["you"]
        self.bb = bb = s.get("big_blind") or self.bb
        ps, board = {p["name"]: p for p in s["players"]}, [card(c) for c in s["board"]]
        # Chips before the hand = chips now + chips put in.
        _, total = replay(s["history"], {n: 10 ** 12 for n in ps}, board, bb, len(ps))
        hist, _ = replay(s["history"], {n: p["stack"] + total[n] for n, p in ps.items()}, board, bb, len(ps))
        mine, st = ps[me], STREETS.get(s["street"], max(0, len(board) - 2))
        # Side pots: we can only win what each opponent put in up to our own maximum.
        most = total[me] + mine["stack"]
        pot = s["pot"] - sum(max(0, t - most) for t in total.values())
        live = [(n, p["bet"], p["stack"], any(a.player == n and a.street == st for a in hist))
                for n, p in ps.items() if n != me and not p["folded"]]
        lo = hi = None
        if s.get("can_raise"):           # betting more than anyone can match is pointless
            hi = min(s["max_raise_to"], max(b + k for _, b, k, _ in live))
            lo = min(s["min_raise_to"], hi)
        return View(me, tuple(card(c) for c in s["hole"]), tuple(board), st, pot, s["to_call"],
                    mine["bet"], mine["stack"], lo, hi, bb, live, hist, len(ps))

    def hand_end(self, m):
        try:
            hist, stacks = m["history"], m["stacks_before"]
            bb = max([h.get("amount") or 0 for h in hist if h.get("action") == "big_blind"] + [0]) or self.bb
            acts, _ = replay(hist, stacks, [card(c) for c in m["board"]], bb, len(stacks))
            for a in acts: self.brain.observe(a)
            self.brain.end_hand({n: tuple(card(c) for c in h) for n, h in (m.get("shown") or {}).items()}, acts)
        except Exception as e:
            self.errors += 1
            if self.errors <= 5: print(f"could not learn from a hand: {e!r}", file=sys.stderr)

def connect(host, port, wait):
    end = time.monotonic() + wait
    while True:
        try: return socket.create_connection((host, port))
        except OSError:
            if time.monotonic() > end: raise
            time.sleep(.5)

def main():
    env = os.environ.get
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", default=env("POKER_NAME", "Dissector"))
    p.add_argument("--host", default=env("POKER_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(env("POKER_PORT", "9000")))
    p.add_argument("--samples", type=int, default=int(env("POKER_SAMPLES", "160")),
                   help="hands simulated per decision: fewer is faster, more is stronger")
    p.add_argument("--wait", type=float, default=60, help="seconds to keep trying to connect")
    p.add_argument("--report", default="", help="save the reads on each opponent to this JSON file")
    a = p.parse_args()
    bot, sock = ArenaBot(a.name, a.samples), connect(a.host, a.port, a.wait)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    send = lambda m: sock.sendall(json.dumps(m).encode() + b"\n")
    send({"type": "join", "name": a.name})
    try:
        for line in sock.makefile("r", encoding="utf-8"):
            m = json.loads(line); t = m.get("type")
            if t == "act": send({"id": m.get("id"), **bot.decide(m["state"])})
            elif t == "hand_end": bot.hand_end(m)
            elif t == "welcome": bot.welcome(m)
            elif t == "run_end": break
    except (KeyboardInterrupt, ConnectionError): pass
    report = json.dumps(bot.brain.report(), indent=2)
    print(report)
    if a.report:
        with open(a.report, "w") as f: f.write(report)

if __name__ == "__main__":
    main()
