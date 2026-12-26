"""Plays the bots on RLCard's no-limit hold'em engine (https://github.com/datamllab/rlcard).

RLCard deals, tracks the betting and pays the pots. Out of the box it only allows half-pot,
pot and all-in raises, so SizedRound adds exact raise amounts: without that, the main bot's
bet sizes could not be tuned here.
"""

import random
from itertools import combinations
from math import comb

import numpy as np
import rlcard
from rlcard.games.limitholdem import PlayerStatus
from rlcard.games.nolimitholdem import Game
from rlcard.games.nolimitholdem.round import Action as Move
from rlcard.games.nolimitholdem.round import NolimitholdemRound

from poker_bot.bots.dissector import Dissector
from poker_bot.bots.roster import make_main, make_opponents
from poker_bot.core.cards import DECK, card, evaluate
from poker_bot.core.game_view import Action, View, has_raised, phase
from poker_bot.core.stakes import BIG_BLIND, SMALL_BLIND, STARTING_STACK
from poker_bot.tables.payouts import flow, settle

MAX_SEATS = 10


# ---------------------------------------------------------------- RLCard with exact raises
class SizedRound(NolimitholdemRound):
    """An ALL_IN move with raise_to set becomes a raise to exactly that amount."""

    raise_to = None

    def proceed_round(self, players, action):
        raise_to, self.raise_to = self.raise_to, None
        if action == Move.ALL_IN and raise_to is not None:
            # RLCard's pot raise bets dealer.pot chips; it recounts the pot straight afterwards.
            self.dealer.pot = raise_to - self.raised[self.game_pointer]
            action = Move.RAISE_POT
        return super().proceed_round(players, action)


class SizedGame(Game):
    def __init__(self, num_players):
        super().__init__(num_players=num_players)
        self.small_blind, self.big_blind = SMALL_BLIND, BIG_BLIND

    def init_game(self):
        super().init_game()
        self.round = SizedRound(
            self.num_players, BIG_BLIND, dealer=self.dealer, np_random=self.np_random
        )
        self.round.start_new_round(self.game_pointer, raised=[p.in_chips for p in self.players])
        return self.get_state(self.game_pointer), self.game_pointer


def make_env(seats):
    config = {"game_num_players": seats, "chips_for_each": STARTING_STACK}
    env = rlcard.make("no-limit-holdem", config)
    env.game = SizedGame(seats)
    env.game.configure({**config, "dealer_id": 0})
    return env


