import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from newsclipper import review_exchange as exchange


def git(directory, *args):
    return subprocess.run(
        ["git", "-c", "user.email=test@example.org", "-c", "user.name=Test", *args],
        cwd=directory, check=True, capture_output=True,
    ).stdout


class ReviewExchangeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.remote = root / "remote.git"
        self.work = root / "sender"
        self.reviewer = root / "editor"
        git(root, "init", "-b", "main", "--bare", str(self.remote))
        git(root, "clone", str(self.remote), str(self.work))
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.work)
        Path("main.txt").write_text("original")
        git(".", "add", "main.txt")
        git(".", "commit", "-m", "Initial")
        git(".", "push", "origin", "main")
        self.main = git(".", "rev-parse", "HEAD")
        Path("main.txt").write_text("staged")
        git(".", "add", "main.txt")
        Path("main.txt").write_text("unsaved")

    def add_result(self, content):
        git(".", "clone", "-b", "briefing-review", str(self.remote), str(self.reviewer))
        results = self.reviewer / "results"
        results.mkdir()
        if content is None:
            (results / "101-1.json").symlink_to("../request.json")
        else:
            (results / "101-1.json").write_bytes(content)
        git(self.reviewer, "add", "results")
        git(self.reviewer, "commit", "-m", "Result")
        git(self.reviewer, "push", "origin", "briefing-review")

    def test_roundtrip_keeps_data_and_delivery_checkouts_separate(self):
        self.assertIsNone(exchange.read_result("results/101-1.json"))
        exchange.publish_request({"card": "인수"})
        self.assertIsNone(exchange.read_result("results/101-1.json"))
        self.assertEqual(git(self.remote, "show", "briefing-review:request.json"),
                         '{"card":"인수"}'.encode())
        self.assertEqual(git(self.remote, "ls-tree", "--name-only", "briefing-review"), b"request.json\n")
        self.add_result(b'{"ok":true}')
        self.assertEqual(exchange.read_result("results/101-1.json"), b'{"ok":true}')
        self.assertIsNone(exchange.read_result("results/101-2.json"))
        exchange.publish_request({"next": 2})
        self.assertEqual(exchange.read_result("results/101-1.json"), b'{"ok":true}')
        self.assertEqual(git(self.remote, "rev-list", "--count", "briefing-review"), b"3\n")
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.main)
        self.assertEqual(git(".", "rev-parse", "HEAD"), self.main)
        self.assertEqual(git(".", "show", ":main.txt"), b"staged")
        self.assertEqual(Path("main.txt").read_text(), "unsaved")
        self.assertFalse(Path("request.json").exists())

    def test_single_branch_shallow_checkout_reads_only_the_explicit_remote(self):
        exchange.publish_request({"first": 1})
        self.add_result(b"{}")
        shallow = self.work.parent / "shallow"
        git(".", "clone", "--depth=1", "--single-branch", "--no-tags",
            self.remote.as_uri(), str(shallow))
        os.chdir(shallow)
        exchange.publish_request({"next": 2})
        self.assertEqual(exchange.read_result("results/101-1.json"), b"{}")
        self.assertEqual(git(".", "rev-parse", "HEAD"), self.main)
        self.assertEqual(git(".", "status", "--porcelain"), b"")

    def test_concurrent_result_is_never_overwritten(self):
        exchange.publish_request({"first": 1})
        stale = exchange._remote_tip()
        self.add_result(b"{}")
        with patch.object(exchange, "_remote_tip", return_value=stale), self.assertRaises(RuntimeError):
            exchange.publish_request({"next": 2})
        self.assertEqual(exchange.read_result("results/101-1.json"), b"{}")

    def test_reject_symlinks(self):
        exchange.publish_request({})
        self.add_result(None)
        with self.assertRaises(ValueError):
            exchange.read_result("results/101-1.json")

    def test_reject_oversized_results_and_unsafe_paths(self):
        exchange.publish_request({})
        self.add_result(b"x" * 65537)
        for path in ("results/101-1.json", "../keys", "results/1.json", "results/101-1.json:foo"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                exchange.read_result(path)

    def test_timeout_does_not_expose_remote_diagnostics(self):
        failure = subprocess.TimeoutExpired("private", 12, stderr=b"secret-token")
        with patch.object(subprocess, "run", side_effect=failure) as run, self.assertRaises(RuntimeError) as ctx:
            exchange.publish_request({})
        self.assertEqual(run.call_args.kwargs["timeout"], 12)
        self.assertNotIn("secret", str(ctx.exception))
