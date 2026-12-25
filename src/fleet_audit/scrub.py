"""The scrub gate a repository passes before it is made public: patterns over the tree, the history and the commit
messages, and secrets by gitleaks, because going public publishes every commit.

The patterns come from a file you name and keep out of every repository (scrub-patterns.example.txt shows the
format). Results name a pattern by its number (p1, p2, ...) and never print the matched text, so a report can be
shared without repeating what it found. One pattern per line:

  regex                 case-insensitive Perl-style regex
  CS regex              case-sensitive
  regex==>replacement   what the history plan writes instead of a match (default: [removed])
  # comment             ignored
"""

from __future__ import annotations

import codecs
import json
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .gitutil import default_ref, is_repo, run

LOCKFILES = [":!*.lock", ":!pnpm-lock.yaml", ":!package-lock.json"]
POSIX = {"[:space:]": r"\s", "[:digit:]": "0-9", "[:alpha:]": "A-Za-z", "[:alnum:]": "A-Za-z0-9", "[:upper:]": "A-Z",
         "[:lower:]": "a-z"}


@dataclass
class Pattern:
    regex: str
    case_sensitive: bool
    replacement: str = "[removed]"


def patterns(file: str | Path) -> list[Pattern]:
    path = Path(file).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"no patterns file at {path}")
    out = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():  # some editors save a byte order mark first
        if not line.strip() or line.startswith("#"):
            continue
        cs = line.startswith("CS ")
        body = line[3:] if cs else line
        regex, _, repl = body.rpartition("==>") if "==>" in body else (body, "", "")
        out.append(Pattern(regex, cs, repl or "[removed]"))
    return out


CLASSES = {r"\d": "0-9", r"\s": "[:space:]", r"\w": "[:alnum:]_"}
ERE_TOKEN = re.compile(r"\\.|\(\?:|\[\^?\]?(?:\[:\w+:\]|\\.|[^\]\\])*\]")  # an escape, (?: or a whole [...]


def _ere_token(m: re.Match) -> str:
    tok = m[0]
    if tok == "(?:":
        return "("
    if tok.startswith("["):  # POSIX has no escapes inside [...]; a literal hyphen goes last
        hyphen = "-" if r"\-" in tok else ""
        tok = re.sub(r"\\.", lambda k: "" if k[0] == r"\-" else CLASSES.get(k[0], k[0]), tok)
        return tok if tok.endswith("-]") else tok[:-1] + hyphen + "]"
    low = tok.lower()  # \D, \S and \W are the same classes, negated
    if low == r"\d" or (sys.platform == "darwin" and low in CLASSES):
        return f"[{'' if tok == low else '^'}{CLASSES[low]}]"
    return tok


def ere(pat: str) -> str:
    """`git log -G` reads POSIX extended regexes. macOS uses BSD regex, which has no \\b, \\d, \\s or \\w, so a
    pattern using them would never match there; translate them. Everywhere,
    \\d, the classes inside [...] and (?:...) are Perl's alone, so they are always translated."""
    pat = ERE_TOKEN.sub(_ere_token, pat)
    if sys.platform != "darwin":
        return pat
    pat = re.sub(r"\\b(?=[\w(\[])", "[[:<:]]", pat)
    pat = re.sub(r"(?<=[\w)\]+*?}])\\b", "[[:>:]]", pat)
    return pat


def python_regex(pat: str, cs: bool) -> str:
    """The same pattern for Python's re (commit messages here, git filter-repo in the history plan): POSIX classes
    become Python ones, and a case-insensitive pattern gets (?i)."""
    for k, v in POSIX.items():
        pat = pat.replace(k, v)
    if "[:" in pat:
        raise ValueError("a scrub pattern uses a POSIX class this tool cannot translate")
    return pat if cs or pat.startswith("(?i)") else "(?i)" + pat


# an old message can be Latin-1: read such a byte as its letter, so a pattern with an accent still matches
codecs.register_error("as-latin-1", lambda e: (e.object[e.start:e.end].decode("latin-1"), e.end))


def messages(path: Path) -> list[str]:
    """Every commit message on every ref: going public publishes them too."""
    text = run(["git", "log", "--all", "--format=%B%x1e"], path, errors="as-latin-1").stdout
    return [m for m in text.split("\x1e") if m.strip()]


