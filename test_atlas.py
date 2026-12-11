import http.client
import json
import os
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

    def install(self, group=""):
        return self.write(
            f".agents/skills/{group + '/' if group else ''}outline/SKILL.md",
            "---\nname: outline\ndescription: Make an outline.\n---\nBody must stay local.\n",
        )

    def test_inventory_without_usage(self):
        self.assertEqual(snapshot(self.home, False)["skills"], [])
        manifest = self.install()
        os.utime(manifest, (0, 0))
        self.logs(".pi/agent/sessions/private.jsonl", {
            "type": "message", "message": {"role": "user", "content": "/skill:outline"},
        })
        self.assertEqual(snapshot(self.home, False), {
            "usage_enabled": False, "sessions": {}, "uses": [],
            "skills": [{
                "name": "outline", "description": "Make an outline.", "stores": ["agents"],
                "details": {
                    "group": None, "path": "~/.agents/skills/outline", "modified": "1970-01-01",
                    "files": 1, "lines": 5, "bytes": manifest.stat().st_size,
                    "stores": {"agents": {"path": "~/.agents/skills/outline", "link": False}},
                },
            }],
        })

    def test_usage_formats_and_deduplication(self):
        self.install()
        date = "2026-11-01T14:00:00Z"
        read = {"type": "tool_use", "name": "Read", "input": {
            "file_path": "/example/skills/outline/SKILL.md", "ignored": "private tool argument",
        }}
        self.logs(".claude/projects/private-project/only-session.jsonl",
                  {"type": "assistant", "timestamp": "2026-10-31T23:00:00Z", "message": {"content": [read, read]}},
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
            {"skill": skill, "agent": agent, "date": day, "kind": kind, "project": project}
            for skill, agent, day, kind, project in (
                ("outline", "claude", "2026-10-31", "manual", "Project 1"),
                ("retired", "claude", "2026-11-01", "automatic", "Project 1"),
                ("outline", "codex", "2026-11-01", "manual", "Unknown"),
                ("outline", "pi", "2026-11-01", "automatic", "Project 3"),
                ("outline", "cursor", "2026-11-01", "manual", "Project 2"),
            )
        ])
        self.assertEqual(next(skill for skill in result["skills"] if skill["name"] == "retired"), {
            "name": "retired", "description": "", "stores": [],
        })
        serialized = json.dumps(result)
        for private in ("private-project", "only-session", "private prompt", "private tool argument", "Body must stay local"):
            self.assertNotIn(private, serialized)

    def test_projects_use_cwd_without_exposing_names_or_paths(self):
        self.install()
        first = str(self.home / "private-owner/clients/confidential-initiative")
        second = str(self.home / "private-owner/archive/confidential-initiative")
        day = "2026-11-01"
        self.logs(".claude/projects/encoded-private-root/primary.jsonl", {
            "type": "user", "sessionId": "private-session-id", "cwd": first, "timestamp": day,
            "message": {"content": "/outline"},
        })
        self.logs(".claude/projects/encoded-private-root/duplicate.jsonl", {
            "type": "user", "sessionId": "private-session-id", "cwd": first, "timestamp": day,
            "message": {"content": "/outline"},
        })
        self.logs(".codex/sessions/date-bucket/rollout.jsonl",
                  {"type": "session_meta", "payload": {"id": "private-session-id", "cwd": second}},
                  {"type": "turn_context", "payload": {"cwd": str(Path(first) / "child" / "..")}},
                  {"type": "response_item", "timestamp": day, "payload": {
                      "type": "message", "role": "user", "content": "$outline",
                  }})
        self.logs(".pi/agent/sessions/encoded-pi-root/pi-session.jsonl",
                  {"type": "session", "id": "private-pi-id", "cwd": second},
                  {"type": "message", "timestamp": day, "message": {"role": "user", "content": "/skill:outline"}})
        cursor_root = ".cursor/projects/encoded-cursor-root/agent-transcripts/"
        for name in ("cursor-a.jsonl", "cursor-b.jsonl"):
            log = self.logs(cursor_root + name, {
                "role": "user", "message": {"content":
                    "<manually_attached_skills>\nSkill Name: outline\n</manually_attached_skills>"},
            })
            os.utime(log, (946684800, 946684800))

        result = snapshot(self.home, True)
        self.assertEqual(result["sessions"], {"claude": 1, "codex": 1, "pi": 1, "cursor": 2})
        self.assertCountEqual(
            [(use["agent"], use["project"]) for use in result["uses"]],
            [("claude", "Project 2"), ("codex", "Project 2"), ("pi", "Project 1"),
             ("cursor", "Project 3"), ("cursor", "Project 3")],
        )
        self.assertEqual({use["date"] for use in result["uses"] if use["agent"] == "cursor"}, {"2000-01-01"})
        serialized = json.dumps(result)
        for private in ("private-owner", "confidential-initiative", "encoded-private-root", "date-bucket",
                        "encoded-pi-root", "encoded-cursor-root", "private-session-id", "private-pi-id"):
            self.assertNotIn(private, serialized)

    def test_linked_skills_and_cycles(self):
        manifest = self.install("collections")
        installed = manifest.parent
        self.write(".agents/skills/collections/outline/docs/note.txt", "note")
        self.write("private-target/doc.txt", "must not contribute to the skill stats")
        linked_manifest = self.home / ".agents/skills/unmeasured/SKILL.md"
        linked_manifest.parent.mkdir()
        store = self.home / ".claude/skills"
        store.mkdir(parents=True)
        try:
            (store / "alias").symlink_to(installed.parent, target_is_directory=True)
            (store / "cycle").symlink_to(store, target_is_directory=True)
            (installed / "external").symlink_to(self.home / "private-target", target_is_directory=True)
            (installed / "linked.txt").symlink_to(self.home / "private-target/doc.txt")
            linked_manifest.symlink_to(manifest)
        except (OSError, NotImplementedError):
            self.skipTest("Directory symlinks are unavailable")
        skills = {skill["name"]: skill for skill in snapshot(self.home, False)["skills"]}
        outline = skills["outline"]
        self.assertEqual(outline["stores"], ["agents", "claude"])
        self.assertEqual(outline["details"]["group"], "collections")
        self.assertEqual(outline["details"]["path"], "~/.agents/skills/collections/outline")
        self.assertEqual(outline["details"]["files"], 2)
        self.assertEqual(outline["details"]["bytes"], manifest.stat().st_size + 4)
        self.assertEqual(outline["details"]["stores"]["claude"], {
            "path": "~/.claude/skills/alias/outline", "link": True,
        })
        self.assertNotIn("details", skills["unmeasured"])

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

        routes = (
            "/", "/app.js", "/style.css", "/vendor/ui-sdk.js", "/vendor/ui-sdk.css",
            "/vendor/fonts.css", "/vendor/fonts/instrument-serif-400-latin.woff2",
        )
        for route in routes:
            status, headers, body = get(route)
            self.assertEqual(status, 200)
            self.assertTrue(body)
            self.assertIn("connect-src 'self'", headers["Content-Security-Policy"])
        for route in ("/README.md", "/.git/config", "/data/skills.json", "/vendor/OFL.txt"):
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
