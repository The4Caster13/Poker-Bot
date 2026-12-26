"""The "Run test" button: your settings against the defaults, on the same cards."""

import os
import random
import statistics
from concurrent.futures import ProcessPoolExecutor, as_completed

from poker_bot.bots.roster import default_settings
from poker_bot.tables.rlcard_table import run_match

MATCHES, HANDS_PER_MATCH = 6, 500


def rate(results):
    """[big blinds per 100 hands, its 95% margin]"""
    margin = 196 * statistics.stdev(results) / len(results) ** 0.5
    return [100 * statistics.mean(results), margin]


class Comparison:
    """Runs in the background. The page reads .status."""

    def __init__(self):
        self.status, self.pool = dict(state="idle"), None

    @property
    def running(self):
        return self.status["state"] == "running"

    def prepare(self):
        self.status = dict(state="running", done=0, total=2 * MATCHES)

    def run(self, settings, opponents, main):
        """Same cards, same opponents, and every match starts with an empty memory."""
        try:
            mine, default = self._play(settings, opponents, main)
            difference = [a - b for a, b in zip(mine, default)]
            self.status = dict(
                state="done",
                hands=len(difference),
                mine=rate(mine),
                default=rate(default),
                diff=rate(difference),
                settings=settings,
                opponents=opponents,
                main=main,
            )
        except Exception as error:
            self.pool = None
            self.status = dict(state="failed", error=f"{type(error).__name__}: {error}")

    def _play(self, settings, opponents, main):
        if not self.pool:
            self.pool = ProcessPoolExecutor(max(1, min(6, (os.cpu_count() or 2) - 2)))
        first_seed = random.SystemRandom().randrange(1, 2**20)
        versions = {"mine": settings, "default": default_settings()}
        jobs = {
            self.pool.submit(
                run_match, version, opponents, HANDS_PER_MATCH, first_seed + match, main
            ): (who, match)
            for match in range(MATCHES)
            for who, version in versions.items()
        }
        results = {}
        for job in as_completed(jobs):
            results[jobs[job]] = job.result()
            self.status = {**self.status, "done": len(results)}
        return [
            [result for match in range(MATCHES) for result in results[who, match]]
            for who in versions
        ]

    def close(self):
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
