"""Read the local skill inventory and, when requested, summarize session logs."""
from __future__ import annotations

import json
import os
import re
import shlex
import stat
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path


# Earlier stores take precedence when they provide a description.
_STORES = {
    "agents": ".agents/skills",
    "claude": ".claude/skills",
    "codex": ".codex/skills",
    "cursor": ".cursor/skills",
    "pi": ".pi/skills",
    "pi-agent": ".pi/agent/skills",
    "gemini": ".gemini/skills",
}
_LOG_ROOTS = {
    "claude": ".claude/projects",
    "codex": ".codex/sessions",
    "cursor": ".cursor/projects",
    "pi": ".pi/agent/sessions",
}
_SKIP_DIRS = {".backups", ".trash", ".git", "node_modules", ".system"}
_SLUG = r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?"
_NAME = re.compile(_SLUG)
_SKILL_PATH = re.compile(rf"(?:^|[/\\])({_SLUG})[/\\]SKILL\.md$")
_CLAUDE_COMMAND = re.compile(rf"<command-name>/?((?:{_SLUG}:)*{_SLUG})</command-name>")
_CLAUDE_SLASH = re.compile(rf"\s*/((?:{_SLUG}:)*{_SLUG})(?=\s|$)")
_CODEX_DOLLAR = re.compile(r"(?<![\w$\\])\$([a-z][a-z0-9_-]*)(?![\w/-])")
_CODEX_ATTACHMENT = re.compile(rf"\[\$({_SLUG})\]\(([^\r\n]+?SKILL\.md)\)")
_CURSOR_ATTACHMENTS = re.compile(r"<manually_attached_skills>(.*?)</manually_attached_skills>", re.S)
_CURSOR_NAME = re.compile(rf"^\s*Skill Name:[ \t]+({_SLUG})[ \t]*\r?$", re.M)
_PI_SLASH = re.compile(rf"(?<!\S)/skill:({_SLUG})(?=\s|$)")
_DESCRIPTION_KEY = re.compile(r"description:[ \t]*(.*)")
_SENSITIVE_PATH = re.compile(
    r"(?<![\w:/\\])(?:file:/+|[A-Za-z]:[/\\]|\\\\|~[\w.-]*[/\\]|/|\$\{?HOME\}?[/\\])\S"
)
_ISO_DAY_PREFIX = re.compile(r"\d{4}-\d{2}-\d{2}(?:[Tt ]|$)")
_ISO_FRACTION = re.compile(r"(?<=\d\d:\d\d:\d\d)[.,](\d+)")
_TOOL_TYPES = (
    "tool_use", "toolCall", "tool-call", "tool_call", "function_call", "custom_tool_call", "local_shell_call",
)
_READ_TOOLS = {"read", "read_file", "read_text_file", "read_multiple_files"}


def _entries(directory: Path) -> Iterator[os.DirEntry[str]]:
    try:
        with os.scandir(directory) as entries:
            yield from entries
    except OSError:
        return


def _directories(directory: Path, *, links: bool) -> Iterator[Path]:
    for entry in _entries(directory):
        if entry.name in _SKIP_DIRS:
            continue
        try:
            if entry.is_dir(follow_symlinks=links):
                yield Path(entry.path)
        except OSError:
            continue


def _skill_files(root: Path) -> Iterator[Path]:
    directories = [root]
    seen = set()
    while directories:
        directory = directories.pop()
        try:
            info = directory.stat()
            if not stat.S_ISDIR(info.st_mode):
                continue
        except OSError:
            continue
        path = directory / "SKILL.md"
        try:
            if stat.S_ISREG(path.stat().st_mode):
                if _NAME.fullmatch(directory.name):
                    yield path
                continue
        except OSError:
            pass
        key = info.st_dev, info.st_ino
        if key not in seen:
            seen.add(key)
            directories.extend(sorted(_directories(directory, links=True), reverse=True))


