"""Let Claude play a game against a house bot.

Needs the Anthropic SDK and credentials:

    pip install anthropic
    ant auth login   # or set ANTHROPIC_API_KEY

    python examples/claude_agent.py bargain tough
    python examples/claude_agent.py codebreak
"""

import sys

from madang import house_bot_name, make_bot, play_match
from madang.llm import LLMAgent, claude_complete


def main():
    game = sys.argv[1] if len(sys.argv) > 1 else "bargain"
    bot = sys.argv[2] if len(sys.argv) > 2 else house_bot_name(game)
    agent = LLMAgent(claude_complete(), name="claude")

    def show(event):
        if event["type"] == "turn":
            print("moves:", event["moves"])
        elif event["type"] == "say":
            print("seat %d says: %s" % (event["seat"], event["text"]))

    match = play_match(game, [agent, make_bot(bot)], on_event=show)
    print()
    print(match.public_view()["board"])
    print("result:", match.result)
    if agent.fallbacks:
        print("replies that had to be replaced by a random legal move:", agent.fallbacks)
        print("last problem:", agent.errors[-1])


if __name__ == "__main__":
    main()
