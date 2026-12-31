#!/usr/bin/env python3
"""A Claude Code PreToolUse hook: before a `git push`, scrub what it sends with your patterns file, and block the push
when a pattern matches. It reads the tree of HEAD and of every branch or tag that the push names, and what each commit
that the remote does not have yet adds: lines, file names and its message, without the lines that say who signed it.

The patterns file is $FLEET_AUDIT_PATTERNS, else .fleet-audit/scrub-patterns.txt inside the repository (keep that
folder out of git). With no patterns file, the push goes ahead. A match exits 2 with the pattern numbers and the file
or commit names, never the matched text; that blocks the command and tells the agent what to fix. So does a patterns file
that cannot be used, because then nobody looked. It changes no file.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

if {"-h", "--help"} & set(sys.argv[1:]):
    print(__doc__)
    raise SystemExit(0)

try:
    from fleet_audit.scrub import not_pushed, scrub
except ImportError:  # running from a clone or the plugin folder: use the source beside this file
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from fleet_audit.scrub import not_pushed, scrub

ARG = r"""(?:"[^"]*"|'[^']*'|[^\s;&|()"'])+"""
GIT_DIR = rf"(?:--git-dir[=\s]\s*|GIT_DIR=)({ARG})"
# a quote can stand before git, as in sh -c 'git push'; the words after push are read up to the end of the command
PUSH = re.compile(rf"""(?:^|[;&|(\s/"'`\\])((?:GIT_DIR={ARG}\s+(?:\w+={ARG}\s+)*)?)git"""
                  rf"""((?:\s+-[Cc]\s+{ARG}|\s+--(?:git-dir|work-tree|namespace)\s+{ARG}|\s+-[\w-]+(?:={ARG})?)*)"""
                  rf"""\s+push\b((?:[^\S\n]+{ARG}|\\\n)*)""")
WITH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
CD = re.compile(r"""(?:^|[;&|(\s"'])cd\s+("[^"]+"|'[^']+'|[^\s;&|)]+)\s*(?=&&|\|\||;|\n)""")


def named(words: str) -> tuple[list[str], str]:
    """What the words after `push` send beside HEAD (branch and tag names, or a whole folder of refs), and the remote."""
    found, plain, skip = [], [], False
    for word in (w.strip("\"'") for w in re.findall(ARG, words)):
        if skip or word in WITH_VALUE:
            skip = not skip
        elif word in ("--delete", "-d"):  # takes the named refs down, and sends nothing
            return [], ""
        elif word in ("--all", "--branches", "--mirror", "--tags", "--follow-tags"):
            found += ["refs/tags/*"] if "tags" in word else ["refs/*"] if word == "--mirror" else ["refs/heads/*"]
        elif word != "\\" and not re.match(r"-|\d*[<>]", word):  # 2>&1 is no branch
            plain.append(word)
    refs = [w.lstrip("+") for w in plain[1:] if w != "tag"]  # the first one is the remote
    if any(re.search(r"[$`]", r.split(":")[0]) for r in refs):  # a name in a variable can be any branch or tag
        found += ["refs/heads/*", "refs/tags/*"]
    if ":" in refs:  # sends every branch that the other side has too
        found += ["refs/heads/*"]
    found += [src for src in (r.split(":")[0] for r in refs) if src and not re.search(r"[$`]", src)]  # :name deletes, and sends nothing
    option = re.search(rf"--repo[=\s]\s*({ARG})", words)
    return found, plain[0] if plain else option[1].strip("\"'") if option else ""


def pushes(command: str, cwd: Path) -> list[tuple[Path, list[str], str]]:
    """The session's folder, then the folder of each push (after every `cd` before it, with each -C or --git-dir of its
    own), what the push names and the remote it names."""
    found: list[tuple[Path, list[str], str]] = [(cwd, [], "")]
    for push in PUSH.finditer(command):
        where = cwd
        steps = [cd[1] for cd in CD.finditer(command, 0, push.start(2))] + re.findall(rf"\s-C\s+({ARG})", push[2])
        for step in steps + re.findall(GIT_DIR, push[1] + push[2])[-1:]:
            where = where / os.path.expanduser(os.path.expandvars(step.strip("\"'")))
        if where.is_dir():
            found.append((where, *named(push[3])))
    return found


def git(folder: str | Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True).stdout.strip()


def remote(top: str, word: str) -> str:
    """The name of the remote that a push goes to: the word can be its name, its address, or nothing."""
    for name in git(top, "remote").split():
        if word in (name, git(top, "remote", "get-url", name), git(top, "remote", "get-url", "--push", name)):
            return name
    branch = git(top, "symbolic-ref", "-q", "HEAD") or "refs/heads/none"
    return word or git(top, "for-each-ref", "--format=%(push:remotename)", branch) or "origin"


def commits(top: str, names: list[str]) -> list[str]:
    """HEAD, then each named ref that holds another commit."""
    every = git(top, "for-each-ref", "--format=%(refname)").split()  # its own * stops at a slash, and misses feature/x
    refs = [r for n in names for r in (fnmatch.filter(every, n) if "*" in n else [n])]
    seen = {git(top, "rev-parse", "-q", "--verify", "HEAD^{commit}"): "HEAD"}
    for ref in refs:
        if commit := git(top, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"):
            seen.setdefault(commit, ref)
    return [ref for commit, ref in seen.items() if commit or len(seen) == 1]


def stop(why: str) -> int:
    print(f"fleet-audit blocked this push{why}", file=sys.stderr)
    return 2


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    command = (payload.get("tool_input") or {}).get("command") or ""
    if payload.get("tool_name", "Bash") != "Bash" or not PUSH.search(command):
        return 0
    cwd = Path(payload.get("cwd") or os.getcwd())
    todo: dict[tuple[str, str], list[str]] = {}
    for folder, names, word in pushes(command, cwd):
        # inside a .git folder and in a bare repository there is no top level: use the git folder itself
        if top := git(folder, "rev-parse", "--show-toplevel") or git(folder, "rev-parse", "--absolute-git-dir"):
            todo.setdefault((top, remote(top, word)), []).extend(names)
    for (top, other), names in todo.items():
        patterns = Path(os.environ.get("FLEET_AUDIT_PATTERNS") or Path(top) / ".fleet-audit" / "scrub-patterns.txt")
        if not patterns.expanduser().is_file():
            continue
        refs = commits(top, names)
        try:
            for ref in refs:
                result = scrub(top, patterns, tree_only=True, ref=ref)
                if "error" in result:  # nobody looked
                    return stop(f", because it cannot read it: {result['error']}")
                if not result["clean"]:
                    hits = "; ".join(f"{k} in {', '.join(sorted(v))}" for k, v in result["tree"].items())
                    return stop(f": the committed tree of {Path(top).name} ({ref}) matches scrub patterns ({hits}). "
                                "Take them out of every commit that is not pushed yet (git commit --amend, or a rebase): a new "
                                "commit on top leaves them in the one before, and a push sends every commit. The matched text is not shown.")
            held = not_pushed(Path(top), patterns, refs, other)
        except (OSError, ValueError) as exc:
            return stop(f", because it could not look: {exc}")
        if held:
            hits = "; ".join(f"{k} in {', '.join(v)}" for k, v in held.items())
            return stop(f": commits of {Path(top).name} that this remote does not have yet match scrub patterns in a line, a file "
                        f"name or the message ({hits}). The files are clean now, but a push sends every commit. Make them "
                        "again without the text: git reset --soft to the last pushed commit and one new commit, or a clean copy of "
                        "an older history with `fleet-audit history`. The matched text is not shown.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
