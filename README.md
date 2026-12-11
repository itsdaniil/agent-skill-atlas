# Skill Atlas

Skill Atlas is a local dashboard for installed AI agent skills. Browse your skills, see where they are installed, and check how often you use them.

![Skill Atlas dashboard with sample data, showing installed skills, usage charts, and the searchable skill list](dashboard.png)

## Run it

Install Python 3.10 or later. Open a terminal in this folder and run:

```sh
python3 serve.py
```

On Windows, use `py -3 serve.py`. Open <http://127.0.0.1:4737/> in a current browser. Press `Ctrl+C` in the terminal to stop. If the port is busy, add `--port 4738` and open the address printed in the terminal.

No Python packages, account, or internet connection are required.

Use **Find skill** or press `Ctrl+K` (`⌘K` on macOS) to search. Select a skill to see its details. Select **Refresh** to scan again.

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

The dashboard displays your skills' paths relative to your home folder. With `--usage`, it reads prompts and tool calls to detect skill use. The browser receives usage counts, dates, and anonymous labels such as `Project 1`. It does not receive raw prompts, tool arguments, project names, or session IDs.

Keep the dashboard local. Do not forward its port or put it behind a public proxy.

## Test

Run `python3 -m unittest discover` from this folder. The tests use generated fixtures, not your skills or logs.

## License

Skill Atlas uses the [MIT license](LICENSE). See [third-party licenses and sources](vendor/ATTRIBUTION.txt) for the bundled UI and fonts.
