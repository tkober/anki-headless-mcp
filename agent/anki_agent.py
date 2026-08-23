#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "langchain-mcp-adapters>=0.3",
#     "langgraph>=1.0",
#     "langchain-anthropic>=1.0",
# ]
# ///
"""LangGraph agent wired to the headless Anki MCP server.

Dependencies are declared inline (PEP 723): uv resolves them into a cached
environment on first run, so there is no venv to create or activate.

    export ANTHROPIC_API_KEY=...
    export ANKI_MCP_URL=http://<UNRAID_IP>:3141/
    export ANKI_MCP_API_KEY=<the key from the stack's .env>

    uv run agent/anki_agent.py --list-tools    # connectivity check, no LLM call
    uv run agent/anki_agent.py "What is due today?"

The shebang makes ./agent/anki_agent.py work directly as well.
"""

import argparse
import asyncio
import os

from langchain_anthropic import ChatAnthropic
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.prebuilt import create_react_agent

ANKI_MCP_URL = os.environ.get("ANKI_MCP_URL", "http://localhost:3141/")
ANKI_MCP_API_KEY = os.environ.get("ANKI_MCP_API_KEY", "")

# The server exposes ~40 tools. Narrowing to the ones a vocabulary agent needs
# keeps the tool list cheap to send and the model's choice unambiguous; drop
# the filter (--all-tools) to hand it everything.
REVIEW_AND_AUTHORING_TOOLS = {
    "get_due_cards",       # query what is due
    "cards_stats",         # bulk scheduling metrics per deck
    "list_decks",
    "find_notes",
    "notes_info",
    "add_note",            # create a single flashcard
    "add_notes",           # batch create
    "update_note_fields",
    "model_names",         # note types available for add_note
    "model_field_names",
    "sync",                # push changes to AnkiWeb
}

SYSTEM_PROMPT = """You manage an Anki collection over MCP.

When adding cards, first check the available note types and their fields, and
search for existing notes so you never create a duplicate. After a batch of
changes, sync so the collection reaches the user's other devices."""


def build_client() -> MultiServerMCPClient:
    """Connect over streamable HTTP, with bearer auth when a key is configured."""
    connection: dict = {
        "transport": "streamable_http",
        "url": ANKI_MCP_URL,
    }
    if ANKI_MCP_API_KEY:
        connection["headers"] = {"Authorization": f"Bearer {ANKI_MCP_API_KEY}"}
    return MultiServerMCPClient({"anki": connection})


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prompt", nargs="?", help="task for the agent")
    parser.add_argument("--list-tools", action="store_true",
                        help="print the tools the server offers and exit (no LLM call)")
    parser.add_argument("--all-tools", action="store_true",
                        help="give the agent every tool, not just the review/authoring subset")
    args = parser.parse_args()

    tools = await build_client().get_tools()

    if args.list_tools:
        print(f"Connected to {ANKI_MCP_URL} — {len(tools)} tools:")
        for tool in sorted(tools, key=lambda t: t.name):
            print(f"  {tool.name}")
        return

    if not args.all_tools:
        tools = [t for t in tools if t.name in REVIEW_AND_AUTHORING_TOOLS]

    if not args.prompt:
        parser.error("a prompt is required unless --list-tools is given")

    # Opus 5 runs adaptive thinking by default — no thinking parameter needed.
    agent = create_react_agent(
        ChatAnthropic(model="claude-opus-5", max_tokens=16_000),
        tools,
        prompt=SYSTEM_PROMPT,
    )

    result = await agent.ainvoke({"messages": [{"role": "user", "content": args.prompt}]})
    print(result["messages"][-1].content)


if __name__ == "__main__":
    asyncio.run(main())
