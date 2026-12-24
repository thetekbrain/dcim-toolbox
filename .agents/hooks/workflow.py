#!/usr/bin/env python3
"""Hooks for the agent workflow in AGENTS.md. Standard library only.

Runs in Claude Code (.claude/settings.json) and Codex (.codex/hooks.json). Codex passes
the argument "codex".

- Stop: asks for a review of changed code, a guardian run every three hours,
  and a saved handover once the context reaches the token limit.
- PreToolUse: asks the user (Codex: blocks) before a commit with unreviewed code, a failed project
  check, open to-dos or completed to-dos that are not in docs/HISTORY.md yet.
- SessionStart: hands STATUS.md to the new session.

State lives in the Git directory, so it is local and never committed.
Details: docs/entwicklerhandbuch.md, "Ablauf mit Agenten".
"""

import fcntl
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

INVALID_SETTINGS = []  # (name, value, default), reported by add_warnings.


def setting(name, default, parse, valid):
    """A limit from the environment, or the default if it is not set or invalid."""
    value = os.environ.get(name, "")
    if not value:
        return default
    try:
        number = parse(value)
        if valid(number):
            return number
    except ValueError:
        pass
    INVALID_SETTINGS.append((name, value, default))
    return default


TOKEN_LIMIT = setting("WORKFLOW_TOKEN_LIMIT", 300_000, int, lambda limit: limit > 0)
GUARDIAN_HOURS = setting("WORKFLOW_GUARDIAN_HOURS", 3, float, lambda hours: 0 <= hours < math.inf)
GUARDIAN_SECONDS = GUARDIAN_HOURS * 3600
TOKEN_STEP = 25_000  # Repeat the reminder, or ask for a new handover, after this many more.
GUARDIAN_RETRY_SECONDS = 1800
TRANSCRIPT_TAIL = 8 * 1024 * 1024
STATUS_CHARS = 8000  # The tools limit the size of hook output.
# Codex compacts the context on its own near the end of the model's context window.
WINDOW_SHARE = 0.8
CODEX = sys.argv[1:] == ["codex"]
NEW_SESSION = "/new" if CODEX else "/clear"

ROOT = Path(__file__).resolve().parents[2]
STATUS = ROOT / "STATUS.md"
KICKOFF = ROOT / "docs" / "KICKOFF.md"

