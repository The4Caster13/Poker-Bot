# Poker bot

A no-limit hold'em bot that learns how each opponent plays, with web apps to tune it and to ask it for advice.

- **Hybrid** is the main bot. With 7 or more players it uses BalancedBot's fixed starting hands before the flop. Otherwise it plays as Dissector.
- **Dissector** studies its opponents and picks the move with the best expected value against them.

[docs/hybrid_strategy.pdf](docs/hybrid_strategy.pdf) explains the strategy in plain words and pseudocode.

## Setup

```
pip install -r requirements.txt
```

The arena bot and Advisor need nothing but Python.

## What you can run

| Command | What it does |
|---|---|
| `python advisor.py` | Web app: enter a hand as it happens and get a suggestion |
| `python studio.py` | Web app: watch simulated hands and tune the bot with sliders |
| `python arena_bot.py` | Plays in the socket arena. Add `--settings saved/my_settings.json` to use your sliders |
| `python -m poker_bot.experiments.run_sets` | Plays 10 sets of 5,000 hands into an Excel workbook |
| `python -m poker_bot.experiments.collect_data` | Saves every hand and decision as CSV files |
| `python -m poker_bot.experiments.open_raise_test` | A/B tests when to raise first |
| `python -m poker_bot.tables.pokerkit_table` | Quick match on PokerKit |

Run them from this folder. Add `--help` to see the options.

The arena bot needs `arena_bot.py` and the `poker_bot` folder next to it.

## Where things are

```
poker_bot/
  core/          cards and hand strength, what a player can see, the stakes
  bots/          Hybrid, Dissector, the opponent model, practice bots, and the list of all bots
  tables/        practice tables on RLCard and PokerKit
  arena/         the socket arena client
  apps/          Advisor and Studio, each with its server code and a page/ folder
  experiments/   scripts that measure or tune the bot
saved/           your Studio settings and Advisor hands
data/            hand-by-hand data from collect_data
results/         the Excel workbook and the raise-first test
docs/            the strategy PDF
```

## Common changes

- **When to raise first at a full table:** `OPEN_AT` in `poker_bot/bots/hybrid.py`
- **Bet sizes, caution and other settings:** the top of `poker_bot/bots/dissector.py`, or the sliders in Studio
- **Add a practice bot:** write it in `poker_bot/bots/sparring.py` and list it in `poker_bot/bots/roster.py`
