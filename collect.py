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


def _mtime_day(timestamp: float) -> str | None:
    try:
        return datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def _skill_stats(path: Path) -> dict | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with open(path, encoding="utf-8", errors="replace", opener=_open_regular_file) as file:
            modified = _mtime_day(os.fstat(file.fileno()).st_mtime)
            lines = sum(1 for _ in file)
        files = size = 0
        directories = [path.parent]
        while directories:
            with os.scandir(directories.pop()) as entries:
                for entry in entries:
                    if entry.name == ".DS_Store":
                        continue
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode) and entry.name not in _SKIP_DIRS:
                        directories.append(entry.path)
                    elif stat.S_ISREG(info.st_mode):
                        files += 1
                        size += info.st_size
    except OSError:
        # A partial scan is not a count of the skill's files.
        return None
    return {"modified": modified, "files": files, "lines": lines, "bytes": size}


def _store_location(home: Path, real_home: str, directory: Path) -> dict:
    relative = directory.relative_to(home)
    return {
        "path": "~/" + relative.as_posix(),
        "link": os.path.realpath(directory) != os.path.join(real_home, relative),
    }


def _inventory(home: Path) -> dict:
    skills = {}
    real_home = os.path.realpath(home)
    for store, root in _STORES.items():
        store_root = home / root
        for path in _skill_files(store_root):
            name = path.parent.name
            entry = skills.get(name)
            if entry is None:
                entry = skills[name] = {"name": name, "description": "", "stores": []}
                if (stats := _skill_stats(path)) is not None:
                    parts = path.parent.relative_to(store_root).parts
                    entry["details"] = {
                        "group": parts[0] if store == "agents" and len(parts) > 1 else None,
                        "path": "~/" + path.parent.relative_to(home).as_posix(),
                        **stats,
                        "stores": {},
                    }
            if not entry["stores"] or entry["stores"][-1] != store:
                entry["stores"].append(store)
                if "details" in entry:
                    entry["details"]["stores"][store] = _store_location(home, real_home, path.parent)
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


def _open_regular_file(path: str, flags: int) -> int:
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
    except OSError:
        os.close(fd)
        raise
    return fd


def _records(path: Path) -> Iterator[dict]:
    try:
        with open(path, "rb", opener=_open_regular_file) as file:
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
    cwd = None
    if agent == "claude":
        if kind not in ("user", "assistant") or row.get("isMeta"):
            return None
        message = row.get("message")
        role, session = kind, row.get("sessionId")
        cwd = row.get("cwd")
    elif agent == "codex":
        payload = row.get("payload")
        if not isinstance(payload, dict):
            return None
        if kind == "session_meta":
            return payload.get("id"), None, None, None, payload.get("cwd")
        if kind == "turn_context" or (kind == "response_item" and payload.get("type") == "turn_context"):
            return None, None, None, None, payload.get("cwd")
        if kind != "response_item":
            return None
        item = payload.get("type")
        if item in ("function_call", "custom_tool_call", "local_shell_call"):
            return None, "assistant", (payload,), row.get("timestamp"), None
        if item != "message":
            return None
        message = payload
        role, session = message.get("role"), None
    elif agent == "pi":
        if kind == "session":
            return row.get("id"), None, None, None, row.get("cwd")
        if kind != "message":
            return None
        message = row.get("message")
        role, session = _object(message).get("role"), None
    else:  # Cursor's JSONL transcript puts the message role at the top level.
        message = row.get("message")
        role, session = row.get("role"), row.get("sessionId")
        cwd = row.get("cwd")
    if isinstance(message, dict) and role in ("user", "assistant"):
        return session, role, message.get("content"), row.get("timestamp") or message.get("timestamp"), cwd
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


def _project_cwd(value) -> tuple[str, str] | None:
    if isinstance(value, str) and "\0" not in value and os.path.isabs(value):
        return "cwd", os.path.normpath(value)
    return None


def _provider_project(home: Path, agent: str, path: Path) -> tuple[str, str] | None:
    if agent != "codex":  # Codex's directories partition transcripts by date, not by project.
        parts = path.relative_to(home / _LOG_ROOTS[agent]).parts
        if len(parts) > 1:
            return agent, parts[0]
    return None