SAVE_AND_CLEAR = (
    f'Follow "Token limit" in AGENTS.md: start nothing new, save the handover in STATUS.md '
    "and the active spec, then clear the session. Use the app's clear-session tool for this "
    f"session if you have one. Otherwise ask the user to type {NEW_SESSION}."
)
COMMIT = re.compile(r"\bgit(?:\s+-\S+(?:\s+[^\s;&|]+)?)*\s+commit(?=[\s;&|)]|$)")
HEREDOC = re.compile(
    r"^(?P<line>[^\n]*(?<!<)<<-?[ \t]*(['\"]?)(?P<tag>\w+)\2[^\n]*\n).*?^\s*(?P=tag)[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
SHELL_INPUT = re.compile(r"(?:^|[\s;&|/])(?:ba|da|z)?sh(?:\s[^\n;&|]*)?<<")
VERDICT = re.compile(r"^\W*VERDICT:\s*(PASS|FAIL)\W*$", re.MULTILINE)


def git(*args, env=None):
    return subprocess.run(
        ["git", "-C", str(ROOT), *args], env=env, check=True, capture_output=True
    ).stdout


def git_dir():
    """The Git directory, or None if this folder is not its own repository."""
    try:
        top, directory = git("rev-parse", "--show-toplevel", "--absolute-git-dir").decode().splitlines()
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return None
    return Path(directory) if Path(top).resolve() == ROOT else None


def code_fingerprint(directory):
    """Hash all files Git would track, except Markdown. A commit does not change it."""
    with tempfile.TemporaryDirectory() as tmp:
        # A scratch index and object store keep the real repository untouched.
        objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
        env = {
            **os.environ,
            "GIT_INDEX_FILE": f"{tmp}/index",
            "GIT_OBJECT_DIRECTORY": tmp,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": objects,
        }
        index = directory / "index"
        if index.exists():
            Path(tmp, "index").write_bytes(index.read_bytes())
        git("add", "-A", env=env)
        return hashlib.sha256(git("ls-files", "-s", "--", ".", ":(exclude)*.md", env=env)).hexdigest()


def status_hash():
    return hashlib.sha256(STATUS.read_bytes()).hexdigest() if STATUS.exists() else ""


def claude_usage(entry):
    """(tokens, limit) of a Claude Code entry, False without usage data, None if irrelevant."""
    if entry.get("isSidechain"):
        return None
    if entry.get("subtype") == "compact_boundary":
        return 0, TOKEN_LIMIT
    message = entry.get("message") or {}
    if entry.get("type") != "assistant" or message.get("model") == "<synthetic>":
        return None
    usage = message.get("usage") or {}
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
    total = sum(usage.get(key) or 0 for key in keys)
    return (total, TOKEN_LIMIT) if total else False


def codex_usage(entry):
    """Like claude_usage, for a Codex entry. A small context window lowers the limit."""
    payload = entry.get("payload") or {}
    if entry.get("type") == "compacted":
        return 0, TOKEN_LIMIT
    if entry.get("type") == "response_item" and payload.get("role") == "assistant":
        return False
    if entry.get("type") != "event_msg" or payload.get("type") != "token_count":
        return None
    info = payload.get("info") or {}
    total = (info.get("last_token_usage") or {}).get("total_tokens")
    window = info.get("model_context_window")
    limit = min(TOKEN_LIMIT, int(window * WINDOW_SHARE)) if window else TOKEN_LIMIT
    return (total, limit) if total else None


def context_usage(transcript):
    """(tokens, limit) at the last model reply. Tokens are None if there is no usage data."""
    try:
        with open(os.path.expanduser(transcript), "rb") as file:
            file.seek(0, os.SEEK_END)
            file.seek(max(0, file.tell() - TRANSCRIPT_TAIL))
            lines = file.read().splitlines()
    except (OSError, TypeError):
        return None, TOKEN_LIMIT
    replies = False
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        usage = codex_usage(entry) if CODEX else claude_usage(entry)
        if usage:
            return usage
        replies = replies or usage is False
    return (None if replies else 0), TOKEN_LIMIT


def todos():
    """Number of open and completed items under "Work in Progress" in STATUS.md."""
    if not STATUS.exists():
        return 0, 0
    text = STATUS.read_text(encoding="utf-8", errors="replace")
    section = re.search(r"^## Work in Progress\s*$(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    marks = re.findall(r"^\s*[-*] \[([ xX])\]", section.group(1), re.MULTILINE) if section else []
    return marks.count(" "), len(marks) - marks.count(" ")


@contextmanager
def locked_state(directory):
    path = directory / "agent-workflow.json"
    with open(directory / "agent-workflow.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text())
        except (OSError, ValueError):
            state = {}
        yield state
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, indent=2))
        temporary.replace(path)


def session(state, data):
    sessions = state.setdefault("sessions", {})
    key = data.get("session_id", "unknown")
    current = sessions.pop(key, {})
    sessions[key] = current  # Newest last.
    for old in list(sessions)[:-20]:
        del sessions[old]
    return current


def context(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def block(reason):
    return {"decision": "block", "reason": reason}


def ensure_baseline(state, fingerprint):
    """The template itself and everything before the end of the kickoff needs no review."""
    if "reviewed" not in state or KICKOFF.exists():
        state["reviewed"] = fingerprint
        state["guardian"] = {"time": time.time(), "code": fingerprint}
        state.pop("guardian_failure", None)


def on_session_start(data, state, directory):
    fingerprint = code_fingerprint(directory)
    ensure_baseline(state, fingerprint)
    session(state, data)
    parts = []
    if data.get("source") != "resume" and STATUS.exists():
        text = STATUS.read_text(encoding="utf-8", errors="replace")
        if len(text) > STATUS_CHARS:
            text = text[:STATUS_CHARS] + "\n[Shortened. Read STATUS.md for the rest.]"
        parts.append("Handover from STATUS.md. Compare it with the actual files:\n\n" + text)
    if fingerprint != state["reviewed"]:
        parts.append("Workflow: the code contains changes that the reviewer has not approved yet.")
    return context("SessionStart", "\n\n".join(parts)) if parts else None


def is_commit(command):
    """Ignores text that is only written to a file, unless a shell reads it."""

    def keep(match):
        return match.group(0) if SHELL_INPUT.search(match["line"]) else match["line"]

    return bool(COMMIT.search(HEREDOC.sub(keep, command)))


def on_pre_tool_use(data, state, directory):
    if not is_commit((data.get("tool_input") or {}).get("command", "")):
        return None
    fingerprint = code_fingerprint(directory)
    ensure_baseline(state, fingerprint)
    problems = []
    if fingerprint != state["reviewed"]:
        problems.append("the reviewer has not approved the current code")
    if state.get("guardian_failure"):
        problems.append("the last project check (guardian) failed")
    unfinished, completed = todos()
    if unfinished:
        problems.append(f"STATUS.md still has {unfinished} open to-do(s)")
    elif completed:
        problems.append("the completed to-dos are not in docs/HISTORY.md yet")
    if not problems:
        return None
    text = " and ".join(problems)
    text = text[0].upper() + text[1:]
    if CODEX:  # Codex does not support "ask".
        decision, reason = "deny", (
            f"Commit blocked. {text}. Resolve this first. If the user wants to commit anyway, "
            "ask them to run the commit in their own terminal."
        )
    else:
        decision, reason = "ask", f"Commit anyway? {text}."
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


def on_post_tool_use(data, state, directory):
    if data.get("agent_id"):
        return None  # Subagents have their own context.
    tokens, limit = context_usage(data.get("transcript_path"))
    if tokens is None or tokens < limit:
        return None
    current = session(state, data)
    current.setdefault("status_at_limit", status_hash())
    if tokens < current.get("reminded", -TOKEN_STEP) + TOKEN_STEP:
        return None
    current["reminded"] = tokens
    return context(
        "PostToolUse",
        f"The context has {tokens:,} tokens, the limit is {limit:,}. "
        f"Finish only the current small step. {SAVE_AND_CLEAR}",
    )


def on_subagent_start(data, state, directory):
    # Approval counts for the code as it was when the check started.
    checks = state.setdefault("checks", {})
    agent = data.get("agent_id", "")
    # Only a guardian first started after a FAIL can clear it, not a resumed one.
    failure = state.get("guardian_failure")
    if failure and data.get("agent_type") == "guardian":
        if agent not in checks and agent not in failure["failed"]:
            failure["newer"].append(agent)
    checks[agent] = code_fingerprint(directory)
    for old in list(checks)[:-200]:  # Enough that a resumed agent is still known.
        del checks[old]


def record_guardian_verdict(state, agent, verdict):
    """A FAIL stays until a guardian that started after it passes."""
    if verdict == "FAIL":
        failure = state.setdefault("guardian_failure", {"failed": []})
        failure["failed"].append(agent)
        failure["newer"] = []
    elif agent in state.get("guardian_failure", {}).get("newer", []):
        del state["guardian_failure"]


def on_subagent_stop(data, state, directory):
    verdicts = VERDICT.findall(data.get("last_assistant_message") or "")
    if not verdicts:
        if data.get("stop_hook_active"):
            return None  # Not recorded, so the check stays due.
        return block('End your report with the line "VERDICT: PASS" or "VERDICT: FAIL".')
    agent = data.get("agent_id", "")
    if data.get("agent_type") == "guardian":
        record_guardian_verdict(state, agent, verdicts[-1])  # Even without a start event.
    # Kept, because the agent can be resumed. A resumed agent without a new start
    # event then approves only the code it originally saw.
    checked = state.get("checks", {}).get(agent)
    if checked is None:
        return None
    if data.get("agent_type") == "guardian":
        state["guardian"] = {"time": time.time(), "code": checked}
    elif verdicts[-1] == "PASS":
        state["reviewed"] = checked
    else:
        state["review_asked"] = checked  # The findings are known. Ask again after a change.
    return None


def on_stop(data, state, directory):
    current = session(state, data)
    tokens, limit = context_usage(data.get("transcript_path"))
    if tokens is None and not current.get("usage_warned"):
        current["usage_warned"] = True
        return {
            "systemMessage": "Workflow: no token usage found in the transcript. The token limit is "
            "not being watched in this session. Check context_usage in .agents/hooks/workflow.py."
        }

    if tokens and tokens >= limit:
        return at_token_limit(current, tokens, limit)

    # Another agent is still working. The main agent only waits for it.
    waiting = any(
        task.get("type") in ("subagent", "teammate", "workflow") and task.get("status") == "running"
        for task in data.get("background_tasks") or []
    )
    if waiting:
        return None
    if data.get("stop_hook_active"):
        return None

    fingerprint = code_fingerprint(directory)
    ensure_baseline(state, fingerprint)
    now = time.time()
    requests = []
    if fingerprint not in (state["reviewed"], state.get("review_asked")):
        state["review_asked"] = fingerprint
        requests.append(
            "The code changed since the last approved review. If the to-do list is complete, run the "
            "reviewer agent now. If the work is unfinished or waits for the user, end the turn."
        )
    guardian = state["guardian"]
    if (
        fingerprint != guardian["code"]
        and now - guardian["time"] >= GUARDIAN_SECONDS
        and now - state.get("guardian_asked", 0) >= GUARDIAN_RETRY_SECONDS
    ):
        state["guardian_asked"] = now
        requests.append("The periodic project check is due. Run the guardian agent now.")
    if requests:
        return block(" ".join(requests) + ' Handle findings as described in "Agent roles" in AGENTS.md.')
    return None


def at_token_limit(current, tokens, limit):
    status = status_hash()
    before = current.setdefault("status_at_limit", status)
    if status != before:
        saved = current.setdefault("saved_tokens", tokens)
        if tokens < saved + TOKEN_STEP:
            return {
                "systemMessage": f"Token limit reached ({tokens:,}). The handover is saved in "
                f"STATUS.md. Clear the session with {NEW_SESSION}, then continue."
            }
        # Work went on after the handover, so it is outdated.
        current.update(status_at_limit=status, save_requests=0)
        del current["saved_tokens"]
    if current.get("save_requests", 0) >= 2:
        current["save_requests"] = 0
        return {
            "systemMessage": f"Token limit reached ({tokens:,}), but STATUS.md was not updated. "
            "Ask for the handover before you clear the session."
        }
    current["save_requests"] = current.get("save_requests", 0) + 1
    return block(f"The context has {tokens:,} tokens, the limit is {limit:,}. {SAVE_AND_CLEAR}")


def add_warnings(output, data, state):
    """Tell the user once per session about each invalid setting. Keeps the other output."""
    if not INVALID_SETTINGS:
        return output
    warned = session(state, data).setdefault("warned_settings", [])
    messages = []
    for name, value, default in INVALID_SETTINGS:
        if [name, value] not in warned:
            warned.append([name, value])
            messages.append(f"Workflow: {name}={value!r} is invalid. Using the default {default:,}.")
    if not messages:
        return output
    output = dict(output or {})
    if "systemMessage" in output:
        messages.insert(0, output["systemMessage"])
    output["systemMessage"] = "\n".join(messages)
    return output


HANDLERS = {
    "SessionStart": on_session_start,
    "PreToolUse": on_pre_tool_use,
    "PostToolUse": on_post_tool_use,
    "SubagentStart": on_subagent_start,
    "SubagentStop": on_subagent_stop,
    "Stop": on_stop,
}


def main():
    data = json.load(sys.stdin)
    handler = HANDLERS.get(data.get("hook_event_name"))
    directory = git_dir()
    if handler is None or directory is None:
        return
    with locked_state(directory) as state:
        output = add_warnings(handler(data, state, directory), data, state)
    if output:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
