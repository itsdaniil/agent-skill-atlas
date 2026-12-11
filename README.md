# Skill Atlas

Skill Atlas shows which AI agent skills you have installed. It can also count skill use from your local session logs.

## Run it

Install Python 3.10 or later. Open a terminal in this folder and run:

```sh
python3 serve.py
```

On Windows, use `py -3 serve.py`. Open <http://127.0.0.1:4737/> in a current browser. Press `Ctrl+C` in the terminal to stop. If the port is busy, add `--port 4738` and open the address printed in the terminal.

No Python packages, account, or internet connection are required.

## What it reads

Skill Atlas looks for `SKILL.md` files in these folders under your home directory:

| Store | Folder |
| --- | --- |
| Shared agent skills | `.agents/skills` |
| Claude Code | `.claude/skills` |
| Codex | `.codex/skills` |
| Cursor | `.cursor/skills` |
| pi | `.pi/skills`, `.pi/agent/skills` |
| Gemini | `.gemini/skills` |

To include usage, start the app with `python3 serve.py --usage`. On Windows, use `py -3 serve.py --usage`.

| Agent | Session logs under your home directory |
| --- | --- |
| Claude Code | `.claude/projects/` |
| Codex | `.codex/sessions/` |
| Cursor | `.cursor/projects/*/agent-transcripts/` |
| pi | `.pi/agent/sessions/` |

Each skill counts once per session. If you call a skill and the agent also loads it, the app counts it as a manual use. Counts are estimates. They depend on the logs your agent keeps and the formats Skill Atlas recognizes.

## Privacy

The app only listens on `127.0.0.1`. It does not run skills, change your skills or logs, send telemetry, or write a report to disk.

With `--usage`, it reads prompts and tool calls to detect skill use. The browser receives skill names, descriptions, store names, and usage counts and dates. It does not receive prompts, tool arguments, project names, or session IDs.

Keep the dashboard local. Do not forward its port or put it behind a public proxy.

## Test

Run `python3 -m unittest discover` from this folder. The tests use generated fixtures, not your skills or logs.

## License

[MIT](LICENSE)
