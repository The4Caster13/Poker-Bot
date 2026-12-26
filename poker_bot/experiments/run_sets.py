"""Plays 10 sets of 5,000 hands and updates an Excel workbook after every set.

    python -m poker_bot.experiments.run_sets
    python -m poker_bot.experiments.run_sets --settings saved/my_settings.json

Writes results/sets/poker_results.xlsx. Stop it whenever you like: running the same command
again carries on from the last finished set. Ask for more with --sets 20. Every set uses new
cards. The workbook is rebuilt after each set, so keep your own notes in a copy.
"""

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

from poker_bot.bots.roster import make_main, make_opponents
from poker_bot.core.stakes import BIG_BLIND
from poker_bot.experiments.options import (
    add_table_options,
    check_opponents,
    load_settings,
    workers,
    write_json,
)
from poker_bot.experiments.workbook import FIELDS, SESSIONS, build_workbook
from poker_bot.paths import RESULTS
from poker_bot.tables.rlcard_table import Table

COMBINE = {"best": max, "worst": min}  # every other field is added up


def play_session(job):
    """Totals per player, in big blinds."""
    main, settings, opponents, hands, seed = job
    table = Table([make_main(main, settings, seed), *make_opponents(opponents, seed, main)], seed)
    totals = [dict.fromkeys(FIELDS, 0.0) for _ in table.bots]
    for _ in range(hands):
        table.play_out()
        for seat, total in enumerate(totals):
            add_hand(total, table, seat)
    return [(bot.name, total) for bot, total in zip(table.bots, totals)]


def add_hand(total, table, seat):
    profit, fair = table.payoffs[seat] / BIG_BLIND, table.fair[seat] / BIG_BLIND
    taken, fair_taken = table.flow[seat] / BIG_BLIND, table.fair_flow[seat] / BIG_BLIND
    total["hands"] += 1
    total["profit"] += profit
    total["fair"] += fair
    total["fair_sq"] += fair * fair
    total["won"] += profit > 0
    if table.shown and not table.folded(seat):
        total["shows"] += 1
        total["shows_won"] += profit > 0
    total["taken"] += taken
    total["fair_taken"] += fair_taken
    total["fair_taken_sq"] += fair_taken**2
    total["best"] = max(total["best"], profit)
    total["worst"] = min(total["worst"], profit)


def play_set(pool, config, number):
    """One set, split over parallel sessions."""
    per_session, left_over = divmod(config["hands"], SESSIONS)
    jobs = [
        (
            config["main"],
            config["settings"],
            config["opponents"],
            per_session + (i < left_over),
            100_000 + 100 * number + i,  # seed
        )
        for i in range(SESSIONS)
    ]
    sessions = list(pool.map(play_session, jobs))
    players = {}
    for seat, (name, _) in enumerate(sessions[0]):
        totals = [session[seat][1] for session in sessions]
        players[name] = {
            field: COMBINE.get(field, sum)(total[field] for total in totals) for field in FIELDS
        }
    finished = datetime.now().isoformat(timespec="seconds")
    return dict(set=number, finished=finished, players=players)


def load_finished_sets(path, config):
    if not path.exists():
        return []
    earlier = json.loads(path.read_text(encoding="utf-8"))
    if earlier["config"] != config:
        sys.exit(
            f"{path.parent} holds results for different settings. "
            "Add --out another_folder to keep both."
        )
    print(f"Carrying on after set {len(earlier['sets'])}", flush=True)
    return earlier["sets"]


def print_progress(latest, main, target, seconds, saved):
    mine = latest["players"][main]
    per_100 = 100 * mine["fair"] / mine["hands"]
    print(
        f"Set {latest['set']} of {target}: profit {mine['profit']:+,.0f} bb, "
        f"luck removed {per_100:+.1f} bb/100 ({seconds:.0f}s)"
        + (
            ""
            if saved
            else "  Workbook is open in Excel: close it and the next update will include this set."
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_table_options(parser)
    parser.add_argument("--sets", type=int, default=10)
    parser.add_argument(
        "--out", type=Path, default=RESULTS / "sets", help="folder for the workbook"
    )
    args = parser.parse_args()
    check_opponents(parser, args.opponents)
    if args.sets < 1 or args.hands < 100:
        parser.error("needs at least 1 set of 100 hands")

    config = dict(
        main=args.main,
        opponents=args.opponents,
        hands=args.hands,
        settings=load_settings(args.settings),
        source=Path(args.settings).name if args.settings else "Defaults",
    )
    args.out.mkdir(parents=True, exist_ok=True)
    workbook, sets_file = args.out / "poker_results.xlsx", args.out / "sets.json"
    sets = load_finished_sets(sets_file, config)
    target = max(args.sets, len(sets))
    saved = bool(sets) and build_workbook(config, sets, target, workbook)

    with ProcessPoolExecutor(workers(SESSIONS)) as pool:
        for number in range(len(sets) + 1, target + 1):
            start = time.time()
            sets.append(play_set(pool, config, number))
            write_json(sets_file, dict(config=config, sets=sets))
            saved = build_workbook(config, sets, target, workbook)
            print_progress(sets[-1], args.main, target, time.time() - start, saved)
    while not saved:
        print("Close the workbook in Excel so the last update can be saved.", flush=True)
        time.sleep(10)
        saved = build_workbook(config, sets, target, workbook)
    print(f"Done: {workbook}", flush=True)


if __name__ == "__main__":
    main()
