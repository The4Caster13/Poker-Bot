"""Plays the bots on PokerKit and prints how each one did.

python -m poker_bot.tables.pokerkit_table --hands 5000
"""

import argparse
import json
import random
import statistics

from pokerkit import Automation, HoleCardsShowingOrMucking, NoLimitTexasHoldem

from poker_bot.bots.dissector import Dissector
from poker_bot.bots.sparring import BalancedBot, EquityBot, RuleBot
from poker_bot.core.cards import card
from poker_bot.core.game_view import Action, View, has_raised, phase
from poker_bot.core.stakes import BIG_BLIND, SMALL_BLIND, STARTING_STACK

AUTOMATIONS = (  # everything except the players' decisions
    Automation.ANTE_POSTING,
    Automation.BET_COLLECTION,
    Automation.BLIND_OR_STRADDLE_POSTING,
    Automation.CARD_BURNING,
    Automation.HOLE_DEALING,
    Automation.BOARD_DEALING,
    Automation.HOLE_CARDS_SHOWING_OR_MUCKING,
    Automation.HAND_KILLING,
    Automation.CHIPS_PUSHING,
    Automation.CHIPS_PULLING,
)


def _to_numbers(cards):
    return tuple(card(repr(c)) for c in cards)


def _view(state, seats, holes, history, acted):
    """The situation for the player whose turn it is."""
    seat, street = state.actor_index, state.street_index
    can_raise = state.can_complete_bet_or_raise_to()
    live = [
        (seats[i].name, state.bets[i], state.stacks[i], (i, street) in acted)
        for i in range(len(seats))
        if i != seat and state.statuses[i]
    ]
    return View(
        me=seats[seat].name,
        hole=holes[seat],
        board=_to_numbers(c for row in state.board_cards for c in row),
        street=street,
        pot=state.total_pot_amount,
        to_call=state.checking_or_calling_amount,
        my_bet=state.bets[seat],
        stack=state.stacks[seat],
        min_raise=state.min_completion_betting_or_raising_to_amount if can_raise else None,
        max_raise=state.max_completion_betting_or_raising_to_amount if can_raise else None,
        bb=BIG_BLIND,
        live=live,
        history=history,
        players=len(seats),
    )


def _apply(state, view, kind, raise_to):
    """Carry out a bot's move and describe it as an Action."""
    size = view.to_call / max(1, view.pot - view.to_call)
    if kind == "raise" and view.min_raise is not None:
        raise_to = max(view.min_raise, min(view.max_raise, int(raise_to)))
        size = (raise_to - view.my_bet - view.to_call) / (view.pot + view.to_call)
        state.complete_bet_or_raise_to(raise_to)
    elif kind == "fold" and view.to_call > 0:
        state.fold()
    else:
        kind = "call" if view.to_call else "check"
        state.check_or_call()
    return Action(
        player=view.me,
        street=view.street,
        kind=kind,
        size=size,
        board=view.board,
        facing=view.to_call > 0,
        invested=has_raised(view.history, view.me, view.street),
        phase=phase(view.street, view.stack + view.my_bet, BIG_BLIND, view.players),
    )


def play_hand(seats):
    """seats[0] is the small blind, the last seat is the button. Returns chips won by name."""
    count = len(seats)
    state = NoLimitTexasHoldem.create_state(
        AUTOMATIONS,
        True,  # one ante for everyone
        0,  # no ante
        (SMALL_BLIND, BIG_BLIND),
        BIG_BLIND,  # smallest bet
        (STARTING_STACK,) * count,
        count,
    )
    holes = [_to_numbers(hole) for hole in state.hole_cards]
    history, acted = [], set()
    while state.status:
        seat = state.actor_index
        view = _view(state, seats, holes, history, acted)
        action = _apply(state, view, *seats[seat].act(view))
        acted.add((seat, view.street))
        history.append(action)
        for bot in seats:
            if hasattr(bot, "observe"):
                bot.observe(action)

    # Only cards actually tabled are revealed: mucked hands stay hidden.
    shown = {
        seats[operation.player_index].name: holes[operation.player_index]
        for operation in state.operations
        if isinstance(operation, HoleCardsShowingOrMucking) and operation.hole_cards
    }
    for bot in seats:
        if hasattr(bot, "end_hand"):
            bot.end_hand(shown, history)
    return {bot.name: state.stacks[i] - STARTING_STACK for i, bot in enumerate(seats)}


def match(bots, hands, seed=None):
    """Seats rotate and stacks reset every hand. Returns each bot's results in big blinds."""
    random.seed(seed)
    results = {bot.name: [] for bot in bots}
    for hand in range(hands):
        first = hand % len(bots)
        for name, chips in play_hand(bots[first:] + bots[:first]).items():
            results[name].append(chips / BIG_BLIND)
    return results


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--hands", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    hero = Dissector(seed=args.seed)
    results = match([hero, RuleBot(), EquityBot(), BalancedBot()], args.hands, args.seed)
    print(f"{'bot':14}{'bb/100':>9}{'+/- 95%':>9}")
    for name, won in results.items():
        margin = 196 * statistics.stdev(won) / len(won) ** 0.5
        print(f"{name:14}{100 * statistics.mean(won):9.1f}{margin:9.1f}")
    print(json.dumps(hero.report(), indent=2))


if __name__ == "__main__":
    main()