def _description_value(value: str) -> str:
    if value.startswith('"'):
        try:
            decoded, end = json.JSONDecoder().raw_decode(value)
        except (ValueError, RecursionError):
            return ""
        rest = value[end:].strip()
        return decoded if not rest or rest.startswith("#") else ""
    if value.startswith("'"):
        match = re.fullmatch(r"'((?:[^']|'')*)'\s*(?:#.*)?", value)
        return match[1].replace("''", "'") if match else ""
    if value.startswith(("[", "{", "&", "*", "!", "|", ">")):
        return ""
    return value.split(" #", 1)[0].strip()


def _description(path: Path) -> str:
    try:
        with path.open(encoding="utf-8-sig") as file:
            if file.readline().rstrip() != "---":
                return ""
            parts = []
            block = False
            for line in file:
                if line.rstrip() in ("---", "..."):
                    description = " ".join(parts).strip()
                    # Do not expose local paths, including quoted paths with spaces.
                    return "" if _SENSITIVE_PATH.search(description) else description[:600]
                if block and (line.startswith((" ", "\t")) or not line.strip()):
                    if line.strip():
                        parts.append(line.strip())
                    continue
                block = False
                match = _DESCRIPTION_KEY.fullmatch(line.rstrip("\r\n"))
                if match:
                    value = match[1].strip()
                    block = value.split(" #", 1)[0] in ("|", "|-", "|+", ">", ">-", ">+")
                    parts = [] if block else [_description_value(value)]
    except (OSError, UnicodeError):
        pass
    return ""


def _inventory(home: Path) -> dict:
    skills = {}
    for store, root in _STORES.items():
        for path in _skill_files(home / root):
            name = path.parent.name
            entry = skills.setdefault(name, {"name": name, "description": "", "stores": []})
            if not entry["stores"] or entry["stores"][-1] != store:
                entry["stores"].append(store)
            if not entry["description"]:
                entry["description"] = _description(path)
    return skills


def _real_directory(root: Path, relative: str) -> Path | None:
    for part in relative.split("/"):
        root = root / part
        try:
            if not stat.S_ISDIR(root.lstat().st_mode):
                return None
        except OSError:
            return None
    return root


def _log_files(home: Path, agent: str) -> Iterator[Path]:
    root = _real_directory(home, _LOG_ROOTS[agent])
    if root is None:
        return
    directories = [root]
    if agent == "cursor":
        directories = [
            target for project in _directories(root, links=False)
            if (target := _real_directory(project, "agent-transcripts")) is not None
        ]
    while directories:
        for entry in _entries(directories.pop()):
            try:
                if entry.name not in _SKIP_DIRS and entry.is_dir(follow_symlinks=False):
                    directories.append(Path(entry.path))
                elif entry.name.endswith(".jsonl") and entry.is_file(follow_symlinks=False):
                    yield Path(entry.path)
            except OSError:
                continue


def _open_log(path: str, flags: int) -> int:
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular transcript")
    except OSError:
        os.close(fd)
        raise
    return fd


def _records(path: Path) -> Iterator[dict]:
    try:
        with open(path, "rb", opener=_open_log) as file:
            for line in file:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def _object(value) -> dict:
    return value if isinstance(value, dict) else {}


def _items(value) -> list | tuple:
    return value if isinstance(value, list) else ()


def _user_text(agent: str, content) -> Iterator[str]:
    if isinstance(content, str):
        yield content
    for item in _items(content):
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind in ("text", "input_text") or (kind is None and agent == "cursor"):
            text = item.get("text")
            if isinstance(text, str):
                yield text


