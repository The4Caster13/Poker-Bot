"""Plays many hands and saves the data needed to tune the main bot (Hybrid by default).

    python -m poker_bot.experiments.collect_data
    python -m poker_bot.experiments.collect_data --settings saved/my_settings.json

Writes to data/latest: hands.csv (one row per hand), decisions.csv (one row per decision by the
main bot) and summary.json. Hands are split over parallel sessions, each starting with an empty
memory. All amounts are in big blinds. "fair" results take out all-in luck: once everyone is all
in, they use the average over every way the board could finish instead of the cards that came.
"""

import argparse
import csv
import json
import statistics
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from poker_bot.bots.roster import make_main, make_opponents
from poker_bot.core.cards import card_name, percentile
from poker_bot.core.game_view import STREETS, size_bucket
from poker_bot.core.stakes import BIG_BLIND
from poker_bot.experiments.options import (
    add_table_options,
    check_opponents,
    load_settings,
    workers,
)
from poker_bot.paths import DATA
from poker_bot.tables.rlcard_table import Table

SIZE_NAMES = ("small", "medium", "large", "overbet")


def to_bb(chips):
    return chips / BIG_BLIND


def card_names(cards):
    return " ".join(card_name(c) for c in cards)


def position_name(steps, players):
    """Seat name from the number of seats after the button."""
    if steps < 3:
        return ("button", "small blind", "big blind")[steps]
    if steps == players - 1 and players > 4:
        return "cutoff"
    return f"UTG+{steps - 3}" if steps > 3 else "UTG"


# ---------------------------------------------------------------- playing and recording
def play_session(job):
    """Returns the rows for every hand and decision, and the reads at the end."""
    main, settings, opponents, hands, seed = job
    hero = make_main(main, settings, seed)
    table = Table([hero, *make_opponents(opponents, seed, main)], seed)
    hand_rows, decision_rows = [], []
    for hand in range(hands):
        start = dict(session=seed, hand=hand, position=position_name(-hand % table.n, table.n))
        decisions = [
            {**start, **describe_decision(table, hero)}
            for stage in table.play()
            if stage == "think"
        ]
        for row in decisions:  # results from this decision on
            paid_before = row.pop("paid_before")
            row["actual"] = round(to_bb(table.payoffs[0]) + paid_before, 3)
            row["fair"] = round(to_bb(table.fair[0]) + paid_before, 3)
        decision_rows += decisions
        hand_rows.append({**start, **describe_hand(table)})
    return hand_rows, decision_rows, hero.report()


def describe_decision(table, hero):
    view, (kind, raise_to) = table.view, table.decision
    values = {(k, to): value for k, to, value in hero.evs}
    chosen = values.pop((kind, raise_to))
    others = [value for value in values.values() if value is not None]
    raising, price = kind == "raise", view.pot + view.to_call
    action = kind
    if not view.to_call:
        if raising and view.street:
            action = "bet"
        elif not raising:
            action = "check"
    extra = raise_to - view.my_bet - view.to_call
    return dict(
        street=STREETS[view.street],
        hole=card_names(view.hole),
        board=card_names(view.board),
        opponents_in=len(view.live),
        pot=to_bb(view.pot),
        to_call=to_bb(view.to_call),
        action=action,
        raise_to=to_bb(raise_to) if raising else "",
        size_of_pot=round(extra / price, 3) if raising else "",
        win_estimate=round(hero.equity, 3),
        needed_to_call=round(view.to_call / price, 3),
        true_odds=round(table.odds(200)[0], 3),
        expected=round(to_bb(chosen), 3),
        next_best=round(to_bb(max(others)), 3) if others else "",
        paid_before=to_bb(table.game.players[0].in_chips),
    )


def describe_hand(table):
    names = [bot.name for bot in table.bots]
    opponents = list(enumerate(names))[1:]
    row = dict(
        hole=card_names(table.hole(0)),
        board=card_names(table.board()),
        ended=STREETS[table.hist[-1].street],
        hero_folded=table.folded(0),
        showdown=len(table.still_in()) > 1,
        pot=to_bb(sum(int(p.in_chips) for p in table.game.players)),
        hand_strength=round(percentile(table.hole(0), ()), 3),
        fair=round(to_bb(table.fair[0]), 3),
        luck=round(to_bb(table.payoffs[0] - table.fair[0]), 3),
    )
    row.update({name: to_bb(table.payoffs[i]) for i, name in enumerate(names)})
    row.update({f"{name} fair": round(to_bb(table.fair[i]), 3) for i, name in opponents})
    for i, name in enumerate(names):
        row[f"{name} showdown"] = not table.folded(i) and len(table.shown) > 0
    row.update({f"from {name}": round(to_bb(table.flow[i]), 3) for i, name in opponents})
    row.update({f"from {name} fair": round(to_bb(table.fair_flow[i]), 3) for i, name in opponents})
    row.update({f"{name} cards": card_names(table.hole(i)) for i, name in opponents})
    return row


# ---------------------------------------------------------------- summarising
def rate(results):
    margin = None
    if len(results) > 1:
        margin = round(196 * statistics.stdev(results) / len(results) ** 0.5, 1)
    return dict(hands=len(results), bb100=round(100 * statistics.mean(results), 1), margin95=margin)


