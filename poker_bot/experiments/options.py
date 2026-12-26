"""Command-line options shared by the experiments."""

import json
import os
from pathlib import Path

from poker_bot.bots.roster import MAIN_BOTS, OPPONENTS, default_settings
from poker_bot.tables.rlcard_table import MAX_SEATS


def add_table_options(parser):
    """Who plays, and with which settings."""
    parser.add_argument("--hands", type=int, default=5000)
    parser.add_argument("--settings", default="", help="JSON file of settings saved in Studio")
    parser.add_argument("--main", default="Hybrid", choices=list(MAIN_BOTS))
    parser.add_argument(
        "--opponents",
        nargs="+",
        default=list(OPPONENTS),
        metavar="BOT",
        help=f"2 to {MAX_SEATS - 1} of: " + ", ".join(OPPONENTS),
    )


def check_opponents(parser, names):
    if not 2 <= len(names) < MAX_SEATS or set(names) - set(OPPONENTS):
        parser.error(f"pick 2 to {MAX_SEATS - 1} bots from: " + ", ".join(OPPONENTS))


def load_settings(path):
    """The defaults, changed by the settings in the file if there is one."""
    settings = default_settings()
    if path:
        settings.update(json.loads(Path(path).read_text(encoding="utf-8")))
    return settings


def workers(jobs):
    """How many processes to use, leaving two processor cores free."""
    return max(1, min(jobs, (os.cpu_count() or 2) - 2))


def write_json(path, data):
    """Write to a temporary file first, so stopping halfway never damages the old one."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temporary, path)
