# Matthew's Poker Bot

A no-limit hold'em bot for the [poker arena](https://github.com/airzen28/poker_arena). It learns how each opponent plays and picks the move with the best expected value against them.

## Run it

In the `poker_arena` folder:

```
python run_arena.py --start "path/to/Matthew's Poker Bot.py"
```

The bot needs the `matthews_poker_bot` folder next to it, and nothing else to install. The arena takes the bot's name from the file name, so rename the file to rename the bot.

- `--tables 1` plays one match at a time. The bot then learns from every match, because each table has its own copy of it.
- To start it yourself while the arena is waiting, run `python "Matthew's Poker Bot.py"`. Add `--host` and `--port` if the arena is elsewhere.

## The code

| File in `matthews_poker_bot` | What it does |
|---|---|
| `strategy.py` | Decides every move. All settings are at the top |
| `opponents.py` | Learns how each opponent plays |
| `cards.py` | Scores hands and measures their strength |
| `situation.py` | What the bot can see when it is its turn |
| `history.py` | Works out the pot and bet sizes from the arena's list of actions |
| `arena.py` | Talks to the arena |
