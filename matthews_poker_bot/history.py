"""Rebuilds the details of each action from the plain history the arena sends."""

from __future__ import annotations

from matthews_poker_bot.situation import BOARD_CARDS, STREETS, Action, phase

STREET_NUMBERS = {name: number for number, name in enumerate(STREETS)}
PLAYER_MOVES = ("fold", "check", "call", "raise", "bet")


def replay(history, stacks, board, bb, dealt):
    """Rebuild the pot, the price and the context of each action.

    stacks: chips before the hand, by name. Returns the list of Actions and the chips each
    player put in over the whole hand.
    """
    left = dict(stacks)
    total = {name: 0 for name in stacks}
    bets = {name: 0 for name in stacks}  # this street
    street, raised, actions = 0, set(), []
    for entry in history:
        player, kind, amount = entry.get("player"), entry.get("action"), entry.get("amount") or 0
        if player not in total:
            continue
        entry_street = STREET_NUMBERS.get(entry.get("street"), street)
        if entry_street != street:
            street, raised, bets = entry_street, set(), {name: 0 for name in bets}

        if kind not in PLAYER_MOVES:  # blinds, antes, straddles
            paid = min(amount, left[player])
            left[player] -= paid
            total[player] += paid
            if "ante" not in str(kind):
                bets[player] += paid
            continue

        pot = sum(total.values())
        to_call = max(0, min(max(bets.values()) - bets[player], left[player]))
        size, paid = to_call / max(1, pot - to_call), 0
        if kind == "bet":
            kind = "raise"
        if kind == "raise":
            paid = max(0, min(amount - bets[player], left[player]))
            size = max(0, paid - to_call) / max(1, pot + to_call)
        elif kind == "call":
            paid = min(amount or to_call, left[player])

        actions.append(
            Action(
                player=player,
                street=street,
                kind=kind,
                size=size,
                board=tuple(board[: BOARD_CARDS[street]]),
                facing=to_call > 0,
                invested=player in raised,
                phase=phase(street, left[player] + bets[player], bb, dealt),
            )
        )
        if kind == "raise":
            raised.add(player)
        left[player] -= paid
        total[player] += paid
        bets[player] += paid
    return actions, total
