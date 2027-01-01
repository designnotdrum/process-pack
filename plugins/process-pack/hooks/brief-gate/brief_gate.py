#!/usr/bin/env python3
"""
brief-gate: runs before a tool that starts another agent, and refuses a brief
that lacks a part the dispatch-brief skill requires.

Only in a repository whose .process/harness.json has "brief_check": true.

It looks for six of the eleven blocks: the ones whose absence does harm, and
that can be told from the text. It accepts many wordings, so a complete brief
isn't refused over how it is phrased. It can't tell whether a part is good.

Passes always:
  - a brief with a line that starts with "Lookup:", for a small question
  - agent types that only read, such as Explore
  - a follow-up to an agent that already runs
  - anything it can't read, such as an encrypted brief or a file on another machine
  - PROCESS_PACK_SKIP_GATE="<reason>" in the environment

Claude Code and Codex run it as a PreToolUse hook, Gemini CLI as a BeforeTool
hook, and OpenCode through a small plugin. This file needs nothing else from
the pack, because pp_skills.py copies it into repositories.

Exit codes: 0 = allow, 2 = refuse (reason on stderr).
Standard library only. Tests: python3 self_test.py
"""
import json
import os
import re
import sys
from pathlib import Path

DELEGATE_TOOL = re.compile(r"^(Agent|Task|task|invoke_agent)$|(delegate_task|spawn_agent)$")
# Codex can hand a hook the message encrypted: one long word.
ENCRYPTED = re.compile(r"[\w+/=-]{100,}")
READ_ONLY_AGENTS = {"explore", "explorer", "plan", "claude-code-guide", "web-fetch", "codebase_investigator", "cli_help"}
LOOKUP = re.compile(r"^\W*lookup\b[^:\n]{0,20}:", re.I | re.M)
BRIEF_FILE = re.compile(r"[~\w./-]+\.(?:md|txt)\b")
POINTS_AT_BRIEF = re.compile(r"\b(brief|instructions?|follow|task|read)\b", re.I)

# name, what to write, how to recognize it
PARTS = [
    ("repo", "which repository or path, and who it commits as",
     r"\brepo(sitory)?\b|\bworktree\b|\bcheckout\b|\bclone\b|(^|[\s`'\"(])(~|\.{1,2})?/\w|\b[\w.-]+/[\w.-]+"),
    ("isolation", "its own worktree or branch, or that it only reads",
     r"worktree|isolat|sandbox|container|read-?\s?only|\bbranch|\bclone\b|\bcheck(ing)? ?out\b|separate (copy|folder)|own (copy|folder)"
     r"|(don'?t|do not|never|no) (edit|change|write|commit|modify)|(change|edit|modify|write) nothing"),
    ("blocked", "what it does when it can't go on",
     r"\bblock(s|ed|er|ers|ing)?\b|\bstuck\b|escalat|\bstop (and|if|when)\b|\b(if|when)\b[^.\n]{0,60}(can'?t|cannot|can not|unable|isn'?t possible|not possible|unclear|fails?|missing)"
     r"|come back to|ask (me|us|back|first|the)\b|\bask\b\W*$"),
    ("report", "what it sends back, with the evidence",
     r"\breport|\breturn|\breply|\brespond|\banswer|(send|hand|come|write) (\w+ )?back|summar|deliver|tell me|\boutput\b|\blist (the|each|every|all)\b"),
    ("out of scope", "what it must leave alone",
     r"\bscope\b|don'?t|do not|\bnever\b|\bonly\b|must not|mustn'?t|\bleave\b|off[- ]limits|\bavoid\b|nothing else|stay (in|within|inside)|not yours|(change|edit|touch) nothing"),
    ("why", "the goal above the task, and the reason for it",
     r"\bgoal|because|\bso that\b|\bwhy\b|\breason|purpose|\bintent|objective|\bepic\b|\bparent\b|in order to|\baim|exists? (to|for)|\bmatters?\b|part of"),
]


def settings(cwd):
    folder = Path(cwd).resolve()
    for place in (folder, *folder.parents):
        path = place / ".process" / "harness.json"
        if path.is_file():
            data = json.loads(path.read_text())
            return data if isinstance(data, dict) and data.get("enabled") is not False else {}
        if (place / ".git").exists():
            break
    return {}


def brief_text(tool_input):
    texts = [tool_input.get(k) for k in ("prompt", "task", "message", "instructions")]
    items = tool_input.get("items")
    texts += [i.get("text") for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    return "\n".join(t for t in texts if isinstance(t, str)).strip()


def text_of_named_files(text, cwd):
    """What the brief files that the text points at say. None when one of them isn't on this machine."""
    found = []
    for match in BRIEF_FILE.finditer(text):
        name = match.group()
        if not POINTS_AT_BRIEF.search(text[max(0, match.start() - 40):match.end()]):
            continue
        path = Path(cwd) / Path(name).expanduser()
        try:
            found.append(path.read_text()[:200_000])
        except (OSError, UnicodeDecodeError):
            if name.startswith(("/", "~")) or "brief" in path.name.lower():
                return None
    return "\n".join(found)


def refusal(payload, env):
    """Why this call is refused, or None to let it through."""
    tool_input = payload.get("tool_input")
    if not DELEGATE_TOOL.search(str(payload.get("tool_name"))) or not isinstance(tool_input, dict):
        return None
    cwd = payload.get("cwd") or os.getcwd()
    if env.get("PROCESS_PACK_SKIP_GATE") or settings(cwd).get("brief_check") is not True:
        return None
    kind = next((tool_input[k] for k in ("subagent_type", "agent_type", "agent_name") if tool_input.get(k)), "")
    text = brief_text(tool_input)
    if not text or tool_input.get("task_id") or str(kind).lower() in READ_ONLY_AGENTS:
        return None
    if LOOKUP.search(text) or ENCRYPTED.fullmatch(text):
        return None
    files = text_of_named_files(text, cwd)
    if files is None:
        return None
    text = f"{text}\n{files}"
    if tool_input.get("isolation") in ("worktree", "remote"):
        text += "\nworktree"
    missing = [(name, hint) for name, hint, pattern in PARTS if not re.search(pattern, text, re.I | re.M)]
    if not missing:
        return None
    parts = "\n".join(f"- {name}: {hint}" for name, hint in missing)
    return (
        f"[brief-gate] This brief lacks:\n{parts}\n"
        "Add a line for each, or load the `dispatch-brief` skill for the whole contract. "
        "For a small question that changes nothing, start the brief with `Lookup:`."
    )


def main():
    try:
        reason = refusal(json.loads(sys.stdin.read() or "{}"), os.environ)
    except Exception as e:  # a fault in the check must not stop the work
        print(f"[brief-gate] skipped: {type(e).__name__}: {e}", file=sys.stderr)
        return 0
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
