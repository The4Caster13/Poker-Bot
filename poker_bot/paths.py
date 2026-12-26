"""Where the project keeps its files."""

from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent

SAVED = PROJECT / "saved"  # your own files, written by the two web apps
SETTINGS_FILE = SAVED / "my_settings.json"
ADVISOR_HANDS_FILE = SAVED / "advisor_hands.jsonl"

DATA = PROJECT / "data"  # hand-by-hand data from collect_data
RESULTS = PROJECT / "results"  # workbooks and test results