def _manual(agent: str, text: str) -> Iterator[tuple[str, str]]:
    if agent == "claude":
        for match in _CLAUDE_COMMAND.finditer(text):
            yield match[1].rsplit(":", 1)[-1], "candidate"
        match = _CLAUDE_SLASH.match(text)
        if match:
            yield match[1].rsplit(":", 1)[-1], "candidate"
    elif agent == "codex":
        for match in _CODEX_ATTACHMENT.finditer(text):
            if _SKILL_PATH.search(match[2]):
                yield match[1], "manual"
        if not text.lstrip().startswith(("#", "<", "Base directory")):
            for match in _CODEX_DOLLAR.finditer(text):
                yield match[1], "candidate"
    elif agent == "cursor":
        for block in _CURSOR_ATTACHMENTS.finditer(text):
            for match in _CURSOR_NAME.finditer(block[1]):
                yield match[1], "manual"
    elif agent == "pi":
        for match in _PI_SLASH.finditer(text):
            yield match[1], "manual"


def _tool_input(call: dict) -> dict:
    for field in ("input", "arguments", "parameters"):
        if field in call:
            value = call[field]
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except (ValueError, RecursionError):
                    return {}
            return _object(value)
    return {}


def _shell_operands(words: list) -> Iterator[str]:
    if not words or not all(isinstance(word, str) for word in words):
        return
    program = words[0].rsplit("/", 1)[-1]
    if program in ("cat", "head", "tail"):
        start = 1
    elif program == "sed" and len(words) >= 4 and words[1] == "-n" and re.fullmatch(r"\d+(?:,\d+)?p", words[2]):
        start = 3
    else:
        return
    for index in range(start, len(words)):
        word = words[index]
        if any(symbol in word for symbol in "<>|;&"):
            break  # Do not interpret redirections, pipelines, or subsequent commands.
        if not word.startswith("-"):
            yield word


def _shell_paths(command) -> Iterator[str]:
    if isinstance(command, list):
        if (len(command) == 3 and command[0] in ("sh", "bash", "zsh", "/bin/sh", "/bin/bash", "/bin/zsh")
                and command[1] in ("-c", "-lc")):
            command = command[2]
        else:
            yield from _shell_operands(command)
            return
    if isinstance(command, str) and "\n" not in command:
        try:
            lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            yield from _shell_operands(list(lexer))
        except ValueError:
            return


def _read_paths(agent: str, call: dict, name: str, args: dict) -> Iterator[str]:
    read_tool = name.rsplit("__", 1)[-1]
    if read_tool in _READ_TOOLS:
        for field in ("path", "file_path", "filePath", "target_file"):
            value = args.get(field)
            if isinstance(value, str):
                yield value
        if read_tool == "read_multiple_files":
            for value in _items(args.get("paths")):
                if isinstance(value, str):
                    yield value
    elif agent == "codex":
        if name in ("exec_command", "shell_command"):
            yield from _shell_paths(args.get("cmd", args.get("command")))
        elif call.get("type") == "local_shell_call":
            yield from _shell_paths(_object(call.get("action")).get("command"))


def _automatic(agent: str, call: dict) -> Iterator[tuple[str, str]]:
    kind = call.get("type")
    if kind not in _TOOL_TYPES:
        return
    name = call.get("name", call.get("toolName", ""))
    if not isinstance(name, str):
        return
    if agent == "claude" and name == "Skill":
        skill = _tool_input(call).get("skill")
        if isinstance(skill, str):
            short_name = skill.rsplit(":", 1)[-1]
            if _NAME.fullmatch(short_name):
                yield short_name, "automatic"
        return
    for path in _read_paths(agent, call, name.lower(), _tool_input(call)):
        match = _SKILL_PATH.search(path.strip())
        if match:
            yield match[1], "automatic"


def _record(agent: str, row: dict) -> tuple | None:
    """Normalize only transcript envelopes, not arbitrary nested JSON objects."""
    kind = row.get("type")
    if agent == "claude":
        if kind not in ("user", "assistant") or row.get("isMeta"):
            return None
        message = row.get("message")
        role, session = kind, row.get("sessionId")
    elif agent == "codex":
        payload = row.get("payload")
        if not isinstance(payload, dict):
            return None
        if kind == "session_meta":
            return payload.get("id"), None, None, None
        if kind != "response_item":
            return None
        item = payload.get("type")
        if item in ("function_call", "custom_tool_call", "local_shell_call"):
            return None, "assistant", (payload,), row.get("timestamp")
        if item != "message":
            return None
        message = payload
        role, session = message.get("role"), None
    elif agent == "pi":
        if kind == "session":
            return row.get("id"), None, None, None
        if kind != "message":
            return None
        message = row.get("message")
        role, session = _object(message).get("role"), None
    else:  # Cursor's JSONL transcript puts the message role at the top level.
        message = row.get("message")
        role, session = row.get("role"), row.get("sessionId")
    if isinstance(message, dict) and role in ("user", "assistant"):
        return session, role, message.get("content"), row.get("timestamp") or message.get("timestamp")
    return None


