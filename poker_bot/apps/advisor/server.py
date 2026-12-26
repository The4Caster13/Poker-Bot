"""Advisor: enter a hand as it happens and get the bot's suggestion.

    python advisor.py            then use the page that opens (Ctrl+C here to stop)

It follows the betting, then asks Hybrid or Dissector what to do. Finished hands are saved in
saved/advisor_hands.jsonl, so what the bot learns about each named opponent is still there
next time. Standard library only.
"""

import argparse
from pathlib import Path

from poker_bot.apps.advisor.advice import Advisor
from poker_bot.apps.web_server import PageHandler, add_server_arguments, serve
from poker_bot.paths import ADVISOR_HANDS_FILE


def make_handler(advisor):
    class Handler(PageHandler):
        page_folder = Path(__file__).parent / "page"

        def post_data(self, path, message):
            try:
                return advisor.handle(path, message)
            except (KeyError, TypeError, IndexError, AttributeError) as error:
                raise ValueError(f"Something is missing: {error}")

    return Handler


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    add_server_arguments(parser, port=8770)
    args = parser.parse_args()
    advisor = Advisor(ADVISOR_HANDS_FILE)
    serve("Advisor", make_handler(advisor), args, f" with {len(advisor.hands)} saved hands")


if __name__ == "__main__":
    main()
