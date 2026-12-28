"""Rules that must hold for any input, each tried on a thousand or more. Fixed seeds; a failure prints its input."""

import ctypes
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import ROOT

import repos
from fleet_audit import runlog
from fleet_audit.blocks import outside_blocks, place
from fleet_audit.scrub import ere, python_regex, scrub

PIECES = [  # a piece of a pattern, and text that it matches
    (r"\.", "."), ("@", "@"), ("--", "--"), (r"\d{3}", "123"), (r"\w+", "ané"), (r"\s", " "), (r"\D", "x"),
    (r"\W", "#"), (r"\b", ""), (r"\b", ""), (r"\t", "\t"), (r"[\w\-.]+", "a-b"), (r"[^\]]+", "a b"), (r"[\[\]]", "]"),
    (r"[\s\S]*", "a b"), (r"[\W\d]", "-"), (r"[^\"']+", "a\\b"), (r"\'", "'"), (r"\<", "<"), ("(?:joe|@x)", "@x"),
    ("(a|b)", "b"), (r"\x41", "A"), ("x?", ""), ("x*", "xx"), (".{2}", "日本"), ("é", "É"), ("😀", "😀"), (r"\$", "$"),
    (r"\\", "\\"), (r"\\bin", "\\bin"), ("[@#]", "@"), (r"[\]-a]", "^"), (r"[\-^]", "^"), ("$", ""), (r"\Z", ""),
    ("(?=j)", ""), ("[[:space:]]", " "), (r"\S+", "a@b")]
WORDS = ["", "a", "toString", "日" * 40, "😀", "\u2028\u2029", "\x85\x0c", '"', "\\", "\n", "x" * 3000, "\ud800"]
JUNK = [None, False, 0, -1, 1.5, 10**30, "", "false", [], [1], {}, {"a": 1}]
PROSE = ["# Title", "## Usage", "## License", "## 日本", "  text  ", "", "a\x0cb", "a\u2028b", "a\x85b", "```one line```"]
CODE = ["# a comment", "## install", "run", "", "```", "~~~", "```js"]


def pattern_and_line(rnd):
    picked = sorted([("jane", "jane"), *rnd.choices(PIECES, k=rnd.randint(0, 4))], key=lambda _: rnd.random())
    line = rnd.choice(["", " ", "x"]) + "".join(t for _, t in picked) + rnd.choice(["", " ", "x", "@"])
    return "".join(p for p, _ in picked), line


def message(rnd, folder):
    """A line for the server, the answer it must get as (id, error code or isError) or None, and the tool it calls."""
    rid, word, junk = rnd.choice([0, -7, 10**30, *WORDS]), rnd.choice(WORDS), rnd.choice(JUNK)
    call = {"id": rid, "method": "tools/call", "params": {"name": word, "arguments": junk}}
    kit = {"name": "fleet_kit", "arguments": {"path": folder, "owner": "o", "author": "a", "write": junk}}
    req, want, tool = rnd.choice([
        (junk, (None, -32600), None), ({**call, "id": rnd.choice([None, True, 1.5, []])}, (None, -32600), None),
        ({**call, "method": rnd.choice([5, []])}, (None, -32600), None), ({"method": word, "params": junk}, None, None),
        ({**call, "method": "x" + word}, (rid, -32601), None), ({**call, "method": "ping"}, (rid, False), None),
        ({**call, "params": rnd.choice(["x", [1], 5])}, (rid, -32602), None), (call, (rid, True), word),
        ({**call, "params": {"name": rnd.choice([None, 5, []])}}, (rid, -32602), None),
        ({**call, "params": kit}, (rid, junk is not None and junk is not False), "fleet_kit")])
    line = json.dumps(req, ensure_ascii=rnd.random() < .5).encode("utf-8", "surrogatepass")
    if isinstance(req, dict) and req and rnd.random() < .1:  # cut off, sometimes in the middle of a character
        return line[:rnd.randrange(1, len(line))], (None, -32700), None
    return line, want, tool


class RulesTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "needs the C library whose regexes git log -G uses")
    def test_what_a_pattern_finds_in_a_line_the_history_search_finds_or_refuses(self):
        rnd, libc, tried, searched = random.Random(1), ctypes.CDLL(None), 0, 0
        while tried < 2000:
            pattern, line = pattern_and_line(rnd)
            if re.search(python_regex(pattern, False), line):
                tried, posix, compiled = tried + 1, ere(pattern), ctypes.create_string_buffer(512)
                if posix is not None and libc.regcomp(compiled, posix.encode(), 3) == 0:  # 3: extended, in any case
                    searched, found = searched + 1, libc.regexec(compiled, line.encode(), 0, None, 0) == 0
                    libc.regfree(compiled)
                    self.assertTrue(found, f"{pattern!r} is in {line!r}, but not for git log -G{posix}")
        self.assertGreater(searched, 800)  # a search that refused every pattern would break no rule

    def test_the_tree_search_names_every_file_that_a_pattern_is_in(self):
        rnd = random.Random(2)
        pairs = [x for x in (pattern_and_line(rnd) for _ in range(300)) if "".join(x).isascii()][:90]
        names = [str(n) + rnd.choice(["", ":b", " c", "é", "日", "\u2028"]) + ".txt" for n in range(len(pairs))]
        with tempfile.TemporaryDirectory() as tmp:
            repo, file = repos.init(Path(tmp), "r"), Path(tmp) / "patterns.txt"
            repos.commit_all(repo, {name: line + "\n" for name, (_, line) in zip(names, pairs)}, "first")
            file.write_text("\n".join(p for p, _ in pairs[:12]))
            tree = scrub(repo, file, tree_only=True)["tree"]
        for i, (pattern, _) in enumerate(pairs[:12], 1):
            want = {n for n, (_, line) in zip(names, pairs) if re.search(python_regex(pattern, False), line)}
            self.assertEqual(set(tree.get(f"p{i}", {})), want, pattern)

    def test_each_line_gets_its_one_answer_and_the_kit_writes_only_with_write_true(self):
        with tempfile.TemporaryDirectory() as tmp:
            rnd, log, folder = random.Random(3), str(Path(tmp) / "runs.jsonl"), Path(tempfile.mkdtemp(dir=tmp))
            sent = [message(rnd, str(folder)) for _ in range(1200)]  # and an answer longer than a pipe holds
            sent.append((json.dumps({"id": "last", "method": "m" * 200000}).encode(), ("last", -32601), None))
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "FLEET_AUDIT_RUNLOG": log}
            out = subprocess.run([sys.executable, "-m", "fleet_audit.mcp_server"], input=b"\n".join(s[0] for s in sent),
                                 capture_output=True, env=env, timeout=60)
            answers, asked = [json.loads(x) for x in out.stdout.splitlines()], [s for s in sent if s[1]]
            for (line, want, _), got in zip(asked, answers):
                kind = got["error"]["code"] if "error" in got else got["result"].get("isError", False)
                self.assertEqual((got["id"], kind), want, line[:300])
            self.assertEqual(len(answers), len(asked), out.stderr[-300:])
            self.assertEqual(list(folder.iterdir()), [])
            with mock.patch.dict(os.environ, {"FLEET_AUDIT_RUNLOG": log}):  # the log reads back what it wrote
                self.assertEqual([r["cmd"][4:] for r in runlog.tail(9999)], [t for *_, t in sent if t is not None])

    def test_the_kit_changes_nothing_in_a_readme_but_its_own_blocks(self):
        def blocks(text):
            for key, where in ("header", "after-title"), ("use", "before-first-section"), ("footer", "end"):
                text = place(text, key, f"## {key}\n\nabout {key}", where)
            return text
        rnd = random.Random(4)
        for _ in range(1000):
            eol, parts, code = rnd.choice(["\n", "\r\n"]), rnd.choices(PROSE, k=rnd.randint(0, 6)), []
            for mark in rnd.choices(["```", "~~~", "````"], k=rnd.randint(0, 3)):  # code blocks, whatever is in them
                code.append(eol.join([mark, *(x for x in rnd.choices(CODE, k=rnd.randint(0, 5)) if x != mark), mark]))
                parts.insert(rnd.randint(0, len(parts)), code[-1])
            readme = eol.join(parts) + eol * rnd.randint(1, 3)
            once = blocks(readme)
            before, after = ([x for x in outside_blocks(t).split("\n") if x.strip()] for t in (readme, once))
            self.assertEqual(after, before, repr(readme))
            self.assertEqual(blocks(once), once, repr(readme))
            self.assertTrue(all(c in once for c in code), f"a kit block inside a code block: {readme!r}")