# ---------------------------------------------------------------- the table
class Table:
    """bots[i] always sits in seat i, and seat 0 is the main bot.

    The button moves each hand and stacks reset to 100 big blinds. RLCard is only reliable
    here because everyone starts each hand with the same stack.
    """

    def __init__(self, bots, seed):
        self.bots, self.seed, self.n = bots, seed, len(bots)
        if not 3 <= self.n <= MAX_SEATS:
            raise ValueError(f"needs 3 to {MAX_SEATS} players")
        self.env, self.hand = make_env(self.n), 0
        self.odds_rng, self.odds_cache = random.Random(seed), (None, None)
        self._clear()

    def _clear(self):
        self.hist = []  # Actions this hand
        self.last = {}  # what each seat last did on this street, as text
        self.shown = {}  # cards shown at the end, by name
        self.payoffs = None  # chips won per seat, once the hand is over
        self.actor = self.view = self.decision = None

    # ------------------------------------------------------------ looking at the table
    @property
    def game(self):
        return self.env.game

    def hole(self, seat):
        return self._cards(self.game.players[seat].hand)

    def board(self):
        return self._cards(self.game.public_cards)

    @staticmethod
    def _cards(cards):
        return tuple(card(c.rank + c.suit.lower()) for c in cards)

    def folded(self, seat):
        return self.game.players[seat].status == PlayerStatus.FOLDED

    def still_in(self):
        return [i for i in range(self.n) if not self.folded(i)]

    def _view(self, seat):
        """What this seat can see when it has to act."""
        players, bets, board = self.game.players, self.game.round.raised, self.board()
        me, street, highest = players[seat], max(0, len(board) - 2), max(bets)
        min_raise = max_raise = None
        if Move.ALL_IN in self.game.get_legal_actions():
            max_raise = int(bets[seat] + me.remained_chips)
            min_raise = int(min(max_raise, highest + self.min_step))
        live = [
            (
                self.bots[i].name,
                int(bets[i]),
                int(players[i].remained_chips),
                (i, street) in self.acted,
            )
            for i in self.still_in()
            if i != seat
        ]
        return View(
            me=self.bots[seat].name,
            hole=self.hole(seat),
            board=board,
            street=street,
            pot=int(sum(p.in_chips for p in players)),
            to_call=int(min(highest - bets[seat], me.remained_chips)),
            my_bet=int(bets[seat]),
            stack=int(me.remained_chips),
            min_raise=min_raise,
            max_raise=max_raise,
            bb=BIG_BLIND,
            live=live,
            history=self.hist,
            players=self.n,
        )

    # ------------------------------------------------------------ odds
    def runouts(self, board, most):
        """Every way the board can finish, or a random sample if there are over 1,000."""
        seen = {*board, *(c for i in range(self.n) for c in self.hole(i))}
        deck, missing = [c for c in DECK if c not in seen], 5 - len(board)
        if comb(len(deck), missing) <= 1000:
            return [(*board, *rest) for rest in combinations(deck, missing)]
        return [(*board, *self.odds_rng.sample(deck, missing)) for _ in range(most)]

    def rankings(self, boards):
        """Hand scores per seat for each board (None = folded)."""
        holes = [None if self.folded(i) else self.hole(i) for i in range(self.n)]
        return [[hole and evaluate((*board, *hole)) for hole in holes] for board in boards]

    def odds(self, most=300):
        """Each seat's true chance of winning at showdown, knowing all cards. None = folded."""
        live, board = self.still_in(), self.board()
        key = (self.hand, self.payoffs is None, board, tuple(live))
        if self.odds_cache[0] != key:
            boards = self.runouts(board, most)
            chances = [0.0 if i in live else None for i in range(self.n)]
            for scores in self.rankings(boards):
                best = max(scores[i] for i in live)
                winners = [i for i in live if scores[i] == best]
                for i in winners:
                    chances[i] += 1 / len(winners) / len(boards)
            self.odds_cache = (key, chances)
        return self.odds_cache[1]

    # ------------------------------------------------------------ playing
    def play(self):
        """One hand as a generator, pausing at: deal, think (seat 0 only), act, end."""
        self._deal()
        yield "deal"
        street = 0
        while not self.env.is_over():
            seat = self.actor = self.env.get_player_id()
            view = self.view = self._view(seat)
            if view.street != street:
                street, self.min_step, self.last = view.street, BIG_BLIND, {}
            if isinstance(self.bots[seat], Dissector):
                self.rng_state = self.bots[seat].rng.getstate()
            self.think()
            if seat == 0:
                yield "think"
            self._apply(seat, view)
            yield "act"
        self._finish()
        yield "end"

    def play_out(self):
        """One whole hand without pausing."""
        for _ in self.play():
            pass

    def _deal(self):
        # Every hand has its own seed, so two runs see the same cards whatever the bots do.
        seed = (self.seed * 1_000_003 + self.hand) % 2**32
        random.seed(seed)
        np.random.seed(seed)
        self.game.np_random = np.random.RandomState(seed)
        self.game.dealer_id = self.hand % self.n
        self._clear()
        self.acted, self.min_step = set(), BIG_BLIND
        self.env.reset()

    def think(self):
        """Decide for the seat to act. Repeatable: same random numbers, latest settings."""
        bot, view = self.bots[self.actor], self.view
        if isinstance(bot, Dissector):
            bot.rng.setstate(self.rng_state)
        if hasattr(bot, "move"):
            self.decision = self._translate(bot.move(self.env.get_state(self.actor)), view)
        else:
            self.decision = bot.act(view)

    @staticmethod
    def _translate(move, view):
        """One of RLCard's moves as (kind, raise to)."""
        raise_to = {
            Move.RAISE_HALF_POT: view.my_bet + view.pot // 2,
            Move.RAISE_POT: view.my_bet + view.pot,
            Move.ALL_IN: view.my_bet + view.stack,
        }.get(move)
        if raise_to:
            return ("raise", raise_to)
        return ("fold" if move == Move.FOLD else "call", 0)

    def _apply(self, seat, view):
        """Carry out the decision, record it and tell every bot."""
        kind, raise_to = self.decision
        highest = view.my_bet + view.to_call
        size = view.to_call / max(1, view.pot - view.to_call)
        invested = has_raised(self.hist, view.me, view.street)
        if kind == "raise" and view.min_raise is not None:
            raise_to = max(view.min_raise, min(view.max_raise, int(raise_to)))
            size = (raise_to - highest) / (view.pot + view.to_call)
            self.min_step = max(self.min_step, raise_to - highest)
            self.game.round.raise_to = raise_to
            self.env.step(Move.ALL_IN, raw_action=True)
            word = "All in" if raise_to >= view.max_raise else "Raise to" if highest else "Bet"
            text = f"{word} {raise_to / BIG_BLIND:g}"
        elif kind == "fold" and view.to_call:
            self.env.step(Move.FOLD, raw_action=True)
            text = "Fold"
        else:
            kind = "call" if view.to_call else "check"
            self.env.step(Move.CHECK_CALL, raw_action=True)
            text = f"Call {view.to_call / BIG_BLIND:g}" if view.to_call else "Check"

        self.last[seat] = text
        self.acted.add((seat, view.street))
        action = Action(
            player=view.me,
            street=view.street,
            kind=kind,
            size=size,
            board=view.board,
            facing=view.to_call > 0,
            invested=invested,
            phase=phase(view.street, view.stack + view.my_bet, BIG_BLIND, self.n),
        )
        self.hist.append(action)
        self.actor = self.view = None
        for bot in self.bots:
            if hasattr(bot, "observe"):
                bot.observe(action)

    # ------------------------------------------------------------ after the hand
    def _finish(self):
        """Work out the results: payoffs as paid, and fair with all-in luck taken out."""
        self.payoffs = [int(x) for x in self.env.get_payoffs()]
        self.fair, self.flow = [float(x) for x in self.payoffs], flow(self.payoffs)
        self.fair_flow = self.flow
        if len(self.still_in()) > 1:
            self._show_cards()
            if len(self.hist[-1].board) < 5:  # everyone was all in before the river
                self._remove_luck(self.hist[-1].board)
        for bot in self.bots:
            if hasattr(bot, "end_hand"):
                bot.end_hand(self.shown, self.hist)
        self.hand += 1

    def _show_cards(self):
        """As at a real table, beaten hands are mucked unseen."""
        seats = [(self.game.dealer_id + k) % self.n for k in range(1, self.n + 1)]
        seats = [i for i in seats if not self.folded(i)]
        river_bets = [a.player for a in self.hist if a.street == 3 and a.kind == "raise"]
        names = [self.bots[i].name for i in seats]
        first = names.index(river_bets[-1]) if river_bets and river_bets[-1] in names else 0
        best = -1
        for i in seats[first:] + seats[:first]:
            score = evaluate((*self.board(), *self.hole(i)))
            if score >= best:
                best = score
                self.shown[self.bots[i].name] = self.hole(i)

    def _remove_luck(self, board):
        """Once everyone is all in, only the cards decide, so use the average result."""
        paid = [int(p.in_chips) for p in self.game.players]
        # Payouts depend only on the finishing order, which repeats a lot.
        orders = {}
        for scores in self.rankings(self.runouts(board, 400)):
            ranked = sorted({score for score in scores if score is not None})
            place = {score: k for k, score in enumerate(ranked)}
            order = tuple(place.get(score) for score in scores)
            orders[order] = orders.get(order, 0) + 1
        total = sum(orders.values())
        results = [(settle(paid, order), count / total) for order, count in orders.items()]

        def average(per_seat):
            return [sum(x[i] * weight for x, weight in per_seat) for i in range(self.n)]

        self.fair = average(results)
        self.fair_flow = average([(flow(net), weight) for net, weight in results])


def run_match(settings, opponents, hands, seed, main="Hybrid"):
    """The main bot's result for each hand in big blinds, with all-in luck taken out."""
    table = Table([make_main(main, settings, seed), *make_opponents(opponents, seed, main)], seed)
    results = []
    for _ in range(hands):
        table.play_out()
        results.append(table.fair[0] / BIG_BLIND)
    return results
