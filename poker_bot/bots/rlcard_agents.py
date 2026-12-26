"""The two example bots that come with RLCard. They read RLCard's own game state."""

from rlcard.agents.random_agent import RandomAgent
from rlcard.games.nolimitholdem.round import Action as Move
from rlcard.models.limitholdem_rule_models import LimitholdemRuleAgentV1


class RLCardRandom:
    """Picks any legal move."""

    def __init__(self, name):
        self.name, self.agent = name, RandomAgent(len(Move))

    def move(self, state):
        return Move(int(self.agent.step(state)))


class RLCardRule:
    """RLCard's limit hold'em rule agent. Its 'raise' becomes a pot-sized raise."""

    def __init__(self, name):
        self.name, self.agent = name, LimitholdemRuleAgentV1()

    def move(self, state):
        raw = state["raw_obs"]
        nothing_to_call = raw["my_chips"] == max(raw["all_chips"])
        legal = ["fold", "check" if nothing_to_call else "call"]
        if Move.ALL_IN in raw["legal_actions"]:
            legal.append("raise")
        choice = self.agent.step({"raw_obs": raw, "raw_legal_actions": legal})
        return {"fold": Move.FOLD, "raise": Move.RAISE_POT}.get(choice, Move.CHECK_CALL)
