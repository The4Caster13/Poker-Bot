"""A/B test: how strong must a hand be for Hybrid to raise when nobody has raised yet?

    python -m poker_bot.experiments.open_raise_test

Round 1 ("sweep") plays every cut-off from 0 (raise everything) to 100 (never raise) for 1,000
hands. Round 2 ("fresh") replays the best few and the old value on 20,000 new hands each,
because the top score out of 101 noisy ones is partly luck. Round 3 ("seven") compares the
winner with the old value at a 7-player table. Within a round, every cut-off gets the same
cards. The cut-off only matters at tables of 7 or more, where Hybrid uses this rule.

Results go to results/open_raise/open_raise.json; running it again carries on where it stopped.
"""

import json
from concurrent.futures import ProcessPoolExecutor, as_completed

from poker_bot.bots.roster import OPPONENTS, make_main, make_opponents
from poker_bot.core.stakes import BIG_BLIND
from poker_bot.experiments.options import workers, write_json
from poker_bot.paths import RESULTS
from poker_bot.tables.rlcard_table import Table

RESULTS_FILE = RESULTS / "open_raise" / "open_raise.json"
OLD_CUTOFF = 74
HANDS_PER_SESSION = 1000
FRESH_SESSIONS = 20
FINALISTS = 5
FIRST_SEED = {"sweep": 7001, "fresh": 8001, "seven": 9001}

FULL_TABLE = list(OPPONENTS)  # 10 players
SEVEN_PLAYERS = [
    "Dissector",
    "RuleBot",
    "EquityBot",
    "BalancedBot",
    "CallingStation",
    "Switcher",
]


def play_session(job):
    """Hybrid's result for every hand in big blinds, and how often it raised first."""
    round_name, cutoff, seed = job
    hero = make_main("Hybrid", {}, seed)
    hero.OPEN_AT = cutoff / 100
    opponents = SEVEN_PLAYERS if round_name == "seven" else FULL_TABLE
    table = Table([hero, *make_opponents(opponents, seed, "Hybrid")], seed)
    fair, real, opens = [], [], 0
    for _ in range(HANDS_PER_SESSION):
        table.play_out()
        fair.append(round(table.fair[0] / BIG_BLIND, 3))
        real.append(table.payoffs[0] / BIG_BLIND)
        raisers = [a.player for a in table.hist if a.street == 0 and a.kind == "raise"]
        opens += bool(raisers) and raisers[0] == "Hybrid"
    return dict(stage=round_name, cut=cutoff, seed=seed, opens=opens, fair=fair, real=real)


class Experiment:
    def __init__(self, pool):
        self.pool, self.results = pool, {}
        if RESULTS_FILE.exists():
            for result in json.loads(RESULTS_FILE.read_text(encoding="utf-8")):
                self._keep(result)

    def _keep(self, result):
        self.results[result["stage"], result["cut"], result["seed"]] = result

    def play(self, round_name, cutoffs, sessions=1):
        """Play whatever is still missing from this round."""
        jobs = [
            (round_name, cutoff, FIRST_SEED[round_name] + session)
            for session in range(sessions)
            for cutoff in cutoffs
        ]
        running = [self.pool.submit(play_session, job) for job in jobs if job not in self.results]
        for done, job in enumerate(as_completed(running), 1):
            self._keep(job.result())
            if done % 10 == 0 or done == len(running):
                print(f"{round_name}: {done}/{len(running)}", flush=True)
                write_json(RESULTS_FILE, list(self.results.values()))

    def score(self, round_name, cutoff):
        """Big blinds per 100 hands, with all-in luck removed."""
        hands = [
            result
            for (name, cut, _), session in self.results.items()
            if (name, cut) == (round_name, cutoff)
            for result in session["fair"]
        ]
        return 100 * sum(hands) / len(hands)


def pick_finalists(scores):
    """The best scores, the best of the smoothed curve, and the old value."""
    best = sorted(scores, key=scores.get)[-FINALISTS:]
    smoothed = {
        cutoff: sum(scores[k] for k in range(cutoff - 3, cutoff + 4)) / 7 for cutoff in range(3, 98)
    }
    return sorted({*best, max(smoothed, key=smoothed.get), OLD_CUTOFF})


def main():
    RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(workers(6)) as pool:
        experiment = Experiment(pool)

        experiment.play("sweep", range(101))
        scores = {cutoff: experiment.score("sweep", cutoff) for cutoff in range(101)}
        finalists = pick_finalists(scores)
        print(f"Highest in the sweep: {max(scores, key=scores.get)}. Finalists: {finalists}")

        experiment.play("fresh", finalists, FRESH_SESSIONS)
        fresh = {cutoff: experiment.score("fresh", cutoff) for cutoff in finalists}
        best = max(fresh, key=fresh.get)
        print("On new hands:", {cutoff: round(x, 1) for cutoff, x in fresh.items()})

        if best != OLD_CUTOFF:
            experiment.play("seven", (best, OLD_CUTOFF), FRESH_SESSIONS)
            for cutoff in (best, OLD_CUTOFF):
                print(f"7 players, {cutoff}: {experiment.score('seven', cutoff):.1f}")


if __name__ == "__main__":
    main()
