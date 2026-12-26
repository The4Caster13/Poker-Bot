"""Follows a hand from the actions entered on the page: whose turn it is, the pot and the bets."""

from copy import deepcopy

from poker_bot.core.cards import card, evaluate
from poker_bot.core.game_view import BOARD_CARDS, STREETS

ME = 0  # your seat
UNIT = 1000  # the bot counts whole chips, so amounts like 0.25 are scaled up
MAX_PLAYERS = 10


def position_names(players):
    """Position names by number of seats after the dealer button."""
    if players == 2:
        return ["Button and small blind", "Big blind"]
    late = ["Lojack", "Hijack", "Cutoff"][max(0, 7 - players) :] if players > 4 else []
    early = ["Under the gun"] + [f"Under the gun +{i}" for i in range(1, 8)]
    blinds = ["Button", "Small blind", "Big blind"][:players]
    return blinds + early[: max(0, players - 3 - len(late))] + late


def to_chips(amount, what):
    try:
        chips = round(float(amount) * UNIT)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{what} needs a number")
    if not 0 <= chips <= 10**13:
        raise ValueError(f"{what} is out of range")
    return chips


class Hand:
    """Replays everything entered so far. Seat 0 is you, and seats run clockwise.

    entered: the hand as the page sends it (see /api/state in the page's app.js).
    """

    def __init__(self, entered):
        self._read_players(entered)
        self._read_cards(entered)
        self.button = int(entered["button"]) % self.n

        self.left = list(self.start)  # chips behind
        self.total = [0] * self.n  # put in over the whole hand
        self.bet = [0] * self.n  # put in this street
        self.folded = [False] * self.n
        self.last = [""] * self.n  # what each player last did, as text
        self.history = []  # in the arena's format
        self.street = 0
        self.actions_this_street = 0
        self.acted = set()  # who has acted since the last full raise
        self.min_step = self.bb  # smallest legal raise on top of the current bet
        self.actor = None  # whose turn it is
        self.need = None  # the street whose cards must be entered next
        self.over = False

        self._post_blinds()
        self._move_on()
        for action in entered.get("actions") or []:
            self.act(action["kind"], action.get("to"))

    # ------------------------------------------------------------ reading what was entered
    def _read_players(self, entered):
        players = entered["players"]
        self.names = [str(p["name"]).strip()[:24] for p in players]
        self.n = len(self.names)
        if not 2 <= self.n <= MAX_PLAYERS:
            raise ValueError(f"A table has 2 to {MAX_PLAYERS} players")
        if not all(self.names) or len({name.lower() for name in self.names}) < self.n:
            raise ValueError("Every player needs a different name")

        self.sb = to_chips(entered["sb"], "Small blind")
        self.bb = to_chips(entered["bb"], "Big blind")
        self.ante = to_chips(entered.get("ante") or 0, "Ante")
        if not 0 <= self.sb <= self.bb or self.bb < 1:
            raise ValueError("The big blind must be above zero and at least the small blind")

        self.start = [
            to_chips(p["stack"], f"{name}'s stack") for p, name in zip(players, self.names)
        ]
        for name, stack in zip(self.names, self.start):
            if stack < self.bb + self.ante:
                raise ValueError(f"{name} needs at least one big blind")

    def _read_cards(self, entered):
        self.hole = list(entered.get("hole") or [])
        self.board = list(entered.get("board") or [])
        self.shown = {
            int(seat): cards
            for seat, cards in (entered.get("shown") or {}).items()
            if len(cards) == 2 and 0 < int(seat) < self.n
        }
        cards = self.hole + self.board + [c for hole in self.shown.values() for c in hole]
        repeated = len({card(c) for c in cards}) < len(cards)
        if len(self.hole) > 2 or len(self.board) > 5 or repeated:
            raise ValueError("The same card is used twice")

    # ------------------------------------------------------------ following the betting
    def _post_blinds(self):
        small = self.button if self.n == 2 else (self.button + 1) % self.n
        big = (small + 1) % self.n
        if self.ante:
            for seat in range(self.n):
                self._post(seat, self.ante, "ante")
            self.bet = [0] * self.n
        if self.sb:
            self._post(small, self.sb, "small_blind")
        self._post(big, self.bb, "big_blind")
        self.previous = big  # the turn passes to the seat after this one

    def _post(self, seat, amount, label):
        amount = min(amount, self.left[seat])
        self._pay(seat, amount)
        self._record(seat, label, amount)

    def _pay(self, seat, amount):
        self.left[seat] -= amount
        self.total[seat] += amount
        self.bet[seat] += amount

    def _record(self, seat, action, amount):
        self.history.append(
            dict(player=self.names[seat], action=action, amount=amount, street=STREETS[self.street])
        )

    def live(self):
        return [seat for seat in range(self.n) if not self.folded[seat]]

    def to_call(self, seat):
        return min(max(self.bet) - self.bet[seat], self.left[seat])

    def _move_on(self):
        """Find who acts next, moving to the next street once its cards are known."""
        self.actor = self.need = None
        if len(self.live()) == 1:
            self.over = True
            return
        while True:
            self.actor = self._next_to_act()
            if self.actor is not None:
                return
            if self.street == 3:
                self.over = True
                return
            if len(self.board) < BOARD_CARDS[self.street + 1]:
                self.need = STREETS[self.street + 1]
                return
            self._start_next_street()

    def _next_to_act(self):
        for step in range(1, self.n + 1):
            seat = (self.previous + step) % self.n
            if self.folded[seat] or not self.left[seat]:
                continue
            someone_can_answer = any(self.left[other] for other in self.live() if other != seat)
            if self.to_call(seat) or seat not in self.acted and someone_can_answer:
                return seat
        return None

    def _start_next_street(self):
        self.street += 1
        self.bet = [0] * self.n
        self.min_step = self.bb
        self.acted = set()
        self.previous = self.button
        self.actions_this_street = 0
        self.last = [text if self.folded[i] else "" for i, text in enumerate(self.last)]

    def raise_limits(self):
        """Smallest and largest legal 'raise to' for whoever acts, or None."""
        seat, highest = self.actor, max(self.bet)
        most = self.bet[seat] + self.left[seat]
        # After a short all-in, players who already acted may call but not raise again.
        # Nor is there any point in raising more than everyone else can pay.
        someone_can_pay = any(
            self.bet[other] + self.left[other] > highest for other in self.live() if other != seat
        )
        if most <= highest or seat in self.acted or not someone_can_pay:
            return None
        return min(most, highest + self.min_step), most

    def act(self, kind, raise_to=None):
        """Record a move. kind is "fold", "call" (also means check) or "raise"."""
        if self.actor is None:
            raise ValueError(
                f"Enter the {self.need} cards first" if self.need else "The hand is already over"
            )
        seat = self.actor
        if kind == "fold":
            self.folded[seat] = True
            self.last[seat] = "Fold"
            self._record(seat, "fold", 0)
        elif kind == "call":
            self._call(seat)
        elif kind == "raise":
            self._raise(seat, raise_to)
        else:
            raise ValueError("Unknown action")
        if kind != "fold" and not self.left[seat]:
            self.last[seat] += " (all in)"
        self.acted.add(seat)
        self.previous = seat
        self.actions_this_street += 1
        self._move_on()

    def _call(self, seat):
        owed = self.to_call(seat)
        self.last[seat] = f"Call {owed / UNIT:g}" if owed else "Check"
        self._record(seat, "call" if owed else "check", owed)
        self._pay(seat, owed)

    def _raise(self, seat, raise_to):
        name, highest = self.names[seat], max(self.bet)
        limits, raise_to = self.raise_limits(), to_chips(raise_to, "The raise")
        if not limits:
            raise ValueError(f"{name} can't raise here")
        low, high = limits
        if not low <= raise_to <= high:
            raise ValueError(f"{name} can raise to between {low / UNIT:g} and {high / UNIT:g}")
        self.last[seat] = f"{'Raise to' if highest else 'Bet'} {raise_to / UNIT:g}"
        if raise_to - highest >= self.min_step:  # a full raise: everyone may act again
            self.min_step = raise_to - highest
            self.acted = set()
        self._record(seat, "raise", raise_to)
        self._pay(seat, raise_to - self.bet[seat])

    # ------------------------------------------------------------ questions about the hand
    def folds_to_me(self):
        """How many folds in a row would bring the action to you."""
        if self.actor in (None, ME):
            return 0
        copy, folds = deepcopy(self), 0
        while copy.actor:  # stops at you, at the end, or when cards are needed
            copy.act("fold")
            folds += 1
        reached_me = copy.actor == ME and not copy.over and copy.street == self.street
        return folds if reached_me else 0

    def arena_state(self):
        """The same message the arena would send, so the bot sees what it is used to."""
        limits = self.raise_limits()
        return dict(
            you=self.names[ME],
            big_blind=self.bb,
            hole=self.hole,
            board=self.board[: BOARD_CARDS[self.street]],
            street=STREETS[self.street],
            pot=sum(self.total),
            to_call=self.to_call(ME),
            can_raise=bool(limits),
            min_raise_to=limits and limits[0],
            max_raise_to=limits and limits[1],
            players=[
                dict(name=name, stack=self.left[i], bet=self.bet[i], folded=self.folded[i])
                for i, name in enumerate(self.names)
            ],
            history=self.history,
        )

    def arena_result(self):
        """The message the arena would send at the end of the hand."""
        return dict(
            history=self.history,
            stacks_before=dict(zip(self.names, self.start)),
            board=self.board,
            shown={self.names[i]: c for i, c in self.shown.items() if not self.folded[i]},
        )

    def payout(self, winners):
        """Stacks after the hand with side pots, and who won. (None, []) if we can't tell."""
        scores = self._scores(winners)
        if scores is None:
            return None, []
        unpaid, stacks = list(self.total), list(self.left)
        while any(unpaid):
            in_pot = [i for i, x in enumerate(unpaid) if x]
            share = min(unpaid[i] for i in in_pot)
            best = max((scores[i] for i in in_pot if i in scores), default=None)
            paid = [i for i in in_pot if i in scores and scores[i] == best] or in_pot
            pot = share * len(in_pot)
            for k, i in enumerate(paid):
                odd_chip = k < pot % len(paid)
                stacks[i] += pot // len(paid) + odd_chip
            for i in in_pot:
                unpaid[i] -= share
        best = max(scores.values())
        return stacks, [i for i in scores if scores[i] == best]

    def _scores(self, winners):
        """Who beats whom among the players still in, or None if we can't tell."""
        live = self.live()
        if len(live) == 1:
            return {live[0]: 1}
        holes = {**self.shown, ME: self.hole if len(self.hole) == 2 else None}
        if len(self.board) == 5 and all(holes.get(i) for i in live):
            return {i: evaluate([card(c) for c in self.board + holes[i]]) for i in live}
        if winners and set(winners) <= set(live):
            return {i: int(i in winners) for i in live}
        return None
