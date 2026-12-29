"""A push publishes more than the text of files: the scrub reads names, links and tags too, or says what it did not read."""

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import ROOT

import repos
from fleet_audit.checks import checks
from fleet_audit.scan import scan_clone
from fleet_audit.scrub import line, scrub


def fast_import(repo, rnd, count):
    """A repository with one planted word per input, each in a place that a push publishes; and where they are."""
    def data(text):
        return f"data {len(text.encode())}\n{text}\n"
    tree, places, stream = {}, {"message": 0, "name": 0}, [f"blob\nmark :1\n{data('plain')}"]
    head, old = [], []
    for i in range(count):
        word, near = f"tok{rnd.randrange(10**4):04}q", f"tok{rnd.randrange(1000):03}q tokq {i}"
        case = rnd.choice([word, word.upper(), f"é{word}日"])
        kind = rnd.choice(["text", "text -diff", "file", "folder", "link", "message", "tag", "tag name", "branch", "old file", "none"])
        if kind.startswith("text"):
            head.append(f"M 100644 inline t{i}.{'csv' if 'diff' in kind else 'txt'}\n{data(near + chr(10) + case)}")
            tree[f"t{i}.{'csv' if 'diff' in kind else 'txt'}"] = 1
        elif kind in ("file", "folder"):
            head.append(f"M 100644 :1 n{i}-{case}{'/a.md' if kind == 'folder' else '.md'}\n")
            tree[f"n{i}-{case}{'/a.md' if kind == 'folder' else '.md'}".replace(word, "[removed]").replace(word.upper(), "[removed]")] = 1
            places["name"] += 1
        elif kind == "link":
            head.append(f"M 120000 inline l{i}\n{data('../' + case)}")
            tree[f"l{i}"] = 1
        elif kind == "message":
            stream.append(f"commit refs/heads/main\ncommitter a <a@b.invalid> {i} +0000\n{data(near + chr(10) + case)}")
        elif kind == "tag":
            stream.append(("tag", f"tag v{i}\nfrom refs/heads/main\ntagger a <a@b.invalid> {i} +0000\n{data('v' + chr(10) * 2 + case)}"))
        elif kind in ("tag name", "branch"):
            stream.append(("ref", f"reset refs/{'tags' if kind == 'tag name' else 'heads'}/r{i}-{case}\nfrom refs/heads/main\n\n"))
        elif kind == "old file":
            old.append(f"o{i}-{case}.md")
        else:
            head.append(f"M 100644 inline p{i}.txt\n{data(near)}")
        places["message"] += kind in ("message", "tag")
        places["name"] += kind in ("tag name", "branch", "old file")
    first = f"commit refs/heads/main\ncommitter a <a@b.invalid> 1 +0000\n{data('first')}"
    text = stream[0] + first + "".join(f"M 100644 :1 {n}\n" for n in old)
    text += "".join(s for s in stream[1:] if isinstance(s, str))
    text += first + "".join(f"D {n}\n" for n in old) + f"M 100644 inline .gitattributes\n{data('*.csv -diff')}" + "".join(head)
    text += "".join(s[1] for s in stream[1:] if s[0] in ("tag", "ref") and not isinstance(s, str))
    subprocess.run(["git", "fast-import", "--quiet"], cwd=repo, input=text.encode(), check=True, capture_output=True)
    return tree, places


class EverythingPublishedTest(unittest.TestCase):
    def test_a_word_is_found_wherever_a_push_publishes_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.init(Path(tmp), "all"), Path(tmp) / "p.txt"
            pats.write_text(r"tok\d{4}q" + "\n")
            tree, places = fast_import(repo, random.Random(5), 1500)
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual(r["tree"]["p1"], tree)
            self.assertEqual({"message": r["message_commits"]["p1"], "name": r["names"]["p1"]}, places)
            self.assertNotRegex(json.dumps(r), r"(?i)tok\d{4}q")  # a name that matches is not repeated

    def test_a_binary_file_and_an_author_are_named_beside_the_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.init(Path(tmp), "said"), Path(tmp) / "p.txt"
            pats.write_text("^fixture <\n")
            (repo / "日本.bin").write_bytes(b"a\0b")
            repos.commit_all(repo, {"a.txt": "plain\n"}, "first")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual((r["unread"], r["people_commits"], r["clean"]), (["日本.bin"], {"p1": 1}, True))
            self.assertIn("people p1:1", line(r))
            self.assertIn("not read: 1 binary", line(r))

    def test_a_check_of_the_files_alone_says_what_it_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.init(Path(tmp), "locks"), Path(tmp) / "p.txt"
            pats.write_text("inner-registry\n")
            repos.commit_all(repo, {"package-lock.json": "https://inner-registry/a\n", "web/uv.lock": "x\n", "a.txt": "plain\n"}, "first")
            r = scrub(repo, pats, tree_only=True)
            self.assertEqual((r["clean"], r["lock_files"]), (True, ["package-lock.json", "web/uv.lock"]))
            self.assertIn("not read: 2 lock", line(r))
            whole = scrub(repo, pats, skip_leaks=True)  # the history holds the same lock file
            self.assertEqual((whole["clean"], whole["history_commits"]), (False, {"p1": 1}))
            labels = [c.label for c in checks(scan_clone(repo, offline=True), scrub=r) if c.label.startswith("scrub")]
            self.assertEqual(labels, ["scrub clean (files only)"])

    def test_a_name_that_matches_is_hidden_wherever_it_is_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.init(Path(tmp), "hidden"), Path(tmp) / "p.txt"
            pats.write_text("jane-doe\nplain\n")
            (repo / "jane-doe.bin").write_bytes(b"a\0b")
            repos.commit_all(repo, {"jane-doe.txt": "plain\n"}, "first")
            r = scrub(repo, pats, skip_leaks=True)
            self.assertEqual((r["tree"]["p2"], r["unread"]), ({"[removed].txt": 1}, ["[removed].bin"]))
            self.assertNotIn("jane-doe", json.dumps(r))

    def test_an_accented_letter_is_found_in_the_other_case_in_any_locale(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.init(Path(tmp), "c"), Path(tmp) / "p.txt"
            pats.write_text("josé\n", encoding="utf-8")
            (repo / "a.txt").write_text("JOSÉ\n", encoding="utf-8")
            repos.commit_all(repo, {}, "first")
            env = {**os.environ, "LC_ALL": "C", "PYTHONPATH": str(ROOT / "src")}
            out = subprocess.run([sys.executable, "-m", "fleet_audit", "scrub", str(repo), "--patterns", str(pats), "--no-leaks"],
                                 env=env, capture_output=True, text=True)
            self.assertRegex(out.stdout, r"DIRTY +tree p1:1 +history p1:1")


if __name__ == "__main__":
    unittest.main()
