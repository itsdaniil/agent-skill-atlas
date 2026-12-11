import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from collect import snapshot
from serve import HOST, make_server


class AtlasTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)

    def write(self, path, text):
        file = self.home / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        return file

    def logs(self, path, *rows):
        return self.write(path, "\n".join(map(json.dumps, rows)) + "\n{broken\n[]\n")

    def install(self):
        return self.write(
            ".agents/skills/outline/SKILL.md",
            "---\nname: outline\ndescription: Make an outline.\n---\nBody must stay local.\n",
        )

    def test_inventory_without_usage(self):
        self.assertEqual(snapshot(self.home, False)["skills"], [])
        self.install()
        self.logs(".pi/agent/sessions/private.jsonl", {
            "type": "message", "message": {"role": "user", "content": "/skill:outline"},
        })
        self.assertEqual(snapshot(self.home, False), {
            "usage_enabled": False, "sessions": {}, "uses": [],
            "skills": [{"name": "outline", "description": "Make an outline.", "stores": ["agents"]}],
        })

    def test_usage_formats_and_deduplication(self):
        self.install()
        date = "2026-11-01T14:00:00Z"
        read = {"type": "tool_use", "name": "Read", "input": {
            "file_path": "/example/skills/outline/SKILL.md", "ignored": "private tool argument",
        }}
        self.logs(".claude/projects/private-project/only-session.jsonl",
                  {"type": "assistant", "timestamp": date, "message": {"content": [read, read]}},
                  {"type": "user", "timestamp": date, "message": {"content":
                   "<command-name>/outline</command-name> private prompt"}},
                  {"type": "assistant", "timestamp": date, "message": {"content": [{
                      "type": "tool_use", "name": "Skill", "input": {"skill": "retired"},
                  }]}})
        self.logs(".codex/sessions/2026/11/session.jsonl", {
            "type": "response_item", "timestamp": date, "payload": {
                "type": "message", "role": "user", "content": [{"type": "input_text", "text": "$outline"}],
            },
        })
        self.logs(".pi/agent/sessions/example/session.jsonl", {
            "type": "message", "timestamp": date, "message": {"role": "assistant", "content": [{
                "type": "toolCall", "name": "read", "arguments": {"path": "/example/skills/outline/SKILL.md"},
            }]},
        })
        self.logs(".cursor/projects/example/agent-transcripts/session.jsonl", {
            "role": "user", "timestamp": date, "message": {"content": [{
                "type": "text", "text": "<manually_attached_skills>\nSkill Name: outline\n</manually_attached_skills>",
            }]},
        })
        result = snapshot(self.home, True)
        self.assertEqual(result["sessions"], dict.fromkeys(("claude", "codex", "pi", "cursor"), 1))
        self.assertCountEqual(result["uses"], [
            {"skill": skill, "agent": agent, "date": "2026-11-01", "kind": kind}
            for skill, agent, kind in (
                ("outline", "claude", "manual"), ("retired", "claude", "automatic"),
                ("outline", "codex", "manual"), ("outline", "pi", "automatic"), ("outline", "cursor", "manual"),
            )
        ])
        self.assertEqual(next(skill for skill in result["skills"] if skill["name"] == "retired")["stores"], [])
        serialized = json.dumps(result)
        for private in ("private-project", "only-session", "private prompt", "private tool argument", "Body must stay local"):
            self.assertNotIn(private, serialized)

    def test_linked_skills_and_cycles(self):
        installed = self.install().parent
        store = self.home / ".claude/skills"
        store.mkdir(parents=True)
        try:
            (store / "outline").symlink_to(installed, target_is_directory=True)
            (store / "cycle").symlink_to(store, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Directory symlinks are unavailable")
        self.assertCountEqual(snapshot(self.home, False)["skills"][0]["stores"], ["agents", "claude"])

    def test_usage_does_not_read_linked_logs(self):
        path = self.logs("outside/session.jsonl", {
            "type": "message", "message": {"role": "user", "content": "/skill:outside"},
        })
        root = self.home / ".pi/agent/sessions"
        root.mkdir(parents=True)
        try:
            (root / "linked.jsonl").symlink_to(path)
        except (OSError, NotImplementedError):
            self.skipTest("File symlinks are unavailable")
        self.assertEqual(snapshot(self.home, True)["uses"], [])

    def test_server_serves_only_the_local_app_and_refreshes(self):
        server = make_server(0, self.home, False)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection(HOST, server.server_port, timeout=3)
        self.addCleanup(conn.close)

        def get(path, headers=None, method="GET"):
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.headers, response.read()

        for route in ("/", "/app.js", "/style.css"):
            status, headers, body = get(route)
            self.assertEqual(status, 200)
            self.assertTrue(body)
            self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        for route in ("/README.md", "/.git/config", "/data/skills.json"):
            self.assertEqual(get(route)[0], 404)
        self.assertEqual(get("/api/data")[0], 403)
        self.assertNotEqual(get("/api/data", method="OPTIONS")[0], 200)
        self.assertEqual(get("/", {"Host": "example.test"})[0], 403)
        headers = {"X-Skill-Atlas": "1"}
        self.assertEqual(json.loads(get("/api/data", headers)[2])["skills"], [])
        self.install()
        status, response_headers, body = get("/api/data", headers)
        self.assertEqual(status, 200)
        self.assertEqual(response_headers["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", response_headers)
        self.assertEqual(json.loads(body)["skills"][0]["name"], "outline")