def _day(timestamp) -> str | None:
    if not isinstance(timestamp, str) or not _ISO_DAY_PREFIX.match(timestamp):
        return None
    try:
        stamp = timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp
        # Python 3.10 only accepts certain fractional-second widths.
        stamp = _ISO_FRACTION.sub(lambda match: "." + match[1][:6].ljust(6, "0"), stamp)
        value = datetime.fromisoformat(stamp)
        return (value.astimezone(timezone.utc) if value.tzinfo else value).date().isoformat()
    except (ValueError, OverflowError):
        return None


def _events(agent: str, role: str | None, content) -> Iterator[tuple[str, str]]:
    if role == "user":
        for text in _user_text(agent, content):
            yield from _manual(agent, text)
    elif role == "assistant":
        for call in content if isinstance(content, tuple) else _items(content):
            if isinstance(call, dict):
                yield from _automatic(agent, call)


def _remember(dates: dict, key: tuple, day: str | None) -> None:
    current = dates.get(key)
    if current is None or (day is not None and day < current):
        dates[key] = day


def _scan_usage(home: Path, skills: dict) -> tuple[dict, list]:
    sessions, uses = {}, []
    names = set(skills)
    evidence = {}
    for agent in _LOG_ROOTS:
        session_keys = set()
        for path in _log_files(home, agent):
            session = None
            recognized = False
            dates = {}
            for row in _records(path):
                record = _record(agent, row)
                if record is None:
                    continue
                recognized = True
                session_id, role, content, timestamp = record
                if session is None and isinstance(session_id, str) and session_id:
                    session = session_id
                for index, event in enumerate(_events(agent, role, content)):
                    if index == 0:
                        day = _day(timestamp)
                    _remember(dates, event, day)
            if recognized:
                key = session if session is not None else path
                session_keys.add(key)
                for (skill, kind), date in dates.items():
                    if kind != "candidate":
                        names.add(skill)
                    _remember(evidence, (agent, key, skill, kind), date)
        sessions[agent] = len(session_keys)

    for (agent, session, skill, kind), day in evidence.items():
        manual_key = (agent, session, skill, "manual")
        candidate_key = (agent, session, skill, "candidate")
        if kind == "automatic":
            if manual_key in evidence or candidate_key in evidence:
                continue
        elif kind == "candidate":
            if skill not in names or manual_key in evidence:
                continue
            kind = "manual"
        else:
            earlier = evidence.get(candidate_key)
            if earlier is not None and (day is None or earlier < day):
                day = earlier
        uses.append({"skill": skill, "agent": agent, "date": day, "kind": kind})
    return sessions, uses


def snapshot(home: Path, include_usage: bool) -> dict:
    """Return inventory and optional usage without keeping files or session details."""
    skills = _inventory(home)
    sessions, uses = _scan_usage(home, skills) if include_usage else ({}, [])
    for use in uses:
        name = use["skill"]
        if name not in skills:
            skills[name] = {"name": name, "description": "", "stores": []}
    for skill in skills.values():
        skill["stores"].sort()
    uses.sort(key=lambda use: (use["date"] is None, use["date"] or "", use["agent"], use["skill"], use["kind"]))
    return {
        "usage_enabled": include_usage,
        "sessions": sessions,
        "skills": sorted(skills.values(), key=lambda skill: skill["name"]),
        "uses": uses,
    }
