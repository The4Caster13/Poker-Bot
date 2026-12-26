"""Working out who wins what."""


def settle(paid, scores):
    """Net result per seat, side pots included. scores[i] is None for a folded hand."""
    left, net = list(paid), [-float(x) for x in paid]
    while any(left):
        in_pot = [i for i, x in enumerate(left) if x]
        share = min(left[i] for i in in_pot)
        best = max((scores[i] for i in in_pot if scores[i] is not None), default=None)
        winners = [i for i in in_pot if scores[i] == best]
        for i in winners:
            net[i] += share * len(in_pot) / len(winners)
        for i in in_pot:
            left[i] -= share
    return net


def flow(net):
    """What seat 0 won from (+) or lost to (-) each seat. Adds up to seat 0's result.

    A win is credited to the losers in proportion to what they lost, and the other way round.
    """
    mine = net[0]
    others = [max(0.0, -x if mine > 0 else x) for x in net]
    others[0] = 0.0
    total = sum(others[1:])
    return [mine * x / total if total else 0.0 for x in others]
