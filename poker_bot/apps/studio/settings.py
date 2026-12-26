"""The sliders on the Studio page, and checking the settings they send."""
from poker_bot.bots.roster import default_settings

STREET_LABELS = ("Preflop", "Flop", "Turn", "River")


def _slider(setting, index, label, low, high, step, unit="", help=""):
    """index: which value to change when a setting is a list, or None. The page reads this order."""
    return (setting, index, label, low, high, step, unit, help)


def _slider_per_street(setting):
    return [
        _slider(setting, i, label, 0.5, 1.2, 0.01, "%") for i, label in enumerate(STREET_LABELS)
    ]


GROUPS = [
    dict(
        title="Style",
        open=True,
        help="",
        sliders=[
            _slider(
                "risk", None, "Caution when betting", 0, 1, 0.01, "",
                "Higher bets and raises less often. Lower is more aggressive.",
            ),
            _slider(
                "probe", None, "Curiosity", 0, 3, 0.05, "",
                "Higher tries more bets just to learn how opponents react.",
            ),
            _slider(
                "decay", None, "Memory", 0.98, 0.9995, 0.0005, "memory",
                "How far back it looks. Shorter adapts faster but learns less precisely.",
            ),
            _slider(
                "samples", None, "Thinking time", 20, 400, 10, "sims",
                "Hands simulated per decision. Higher is steadier but slower.",
            ),
            _slider(
                "edge", None, "Stick to BalancedBot after the flop", 0, 1, 0.02, "pot",
                "Hybrid at tables of 7 or more only. At 0% it uses its own reads. Higher needs a "
                "bigger advantage, as a share of the pot, before leaving BalancedBot's plan.",
            ),
        ],
    ),
    dict(
        title="Bet sizes it considers",
        open=True,
        help="As a share of the pot. It picks whichever has the best expected value.",
        sliders=[
            _slider("sizes", 0, "Small", 0.2, 0.6, 0.05, "pot"),
            _slider("sizes", 1, "Medium", 0.5, 1, 0.05, "pot"),
            _slider("sizes", 2, "Large", 0.8, 1.6, 0.05, "pot"),
            _slider("sizes", 3, "Overbet", 1.5, 4, 0.05, "pot"),
        ],
    ),
    dict(
        title="Assumed fold rate",
        open=False,
        help="How often it expects a new opponent to fold after the flop, "
        "before it has seen them play.",
        sliders=[
            _slider("fold_prior", i, label, 0.1, 0.9, 0.01, "%")
            for i, label in enumerate(
                ("To a small bet", "To a medium bet", "To a large bet", "To an overbet")
            )
        ],
    ),
    dict(
        title="Confidence when calling",
        open=False,
        help="Share of its winning chances it expects to turn into chips. Higher calls more.",
        sliders=_slider_per_street("realise"),
    ),
    dict(
        title="Confidence when betting",
        open=False,
        help="The same, when it is the one betting. Higher bets more.",
        sliders=_slider_per_street("realise_bet"),
    ),
]


def clean(raw):
    """Check settings from the page or a file, and keep them within the sliders' ranges."""
    settings = default_settings()
    for group in GROUPS:
        for key, index, _, low, high, *_ in group["sliders"]:
            if key not in raw:
                continue
            value = _limit(float(raw[key] if index is None else raw[key][index]), low, high)
            if index is not None:
                settings[key][index] = value
            else:
                settings[key] = int(value) if key == "samples" else value
    return settings


def _limit(value, low, high):
    if low <= value <= high:
        return value
    return high if value > high else low  # NaN also ends up here
