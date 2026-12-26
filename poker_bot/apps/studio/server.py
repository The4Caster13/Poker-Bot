"""Studio: watch simulated hands and tune the bot with sliders while it plays.

    pip install -r requirements.txt
    python studio.py                     then use the page that opens (Ctrl+C here to stop)

"Save" writes saved/my_settings.json. Take those settings to the arena with:
    python arena_bot.py --settings saved/my_settings.json
"""

import argparse
import json
import sys
import threading
from pathlib import Path

from poker_bot.apps.studio.comparison import HANDS_PER_MATCH, MATCHES
from poker_bot.apps.studio.session import Studio
from poker_bot.apps.studio.settings import GROUPS, clean
from poker_bot.apps.web_server import PageHandler, add_server_arguments, serve
from poker_bot.bots.hybrid import Hybrid
from poker_bot.bots.roster import MAIN_BOTS, OPPONENTS, default_settings
from poker_bot.paths import SETTINGS_FILE
from poker_bot.tables.rlcard_table import MAX_SEATS


def page_config():
    """What the page needs to know once, when it opens."""
    return dict(
        groups=GROUPS,
        defaults=default_settings(),
        testHands=MATCHES * HANDS_PER_MATCH,
        seats=MAX_SEATS - 1,
        mains=list(MAIN_BOTS),
        fullTable=Hybrid.FULL_TABLE,
        opponents={name: description for name, (_, description) in OPPONENTS.items()},
    )


def make_handler(studio):
    class Handler(PageHandler):
        page_folder = Path(__file__).parent / "page"

        def get_data(self, path):
            if path == "/api/state":
                return studio.state()
            if path == "/api/config":
                return page_config()
            return None

        def post_data(self, path, message):
            if path != "/api/command":
                raise ValueError("not found")
            studio.command(message)
            return dict(ok=True)

    return Handler


def load_settings():
    if SETTINGS_FILE.exists():
        try:
            settings = clean(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
            print(f"Loaded {SETTINGS_FILE.name}")
            return settings
        except (ValueError, KeyError, TypeError, IndexError) as error:
            print(f"Ignoring {SETTINGS_FILE.name}: {error}", file=sys.stderr)
    return default_settings()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_server_arguments(parser, port=8765)
    args = parser.parse_args()
    studio = Studio(load_settings())
    threading.Thread(target=studio.loop, daemon=True).start()
    try:
        serve("Studio", make_handler(studio), args)
    finally:
        studio.comparison.close()


if __name__ == "__main__":
    main()
