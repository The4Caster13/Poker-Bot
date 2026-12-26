"""Running totals for a Studio session, in big blinds."""

from poker_bot.core.cards import percentile
from poker_bot.core.stakes import BIG_BLIND

CHART_POINTS = 240


def rate(total, squares, hands):
    """[big blinds per 100 hands, its 95% margin], from a total and a sum of squares."""
    mean = total / hands if hands else 0
    per_100 = 100 * mean if hands else None
    if hands < 2:
        return [per_100, None]
    variance = max(0, squares - hands * mean * mean) / (hands - 1)
    return [per_100, 196 * (variance / hands) ** 0.5]


class Totals:
    """Lists have one entry per seat. "fair" means with all-in luck taken out."""

    def __init__(self, seats):
        def zeros():
            return [0.0] * seats

        self.profit, self.fair, self.fair_squares = zeros(), zeros(), zeros()
        self.won, self.showdowns, self.showdowns_won = zeros(), zeros(), zeros()
        # What the main bot took from each seat.
        self.taken, self.fair_taken, self.fair_taken_squares = zeros(), zeros(), zeros()

        self.curves = [[0.0] for _ in range(seats)]  # profit after each hand
        self.fair_curve = [0.0]  # the main bot's
        self.hand_strength = 0.0  # sum over the main bot's hands
        self.best = self.worst = 0.0  # the main bot's biggest win and loss

    @property
    def hands(self):
        return len(self.fair_curve) - 1

    def add(self, table):
        """Add a finished hand."""
        for i, chips in enumerate(table.payoffs):
            profit, fair = chips / BIG_BLIND, table.fair[i] / BIG_BLIND
            taken, fair_taken = table.flow[i] / BIG_BLIND, table.fair_flow[i] / BIG_BLIND
            self.profit[i] += profit
            self.curves[i].append(self.profit[i])
            self.fair[i] += fair
            self.fair_squares[i] += fair * fair
            self.taken[i] += taken
            self.fair_taken[i] += fair_taken
            self.fair_taken_squares[i] += fair_taken**2
            self.won[i] += profit > 0
            if table.shown and not table.folded(i):
                self.showdowns[i] += 1
                self.showdowns_won[i] += profit > 0
        mine = table.payoffs[0] / BIG_BLIND
        self.fair_curve.append(self.fair[0])
        self.hand_strength += percentile(table.hole(0), ())
        self.best, self.worst = max(self.best, mine), min(self.worst, mine)

    # ------------------------------------------------------------ for the page
    def player(self, seat, name):
        hands, showdowns = self.hands, self.showdowns[seat]
        return dict(
            name=name,
            total=self.profit[seat],
            luck=self.profit[seat] - self.fair[seat],
            fair=rate(self.fair[seat], self.fair_squares[seat], hands),
            won=self.won[seat] / hands if hands else None,
            shows=showdowns,
            showsWon=self.showdowns_won[seat] / showdowns if showdowns else None,
        )

    def target(self, seat, name, read):
        """How much the main bot wins from this seat."""
        return dict(
            name=name,
            taken=self.taken[seat],
            fair=rate(self.fair_taken[seat], self.fair_taken_squares[seat], self.hands),
            read=read,
        )

    def hero(self, last_change):
        """last_change: the hand after which a slider last moved, or None."""
        since = None
        if last_change is not None and self.hands > last_change:
            gained = self.fair[0] - self.fair_curve[last_change]
            since = 100 * gained / (self.hands - last_change)
        return dict(
            cards=self.hand_strength / self.hands if self.hands else None,
            best=self.best,
            worst=self.worst,
            since=since,
        )

    def chart(self):
        """The curves, thinned out to a few hundred points."""
        step = max(1, self.hands // CHART_POINTS)
        points = list(range(0, self.hands, step)) + [self.hands]
        return dict(
            x=points,
            fair=[round(self.fair_curve[k], 1) for k in points],
            curves=[[round(curve[k], 1) for k in points] for curve in self.curves],
        )
