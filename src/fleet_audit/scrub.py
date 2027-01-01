"""The scrub gate a repository passes before it is made public: patterns over the tree, the history, the messages of
commits and tags, and the names of files, branches and tags, and secrets by gitleaks, because going public publishes
every commit. Two things it names but does not judge: binary files, which it cannot read ("unread"), and the commits
whose author or committer matches ("people"), because every commit has an address and a rewrite here does not change it.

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
from itertools import product
from pathlib import Path

from .gitutil import default_ref, is_repo, run
from .gitutil import tree as tree_names

LOCKFILES = [":!*.lock", ":!pnpm-lock.yaml", ":!package-lock.json"]  # left out of the tree part, and named as not read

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
    found = []
    for line in path.read_text(encoding="utf-8-sig").split("\n"):  # some editors save a byte order mark first
        if not line.strip() or line.startswith("#"):
            continue
        cs = line.startswith("CS ")
        body = line[3:] if cs else line
        regex, _, repl = body.rpartition("==>") if "==>" in body else (body, "", "")
        found.append(Pattern(regex, cs, repl or "[removed]"))
    return found


CLASSES = {r"\d": "0-9", r"\s": "[:space:]", r"\w": "[:alnum:]_", r"\t": "\t"}
ERE_TOKEN = re.compile(r"\\.|\(\?:?|\[\^?\]?(?:\[:\w+:\]|\\.|[^\]\\])*\]")  # an escape, (?: or (?, or a whole [...]
EDGE, NO = "\0", "\1"  # stand-ins inside a translation: a \b, and a part that POSIX cannot say
ASCII = bytes(range(128)).decode()


def _ere_set(tok: str) -> str:
    """POSIX has no escapes inside [...]: a literal ] goes first and a literal hyphen last. A set that would not hold
    the same characters after that, such as [\\s\\S] or [\\x41], cannot be said."""
    head, marks = "[^" if tok.startswith("[^") else "[", re.findall(r"\\.", tok)
    body = re.sub(r"\\(.)", lambda k: "" if k[1] in "]-" else CLASSES.get(k[0], k[0] if k[1] == "\\" else k[1]),
                  tok[len(head):-1])
    new = head + "]" * (r"\]" in marks) + body + "-" * (r"\-" in marks and not body.endswith("-")) + "]"
    try:
        before, after = (re.findall(python_regex(t, True).replace("[[", r"[\["), ASCII) for t in (tok, new))
    except (re.error, ValueError):
        return NO
    return new if before == after and not re.search(r"\[[.=]", body) else NO  # [. and [= open something in POSIX


def _ere_token(m: re.Match) -> str:
    tok, mac = m[0], sys.platform == "darwin"
    if tok == "(?:":
        return "("
    if tok.startswith("["):
        return _ere_set(tok) if "\\" in tok else tok
    low = tok.lower()  # \D, \S and \W are the same classes, negated
    if low in (r"\d", r"\t") or (mac and low in CLASSES):
        return f"[{'' if tok == low else '^'}{CLASSES[low]}]"
    if tok == r"\b" and mac:
        return EDGE
    if tok[1] in "<>'`":  # plain characters in Perl, but \< \> \' and \` are anchors in GNU's library
        return tok[1]
    # what GNU's library adds; a (?: becomes a group there, which would move the numbers of the others
    known = "" if mac else "wWsSbB" if "(?:" in m.string else "wWsSbB123456789"
    return NO if tok == "(?" or re.match(r"\\[A-Za-z0-9]", tok) and tok[1] not in known else tok


def ere(pat: str) -> str | None:
    """`git log -G` reads POSIX extended regexes. macOS uses BSD regex, which has no \\b, \\d, \\s or \\w, so a
    pattern using them would never match there; translate them. Everywhere,
    \\d, the classes inside [...] and (?:...) are Perl's alone, so they are always translated.
    None when POSIX cannot say the same: it reads \\x41 or \\1 as plain letters, and would miss hits in silence."""
    pat = ERE_TOKEN.sub(_ere_token, pat)
    pat = re.sub(r"(?<=\w)\0", "[[:>:]]", re.sub(r"\0(?=\w(?![?*{]))", "[[:<:]]", pat))
    parts = pat.split(EDGE)  # a \b beside anything but a letter can be the start or the end of a word: ask for both
    if NO in pat or len(parts) > 6:
        return None
    return "|".join("".join(p + e for p, e in zip(parts, (*edges, "")))
                    for edges in product(("[[:<:]]", "[[:>:]]"), repeat=len(parts) - 1))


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
    """The message of every commit on every ref, and of every tag that has its own: going public publishes them too."""
    text = run(["git", "log", "--all", "--format=%B%x1e"], path, errors="as-latin-1").stdout
    text += run(["git", "for-each-ref", "--format=%(if:equals=tag)%(objecttype)%(then)%(contents)%(end)%1e"], path,
                errors="as-latin-1").stdout
    return [m for m in text.split("\x1e") if m.strip()]


def past_names(path: Path) -> list[str]:
    """Every branch, tag and file name that any ref publishes."""
    refs = run(["git", "for-each-ref", "--format=%(refname:short)"], path).stdout.split("\n")
    files = run(["git", "log", "--all", "-m", "--format=", "--name-only", "-z"], path).stdout.replace("\n", "\0")
    return sorted({*refs, *files.split("\0")} - {""})


def is_lock(name: str) -> bool:
    return name.endswith(".lock") or name in ("pnpm-lock.yaml", "package-lock.json")


def without_attributes(path: Path) -> tuple[list[str], str]:
    """git, and the empty tree it takes as the source of attributes: a .gitattributes can call a text file binary
    (people.csv -diff), and git would skip it."""
    empty = run(["git", "hash-object", "-t", "tree", "/dev/null"], path).stdout.strip()
    git = ["git", f"--attr-source={empty}"]
    return ["git"] if run([*git, "rev-parse"], path).returncode else git, empty  # git before 2.41 has no such option


def link_targets(path: Path, ref: str) -> dict[str, str]:
    """What each symbolic link in the tree points to. git grep reads files only."""
    rows = re.findall(r"120000 blob (\w+)\t([^\0]+)\0", run(["git", "ls-tree", "-r", "-z", ref], path).stdout)
    return {name: run(["git", "cat-file", "blob", blob], path).stdout for blob, name in rows}


def perl(p: Pattern) -> list[str]:
    """The options that make git grep read a pattern: Perl's rules, where \\b and \\d work everywhere. Without -e a
    pattern such as -----BEGIN is read as an option, and git fails."""
    return ["-P"] + ([] if p.case_sensitive else ["-i"]) + ["-e", p.regex]


def matching(texts: list[str], p: Pattern) -> dict[int, str]:
    """The texts that a pattern is in, by their place in the list, each with the match cut out."""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "texts").write_text("".join(re.sub(r"[\r\n]", " ", t) + "\n" for t in texts), "utf-8", "replace")
        r = run(["git", "grep", "--no-index", "-a", "-h", "-n", "-o", *perl(p), "--", "texts"], tmp)
    found: dict[int, str] = {}
    for number, match in re.findall(r"^(\d+):(.+)$", r.stdout, re.M):
        i = int(number) - 1
        found[i] = found.get(i, texts[i]).replace(match, "[removed]")
    return found


def not_pushed(path: Path, patterns_file: str | Path, refs: list[str], remote: str) -> dict[str, list[str]]:
    """The commits that the remote does not have yet and that hold a match, for each pattern. A push sends all of them, so
    a commit that takes the text out again does not help. It reads the lines, the file names and the message that each adds, but
    not who signed it (Co-Authored-By and the like): like an author, that is a person a commit carries, not a leak."""
    git, _ = without_attributes(path)
    log = run([*git, "-c", "core.quotePath=false", "log", "-m", "-p", "-U0", "--no-renames", "--no-color", "--no-ext-diff",
               "--no-textconv", "--format=%x1e%h%n%B%x1f", *refs, "--not", f"--remotes={remote}"], path)
    if log.returncode:
        if not run(["git", "rev-list", "-n1", "--all"], path).stdout:  # no commit at all: a push has nothing to send
            return {}
        raise ValueError("git cannot read the commits that are not pushed yet")
    texts, owner = [], []
    for part in re.split(r"\x1e(?=[0-9a-f]{4,64}\n)", log.stdout)[1:]:
        head, _, diff = part.partition("\x1f")
        commit, *lines = [line for line in head.split("\n") if not re.match(r"[\w-]+-by: ", line, re.I)]
        for file in re.split(r"^diff --git ", diff, flags=re.M)[1:]:
            name = re.search(r"^\+\+\+ b/(.*?)\t?$", file, re.M)
            if not (name and is_lock(name[1])):
                lines += [line[1:] for line in file.split("\n") if line.startswith("+")]
        texts += lines
        owner += [commit] * len(lines)
    found = {f"p{i}": sorted({owner[n] for n in matching(texts, p)}) for i, p in enumerate(patterns(patterns_file), 1)}
    return {number: commits for number, commits in found.items() if commits}


def hide(names: list[str], every: list[Pattern]) -> list[str]:
    """The names with every match of every pattern cut out: a file that p2 found can be named after p1."""
    for p in every:
        cut = matching(names, p)
        names = [cut.get(i, name) for i, name in enumerate(names)]
    return names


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
          skip_leaks: bool = False, ref: str | None = None) -> dict:
    """Scrub a clone or a bare mirror. `head` checks the local HEAD (before a push), `ref` a branch or tag you name;
    `tree_only` checks only the files (seconds); `skip_leaks` skips gitleaks."""
    path = Path(path).expanduser().resolve()
    if not is_repo(path):
        return {"name": path.name, "error": "not a git repository"}
    ref = ref or default_ref(path, head)
    readable = run(["git", "rev-list", "-n1", ref], path).returncode == 0
    if tree_only and not readable:  # with no commit at all there is nothing to search; otherwise nobody could look
        rest = run(["git", "rev-list", "-n1", "--all"], path)
        if rest.returncode or rest.stdout:
            return {"name": path.name, "error": f"git cannot read {ref}"}
    tree, history, subjects = {}, {}, {}
    unchecked: list[str] = []
    msgs = [] if tree_only else messages(path)
    names, people = {}, {}
    past = [] if tree_only else past_names(path)
    who = [] if tree_only else [x for args in (["log", "--all", "--format=%an <%ae> %cn <%ce>"],
                                               ["for-each-ref", "--format=%(taggername) %(taggeremail)", "refs/tags"])
                                for x in run(["git", *args], path, errors="as-latin-1").stdout.split("\n") if x.strip()]
    files_now, links = tree_names(path, ref), link_targets(path, ref)
    git, empty = without_attributes(path)
    numbers = run([*git, "diff", "--numstat", "-z", "--no-renames", empty, ref], path).stdout
    unread = sorted(x[4:] for x in numbers.split("\0") if x.startswith("-\t-\t"))
    every = patterns(patterns_file)
    for i, p in enumerate(every, 1):
        r = run([*git, "grep", "-I", "-c", "-z", *perl(p), ref, "--", ".", *LOCKFILES], path)
        if r.returncode > 1 and readable:
            raise ValueError(f"git cannot run scrub pattern p{i}, so nobody looked for it: correct the patterns file")
        files = {name[len(ref) + 1:]: int(n) for name, n in re.findall(r"(.+?)\0(\d+)\n", r.stdout, re.S)}
        for i_link in matching(list(links.values()), p):
            files[list(links)[i_link]] = 1
        for i_name in matching(files_now, p):
            files[files_now[i_name]] = files.get(files_now[i_name], 0) + 1
        if files:
            tree[f"p{i}"] = files
        if tree_only:
            continue
        # -m: without it git log makes no diff for a merge commit, so text added in one is never seen
        posix = ere(p.regex)
        log = [*git, "log", "--all", "-m", "--format=%h", "-E", f"-G{posix}"]
        r = run(log + ([] if p.case_sensitive else ["--regexp-ignore-case"]), path) if posix is not None else None
        if r is None or r.returncode:  # nobody looked
            unchecked.append(f"p{i}")
        elif r.stdout:
            history[f"p{i}"] = len(set(r.stdout.split()))
        try:
            rx = re.compile(python_regex(p.regex, p.case_sensitive), re.M)  # ^ and $ match on each line, as in git grep
        except (re.error, ValueError) as exc:
            raise ValueError(f"scrub pattern p{i} cannot run over the commit messages: {exc}") from None
        m = sum(1 for msg in msgs if rx.search(msg))
        if m:
            subjects[f"p{i}"] = m
        if n := len(matching(past, p)):
            names[f"p{i}"] = n
        if n := len(matching(who, p)):
            people[f"p{i}"] = n
    shown = dict(zip(files_now, hide(files_now, every)))
    for key, files in tree.items():
        tree[key] = {}
        for name, n in files.items():
            tree[key][shown.get(name, name)] = tree[key].get(shown.get(name, name), 0) + n
    result = {"name": path.name, "ref": ref, "tree": tree, "unread": sorted(shown.get(name, name) for name in unread)}
    if tree_only:  # the history part reads lock files too, so only here did nobody look
        locks = [f for f in files_now if is_lock(f)]
        return result | {"tree_only": True, "lock_files": sorted(shown[f] for f in locks), "clean": not tree}
    result |= {"history_commits": history, "history_unchecked": unchecked, "message_commits": subjects,
               "names": names, "people_commits": people}
    leaks = {"secrets": None, "secret_rules": [], "gitleaks": "skipped"} if skip_leaks else gitleaks(path, ref)
    result |= leaks | {"secret_rules": hide(leaks["secret_rules"], every)}
    result["clean"] = (not tree and not history and not unchecked and not subjects and not names and not leaks["secrets"]
                       and leaks.get("gitleaks") not in ("failed", "not installed"))  # --no-leaks leaves it out on purpose
    return result


def line(r: dict) -> str:
    """One line per repository, with pattern numbers and counts only."""
    if "error" in r:
        return f'{r["name"]:<22} {r["error"]}'
    tree = " ".join(f"{k}:{sum(v.values())}" for k, v in r["tree"].items()) or "0"
    skipped = [f"{len(r[k])} {what}" for k, what in (("unread", "binary"), ("lock_files", "lock")) if r.get(k)]
    unread = f" (not read: {', '.join(skipped)})" if skipped else ""
    if r.get("tree_only"):
        return f'{r["name"]:<22} {"CLEAN" if r["clean"] else "DIRTY"} tree {tree}{unread}'
    hist = " ".join(f"{k}:{v}" for k, v in r["history_commits"].items()) or "0"
    if r["message_commits"]:
        hist += " msg " + " ".join(f"{k}:{v}" for k, v in r["message_commits"].items())
    for key, label in ("names", "names"), ("people_commits", "people"):
        if r.get(key):
            hist += f" {label} " + " ".join(f"{k}:{v}" for k, v in r[key].items())
    if r.get("history_unchecked"):
        hist += " unchecked " + " ".join(r["history_unchecked"])
    secrets = r.get("gitleaks") or r["secrets"]
    return (f'{r["name"]:<22} {"CLEAN" if r["clean"] else "DIRTY":<6} tree {tree:<20} history {hist:<20} '
            f"secrets {secrets}{unread}")
