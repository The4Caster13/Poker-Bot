"""Every bot by name, and how to create them for a table."""

from poker_bot.bots.dissector import Dissector
from poker_bot.bots.hybrid import Hybrid
from poker_bot.bots.rlcard_agents import RLCardRandom, RLCardRule
from poker_bot.bots.sparring import (
    BalancedBot,
    CallingStation,
    EquityBot,
    Maniac,
    RuleBot,
    Switcher,
)

DEFAULT_SAMPLES = 160  # the same as in the arena

MAIN_BOTS = {"Hybrid": Hybrid, "Dissector": Dissector}

OPPONENTS = {  # name: (class, short description)
    "Dissector": (Dissector, "reads its opponents"),
    "RuleBot": (RuleBot, "tight, simple rules"),
    "EquityBot": (EquityBot, "plays the odds"),
    "BalancedBot": (BalancedBot, "imitates solver play"),
    "CallingStation": (CallingStation, "calls too much"),
    "Maniac": (Maniac, "bets constantly"),
    "Switcher": (Switcher, "changes style every 700 hands"),
    "RLCard Rule": (RLCardRule, "RLCard's rule agent"),
    "RLCard Random": (RLCardRandom, "RLCard's random agent"),
}


def default_settings():
    return {**Hybrid().settings(), "samples": DEFAULT_SAMPLES}


def apply_settings(bot, settings):
    """Settings that only the other main bot has are ignored."""
    bot.configure(**{key: x for key, x in settings.items() if key in bot.TUNABLE})


def make_main(main, settings, seed=None):
    """The bot being tuned."""
    bot = MAIN_BOTS[main](main, seed=seed)
    apply_settings(bot, settings)
    return bot


def make_opponents(kinds, seed=0, main=""):
    """One bot for each name in kinds. Repeats are numbered, because reads are kept by name."""
    opponents = []
    for i, kind in enumerate(kinds):
        earlier = kinds[:i].count(kind) + (kind == main)
        name = f"{kind} {earlier + 1}" if earlier else kind
        if kind == "Dissector":
            bot = Dissector(name, samples=DEFAULT_SAMPLES, seed=seed * 100 + i)
        else:
            bot = OPPONENTS[kind][0](name)
        opponents.append(bot)
    return opponents
