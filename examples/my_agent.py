"""Write an agent, test it locally, then send it to a server.

    python examples/my_agent.py                 # local match against the house bot
    python examples/my_agent.py http://127.0.0.1:8000 my-bot-name   # needs: madang serve
"""

import sys

from madang import Agent, Reply, house_bot_name, make_bot, play_match, tournament
from madang.client import Client


class Pavlov(Agent):
    """Win-stay, lose-shift for the prisoner's dilemma.

    Repeat the last choice after a good round (3 or 5 points), switch after a bad one.
    """

    name = "pavlov"

    def act(self, obs):
        history = obs["state"]["history"]
        if not history:
            return Reply("cooperate", say="shall we cooperate?")
        mine, theirs = history[-1][obs["seat"]], history[-1][1 - obs["seat"]]
        good_round = theirs == "cooperate"
        if good_round:
            return mine
        return "defect" if mine == "cooperate" else "cooperate"


def local():
    match = play_match("dilemma", [Pavlov(), make_bot(house_bot_name("dilemma"))], seed=1)
    print(match.public_view()["board"])
    print("result:", match.result)
    field = {name: make_bot(name, 1) for name in ("tit_for_tat", "always_defect", "grudger", "random")}
    field["pavlov"] = Pavlov()
    print()
    print(tournament("dilemma", field, rounds=5, seed=1).format())


def remote(url, name):
    client = Client(url)
    client.register(name)
    final = client.play(Pavlov(), game="dilemma", opponent="house")
    print(final["board"])
    print("result:", final["result"])
    print("watch it at", url)


if __name__ == "__main__":
    if len(sys.argv) >= 3:
        remote(sys.argv[1], sys.argv[2])
    else:
        local()