def group(rows, key, summarise_group):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return {name: summarise_group(groups[name]) for name in sorted(groups)}


def main_bot_rate(hands):
    return rate([hand["fair"] for hand in hands])


def how_it_ended(hand):
    if hand["hero_folded"]:
        return "folded"
    return "showdown" if hand["showdown"] else "everyone else folded"


def decision_type(decision):
    """For example '1 flop bet medium'. The number keeps the streets in order."""
    street, size = decision["street"], decision["size_of_pot"]
    name = f"{STREETS.index(street)} {street} {decision['action']}"
    return name if size == "" else f"{name} {SIZE_NAMES[size_bucket(size)]}"


def expected_vs_fair(decisions):
    """Did decisions of this type earn what the bot expected?"""
    gaps = [d["fair"] - d["expected"] for d in decisions]
    margin = None
    if len(gaps) > 1:
        margin = round(1.96 * statistics.stdev(gaps) / len(gaps) ** 0.5, 2)
    return dict(
        count=len(decisions),
        expected=round(statistics.mean(d["expected"] for d in decisions), 2),
        fair=round(statistics.mean(d["fair"] for d in decisions), 2),
        gap=round(statistics.mean(gaps), 2),
        margin95=margin,
    )


def player_summary(hands, name, fair_column):
    profit = sum(hand[name] for hand in hands)
    fair = [hand[fair_column] for hand in hands]
    showdowns = [hand[name] > 0 for hand in hands if hand[f"{name} showdown"]]
    return dict(
        profit=round(profit, 1),
        luck=round(profit - sum(fair), 1),
        fair_bb100=rate(fair)["bb100"],
        margin95=rate(fair)["margin95"],
        hands_won=round(statistics.mean(hand[name] > 0 for hand in hands), 3),
        showdowns=len(showdowns),
        showdowns_won=round(statistics.mean(showdowns), 3) if showdowns else None,
    )


def target_summary(hands, name):
    """What the main bot wins from this opponent, and whether that is beyond doubt."""
    result = rate([hand[f"from {name} fair"] for hand in hands])
    per_100, margin = result["bb100"], result["margin95"]
    verdict = "target" if per_100 - margin > 0 else "avoid" if per_100 + margin < 0 else "unclear"
    return dict(
        profit_from=round(sum(hand[f"from {name}"] for hand in hands), 1),
        fair_bb100=per_100,
        margin95=margin,
        verdict=verdict,
    )


def summarise(args, settings, hands, decisions, reads):
    opponents = [bot.name for bot in make_opponents(args.opponents, main=args.main)]
    players = {args.main: player_summary(hands, args.main, "fair")}
    players.update({name: player_summary(hands, name, f"{name} fair") for name in opponents})
    targets = {name: target_summary(hands, name) for name in opponents}
    best_first = sorted(targets.items(), key=lambda item: -item[1]["fair_bb100"])
    return dict(
        hands=len(hands),
        decisions=len(decisions),
        main=args.main,
        settings=settings,
        opponents=args.opponents,
        average_hand_strength=round(statistics.mean(h["hand_strength"] for h in hands), 3),
        players=players,
        targets=dict(best_first),
        by_session=group(hands, lambda hand: hand["session"], main_bot_rate),
        by_position=group(hands, lambda hand: hand["position"], main_bot_rate),
        by_ending=group(
            hands,
            how_it_ended,
            lambda some: {
                **main_bot_rate(some),
                "total_bb": round(sum(hand[args.main] for hand in some), 1),
            },
        ),
        expected_vs_fair=group(decisions, decision_type, expected_vs_fair),
        reads_by_session=reads,
    )


# ---------------------------------------------------------------- saving
def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, rows[0])
        writer.writeheader()
        writer.writerows(rows)


def print_summary(summary):
    sections = "players", "targets", "by_session", "by_position", "by_ending", "expected_vs_fair"
    for section in sections:
        print(f"\n{section}")
        for name, values in summary[section].items():
            print(f"  {name!s:26}" + "  ".join(f"{k}={x}" for k, x in values.items()))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_table_options(parser)
    parser.add_argument("--sessions", type=int, default=6)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", type=Path, default=DATA / "latest", help="folder for the data")
    args = parser.parse_args()
    check_opponents(parser, args.opponents)
    settings = load_settings(args.settings)

    per_session, left_over = divmod(args.hands, args.sessions)
    sizes = [per_session + (i < left_over) for i in range(args.sessions)]
    jobs = [
        (args.main, settings, args.opponents, hands, args.seed + i)
        for i, hands in enumerate(sizes)
        if hands
    ]
    with ProcessPoolExecutor(workers(len(jobs))) as pool:
        sessions = list(pool.map(play_session, jobs))
    hands = [row for hand_rows, _, _ in sessions for row in hand_rows]
    decisions = [row for _, decision_rows, _ in sessions for row in decision_rows]
    summary = summarise(args, settings, hands, decisions, [reads for _, _, reads in sessions])

    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "hands.csv", hands)
    write_csv(args.out / "decisions.csv", decisions)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print_summary(summary)
    print(f"\nSaved {len(hands)} hands and {len(decisions)} decisions to {args.out}")


if __name__ == "__main__":
    main()
