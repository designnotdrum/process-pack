#!/usr/bin/env python3
"""
pp_skills: puts a repository's active skills where every harness looks.

`sync` copies the skills that .process/harness.json names under active_skills
to .agents/skills, which Codex, OpenCode and Gemini CLI read. Claude Code
doesn't read that folder and gets the skills from the plugin, so no harness
lists one twice.
.process/skills.json records the version and a hash of every copied file.

`check` changes nothing. It names each copy that differs from this
version of the pack, and exits 1 when there is one.

Usage, inside the repository:
  python3 pp_skills.py sync
  python3 pp_skills.py check

Standard library only. Tests: python3 self_test.py
"""
import hashlib
import json
import sys
from pathlib import Path

PACK = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PACK / "hooks" / "harness-common"))

import harness_common as hc  # noqa: E402

COPIES = ".agents/skills"
# OpenCode and Gemini CLI read more than one of these, so a name in two of them is a clash.
OTHER_FOLDERS = (".claude/skills", ".opencode/skills", ".gemini/skills")
RECORD = ".process/skills.json"


class Refused(Exception):
    """Going on would overwrite or hide something that isn't the pack's."""


def digest(data):
    # Git may check text out with other line endings.
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def active_skills(harness):
    return [n for n in harness.get("active_skills") or [] if (PACK / "skills" / str(n) / "SKILL.md").is_file()]


def wanted_files(harness):
    """Every file the repository should have from the pack: path -> content."""
    files = {}
    for name in active_skills(harness):
        folder = PACK / "skills" / name
        for path in sorted(folder.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                files[f"{COPIES}/{name}/{path.relative_to(folder).as_posix()}"] = path.read_bytes()
    return files


def recorded_files(root):
    try:
        files = json.loads((root / RECORD).read_text()).get("files")
    except (OSError, ValueError, AttributeError):
        return {}
    return files if isinstance(files, dict) else {}


def clashes(root, harness, files, recorded):
    """What stops a sync: files that aren't ours, and names a harness would list twice."""
    found = []
    shared = root / COPIES
    for folder in OTHER_FOLDERS:
        other = root / folder
        if other.is_dir() and shared.is_dir() and other.resolve() == shared.resolve():
            found.append(f"{folder} is a link to {COPIES}: Claude Code would list each skill twice, from there and from the plugin")
            continue
        found += [f"{folder}/{n} has the name of an active skill" for n in active_skills(harness) if (other / n / "SKILL.md").is_file()]
    for rel in sorted({*files, *recorded}):
        path = root / rel
        if not path.is_file():
            continue
        now = digest(path.read_bytes())
        if now != recorded.get(rel) and now != digest(files.get(rel, b"")):
            found.append(f"{rel} was changed here, or isn't from process-pack")
    if files and hc.run_git(root, "check-ignore", "-q", next(iter(files))) is not None:
        found.append(f"{COPIES} is in .gitignore, so a fresh clone wouldn't have the skills")
    return found


def load(root):
    harness = hc.load_harness(root)
    if harness is None:
        raise Refused(f"no active {hc.HARNESS_RELATIVE_PATH} here")
    return harness


def check(root):
    """What differs from this version of the pack, one sentence each."""
    root = Path(root)
    harness = load(root)
    files, recorded = wanted_files(harness), recorded_files(root)
    found = []
    for rel, content in files.items():
        path = root / rel
        if not path.is_file():
            found.append(f"{rel} is missing")
        elif digest(path.read_bytes()) != digest(content):
            found.append(f"{rel} differs from process-pack {hc.installed_pack_version()}")
    found += [f"{rel} is no longer needed" for rel in recorded if rel not in files and (root / rel).is_file()]
    return found


def sync(root):
    """Bring the repository up to this version of the pack. Returns the paths written or removed."""
    root = Path(root)
    harness = load(root)
    files, recorded = wanted_files(harness), recorded_files(root)
    found = clashes(root, harness, files, recorded)
    if found:
        raise Refused("nothing was changed.\n  " + "\n  ".join(found))
    record = {"pack_version": hc.installed_pack_version(), "files": {rel: digest(data) for rel, data in files.items()}}
    files = {**files, RECORD: (json.dumps(record, indent=2) + "\n").encode()}
    touched = []
    for rel, content in files.items():
        path = root / rel
        if path.is_file() and digest(path.read_bytes()) == digest(content):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        touched.append(rel)
    for rel in recorded:
        path = root / rel
        if rel not in files and path.is_file():
            path.unlink()
            touched.append(rel)
            for folder in path.parents:
                if folder == root / COPIES or root not in folder.parents or any(folder.iterdir()):
                    break
                folder.rmdir()
    return touched


def main():
    if sys.argv[1:] not in (["sync"], ["check"]):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    root = hc.repo_root(".")
    try:
        if root is None:
            raise Refused("not inside a git repository")
        harness = load(root)
        for name in harness.get("active_skills") or []:
            if name not in active_skills(harness):
                print(f"[pp-skills] `{name}` is not a process-pack skill, so it isn't copied.", file=sys.stderr)
        found = sync(root) if sys.argv[1] == "sync" else check(root)
    except Refused as e:
        print(f"[pp-skills] Stopped: {e}", file=sys.stderr)
        return 2
    for line in found:
        print(f"[pp-skills] {line}")
    if sys.argv[1] == "sync":
        print(f"[pp-skills] {len(active_skills(harness))} skill(s) in {COPIES}, {len(found)} file(s) changed.")
        return 0
    print("[pp-skills] Out of date: run `sync`." if found else "[pp-skills] Up to date.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
