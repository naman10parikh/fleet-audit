"""The pre-push hook scrubs what the push sends: every branch or tag it names, however the command is written."""

import importlib.util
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
from .test_hook_target import fire

spec = importlib.util.spec_from_file_location("hook", ROOT / "hooks" / "prepush_scrub_hook.py")
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

NAMES = ["main", "feature/a-b", "v1.2", "fix_3", "refs/heads/x", "a.b", "日本"]
OPTIONS = ["-u", "--force", "-f", "--no-verify", "-o ci.skip", "--push-option=x", "--repo origin", "--set-upstream", "-q"]


class HookRefsTest(unittest.TestCase):
    def test_every_ref_that_a_push_names_is_read(self):
        rnd = random.Random(6)
        for _ in range(3000):
            want, words = [], []
            for name in rnd.choices(NAMES, k=rnd.randint(0, 3)):
                form = rnd.choice(["{}", "+{}", "{}:other", "+{}:refs/heads/o", "'{}'", '"{}:o"', "tag {}", ":{}"])
                words.append(form.format(name))
                want += [name] if form != ":{}" else []
            for option in rnd.choices(OPTIONS, k=rnd.randint(0, 2)):
                words.insert(rnd.randint(0, len(words)), option)
            words = " ".join([w for w in words if w.startswith("-")] + ["origin"] + [w for w in words if not w.startswith("-")])
            where = rnd.choice(["", " -C {0}", " --git-dir={0}", " --git-dir {0}", " -c a.b=c -C '{0}'"])
            command = f"git{where.format(ROOT)} push {words}"
            if not {"'", '"'} & set(command):
                command = rnd.choice(["{}", "sh -c '{}'", 'bash -lc "{}"', "sh -c 'cd /; {}'"]).format(command)
            command = rnd.choice(["", "git add -A && ", "true; "]) + command + rnd.choice(["", " && echo ok", "; ls", " 2>&1", " | cat", "\necho x"])
            found = hook.pushes(command, ROOT / "src")
            self.assertEqual(len(found), 2, command)
            place = ROOT if where else Path("/") if "cd /" in command else ROOT / "src"
            self.assertEqual((found[1][0], found[1][1]), (place, want), command)

    def test_a_leak_on_another_branch_or_tag_stops_the_push(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            repo, pats, other = repos.bare(t), repos.patterns_file(t), t / "elsewhere"
            other.mkdir()
            repos.git(repo, "checkout", "-q", "-b", "draft")
            repos.commit_all(repo, {"notes.txt": f"contact {repos.EMAIL}\n"}, "draft")
            repos.git(repo, "tag", "v1")
            repos.git(repo, "checkout", "-q", "main")
            for push in ("push origin draft", "push origin main draft:x", "push --all", "push origin v1", "push --tags", "push --mirror",
                         "push origin 'refs/heads/*'"):
                self.assertEqual(fire(f"git {push}", repo, pats).returncode, 2, push)
            for command in ("git push", "git push origin main", "git push origin :draft", "git push -u origin main"):
                self.assertEqual(fire(command, repo, pats).returncode, 0, command)
            repos.git(repo, "checkout", "-q", "draft")
            for command in (f"sh -c 'cd {repo} && git push'", f"git --git-dir={repo}/.git push", f"git --git-dir {repo}/.git push",
                            f"GIT_DIR={repo}/.git git push", f'bash -c "git -C {repo} push"'):
                self.assertEqual(fire(command, other, pats).returncode, 2, command)

    def test_a_leak_on_a_branch_with_a_slash_stops_a_push_of_everything(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.bare(Path(tmp)), repos.patterns_file(Path(tmp))
            repos.git(repo, "checkout", "-q", "-b", "fix/draft")
            repos.commit_all(repo, {"notes.txt": f"contact {repos.EMAIL}\n"}, "draft")
            repos.git(repo, "checkout", "-q", "main")
            for push in ("push --all", "push --branches", "push --mirror", "push origin 'refs/heads/*'", "push origin :", 'push origin "$B"'):
                self.assertEqual(fire(f"git {push}", repo, pats).returncode, 2, push)
            self.assertIn("a new commit on top leaves them", fire("git push --all", repo, pats).stderr)
            for push in ("push origin --delete fix/draft", "push -d origin fix/draft"):  # taking a leak down
                self.assertEqual(fire(f"git {push}", repo, pats).returncode, 0, push)

    def test_a_push_that_nobody_could_read_is_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pats = repos.bare(Path(tmp)), repos.patterns_file(Path(tmp))
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/gone\n")
            out = fire("git push origin", repo, pats)
            self.assertEqual(out.returncode, 2)
            self.assertIn("cannot read", out.stderr)


class BatchTest(unittest.TestCase):
    def test_the_protocol_that_has_batches_gets_one_answer_for_a_batch(self):
        def ask(version, *batches):
            first = {"id": 0, "method": "initialize", "params": {"protocolVersion": version}}
            out = subprocess.run([sys.executable, "-m", "fleet_audit.mcp_server"], capture_output=True, text=True, timeout=60,
                                 input="\n".join(map(json.dumps, [first, *batches])), env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
            return [json.loads(x) for x in out.stdout.splitlines()][1:]
        ping, note = {"id": 1, "method": "ping"}, {"method": "notifications/initialized"}
        got = ask("2025-03-26", [ping, note, {**ping, "id": 2}, 5], [note], [], ping)
        self.assertEqual([[r["id"] for r in x] if isinstance(x, list) else x["id"] for x in got], [[1, 2, None], None, 1])
        self.assertEqual([x["error"]["code"] for x in ask("2025-06-18", [ping])], [-32600])


if __name__ == "__main__":
    unittest.main()
