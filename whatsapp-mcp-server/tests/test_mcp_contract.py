"""MCP contract: the 12 tools Codex and Claude Code rely on must keep their names, descriptions and input schemas.

The snapshot (tests/snapshots/mcp_tools.json) was captured BEFORE any Happy AI 2.0 change.
To accept an intentional change, delete the snapshot, run once to regenerate, and review the diff in git.
"""
import asyncio
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SNAPSHOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshots", "mcp_tools.json")

EXPECTED = {"search_contacts", "list_messages", "list_chats", "get_chat", "get_direct_chat_by_contact",
            "get_contact_chats", "get_last_interaction", "get_message_context", "send_message", "send_file",
            "send_audio_message", "download_media"}


def current_contract():
    import main  # noqa: E402  (the MCP server module; importing does not start the server)
    tools = asyncio.run(main.mcp.list_tools())
    return {t.name: {"description": t.description, "inputSchema": t.inputSchema} for t in tools}


class McpContract(unittest.TestCase):
    def test_tool_names(self):
        self.assertEqual(set(current_contract()), EXPECTED)

    def test_tool_schemas_match_snapshot(self):
        cur = current_contract()
        if not os.path.exists(SNAPSHOT):
            os.makedirs(os.path.dirname(SNAPSHOT), exist_ok=True)
            with open(SNAPSHOT, "w", encoding="utf-8") as f:
                json.dump(cur, f, indent=2, sort_keys=True, ensure_ascii=False)
            self.skipTest("snapshot created; re-run")
        with open(SNAPSHOT, encoding="utf-8") as f:
            snap = json.load(f)
        self.assertEqual(json.loads(json.dumps(cur, sort_keys=True)), snap)


if __name__ == "__main__":
    unittest.main()