def gitleaks(path: Path, ref: str) -> dict:
    """Secrets over the whole history, redacted. The repository's own .gitleaks.toml (read from the ref, so a bare
    mirror works too) is honoured."""
    if not shutil.which("gitleaks"):
        return {"secrets": None, "secret_rules": [], "gitleaks": "not installed"}
    own = run(["git", "show", f"{ref}:.gitleaks.toml"], path)
    with tempfile.TemporaryDirectory() as tmp:
        extra = []
        if own.returncode == 0:
            cfg = Path(tmp) / "gitleaks.toml"
            cfg.write_text(own.stdout)
            extra = ["--config", str(cfg)]
        report = Path(tmp) / "report.json"
        r = run(["gitleaks", "git", "--no-banner", "--redact", "-f", "json", "-r", str(report), *extra, str(path)])
        if "unknown command" in (r.stderr + r.stdout):
            r = run(["gitleaks", "detect", "--no-banner", "--redact", "-f", "json", "-r", str(report), "-s", str(path),
                     "--log-opts=--all", *extra])
        try:
            leaks = (json.loads(report.read_text() or "[]") or []) if report.exists() else None
        except ValueError:
            leaks = None
    if leaks is None or (r.returncode and not leaks):  # it did not finish, so nobody looked for secrets
        return {"secrets": None, "secret_rules": [], "gitleaks": "failed"}
    return {"secrets": len(leaks), "secret_rules": sorted({f'{x.get("RuleID")}:{x.get("File")}' for x in leaks})[:40]}


def scrub(path: str | Path, patterns_file: str | Path, head: bool = False, tree_only: bool = False,
          skip_leaks: bool = False) -> dict:
    """Scrub a clone or a bare mirror. `head` checks the local HEAD (before a push); `tree_only` checks only the
    files (seconds); `skip_leaks` skips gitleaks."""
    path = Path(path).expanduser().resolve()
    if not is_repo(path):
        return {"name": path.name, "error": "not a git repository"}
    ref = default_ref(path, head)
    tree, history, subjects = {}, {}, {}
    unchecked: list[str] = []
    msgs = [] if tree_only else messages(path)
    for i, p in enumerate(patterns(patterns_file), 1):
        flags = ["-I", "-c", "-P"] + ([] if p.case_sensitive else ["-i"])  # Perl regexes: \b and \d work everywhere
        hits = run(["git", "grep", *flags, p.regex, ref, "--", ".", *LOCKFILES], path).stdout.splitlines()
        files = {h.split(":", 2)[1]: int(h.rsplit(":", 1)[1]) for h in hits if h.count(":") >= 2}
        if files:
            tree[f"p{i}"] = files
        if tree_only:
            continue
        # -m: without it git log makes no diff for a merge commit, so text added in one is never seen
        log = ["git", "log", "--all", "-m", "--format=%h", "-E", f"-G{ere(p.regex)}"]
        r = run(log + ([] if p.case_sensitive else ["--regexp-ignore-case"]), path)
        if r.returncode or "(?" in ERE_TOKEN.sub("x", p.regex):  # POSIX has no (?=, (?<= or (?i): nobody looked
            unchecked.append(f"p{i}")
        n = len(set(r.stdout.split()))
        if n:
            history[f"p{i}"] = n
        rx = re.compile(python_regex(p.regex, p.case_sensitive), re.M)  # ^ and $ match on each line, as in git grep
        m = sum(1 for msg in msgs if rx.search(msg))
        if m:
            subjects[f"p{i}"] = m
    result = {"name": path.name, "ref": ref, "tree": tree}
    if tree_only:
        return result | {"tree_only": True, "clean": not tree}
    result |= {"history_commits": history, "history_unchecked": unchecked, "message_commits": subjects}
    leaks = {"secrets": None, "secret_rules": [], "gitleaks": "skipped"} if skip_leaks else gitleaks(path, ref)
    result |= leaks
    result["clean"] = (not tree and not history and not unchecked and not subjects and not leaks["secrets"]
                       and leaks.get("gitleaks") != "failed")
    return result


def line(r: dict) -> str:
    """One line per repository, with pattern numbers and counts only."""
    if "error" in r:
        return f'{r["name"]:<22} {r["error"]}'
    tree = " ".join(f"{k}:{sum(v.values())}" for k, v in r["tree"].items()) or "0"
    if r.get("tree_only"):
        return f'{r["name"]:<22} {"CLEAN" if r["clean"] else "DIRTY"} tree {tree}'
    hist = " ".join(f"{k}:{v}" for k, v in r["history_commits"].items()) or "0"
    if r["message_commits"]:
        hist += " msg " + " ".join(f"{k}:{v}" for k, v in r["message_commits"].items())
    if r.get("history_unchecked"):
        hist += " unchecked " + " ".join(r["history_unchecked"])
    secrets = r.get("gitleaks") or r["secrets"]
    return (f'{r["name"]:<22} {"CLEAN" if r["clean"] else "DIRTY":<6} tree {tree:<20} history {hist:<20} '
            f"secrets {secrets}")