def _project_order(project: tuple[str, str]) -> tuple:
    return project[0] != "cwd", project


def _transcript_day(path: Path) -> str | None:
    # Cursor transcripts may omit event timestamps; the file date is the only
    # available time signal in that format.
    try:
        info = path.lstat()
    except OSError:
        return None
    return _mtime_day(info.st_mtime) if stat.S_ISREG(info.st_mode) else None


def _earlier(observation: tuple, previous: tuple | None) -> tuple:
    if previous is None:
        return observation
    day, project = observation
    old_day, old_project = previous
    if (day is None, day, project is None, project) < (old_day is None, old_day, old_project is None, old_project):
        return observation
    return previous


def _remember(evidence: dict, key: tuple, observation: tuple) -> None:
    evidence[key] = _earlier(observation, evidence.get(key))


def _scan_usage(home: Path, skills: dict) -> tuple[dict, list]:
    sessions, accepted = {}, []
    names = set(skills)
    evidence = {}
    session_projects = {}
    cursor_days = {}
    for agent in _LOG_ROOTS:
        session_keys = set()
        for path in _log_files(home, agent):
            session = None
            recognized = False
            project = first_project = None
            observations = {}
            for row in _records(path):
                record = _record(agent, row)
                if record is None:
                    continue
                recognized = True
                session_id, role, content, timestamp, cwd = record
                if (observed_project := _project_cwd(cwd)) is not None:
                    project = observed_project
                    if first_project is None:
                        first_project = project
                if session is None and isinstance(session_id, str) and session_id:
                    session = session_id
                for index, event in enumerate(_events(agent, role, content)):
                    if index == 0:
                        day = _day(timestamp)
                    _remember(observations, event, (day, project))
            if recognized:
                key = session if session is not None else path
                session_keys.add(key)
                fallback = first_project or _provider_project(home, agent, path)
                if fallback is not None:
                    scoped_key = agent, key
                    previous = session_projects.get(scoped_key)
                    if previous is None or _project_order(fallback) < _project_order(previous):
                        session_projects[scoped_key] = fallback
                if agent == "cursor" and any(day is None for day, _ in observations.values()):
                    day = _transcript_day(path)
                    if day is not None:
                        cursor_days[key] = min(day, cursor_days.get(key, day))
                for (skill, kind), observation in observations.items():
                    if kind != "candidate":
                        names.add(skill)
                    _remember(evidence, (agent, key, skill, kind), observation)
        sessions[agent] = len(session_keys)

    for (agent, session, skill, kind), observation in evidence.items():
        key = agent, session, skill
        manual_key = (*key, "manual")
        candidate_key = (*key, "candidate")
        if kind == "automatic":
            if manual_key in evidence or candidate_key in evidence:
                continue
        elif kind == "candidate":
            if skill not in names or manual_key in evidence:
                continue
            kind = "manual"
        if kind == "manual":
            # Keep the manual classification without losing an earlier read.
            for alternate in (candidate_key, (*key, "automatic")):
                if alternate in evidence:
                    observation = _earlier(evidence[alternate], observation)
        day, project = observation
        if day is None and agent == "cursor":
            day = cursor_days.get(session)
        accepted.append((agent, skill, day, kind, project or session_projects.get((agent, session))))

    labels = {
        project: f"Project {index}"
        for index, project in enumerate(sorted(
            {item[4] for item in accepted if item[4] is not None}, key=_project_order,
        ), 1)
    }
    uses = [
        {"skill": skill, "agent": agent, "date": day, "kind": kind, "project": labels.get(project, "Unknown")}
        for agent, skill, day, kind, project in accepted
    ]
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
    uses.sort(key=lambda use: (
        use["date"] is None, use["date"] or "", use["agent"], use["skill"], use["kind"], use["project"],
    ))
    return {
        "usage_enabled": include_usage,
        "sessions": sessions,
        "skills": sorted(skills.values(), key=lambda skill: skill["name"]),
        "uses": uses,
    }
