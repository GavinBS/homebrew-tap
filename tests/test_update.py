"""Exercise the workflow offline with local Git repositories and no system installs."""

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import update


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(update.ROOT / "Casks", self.root / "Casks")
        self.report = dict.fromkeys(update.TOKENS)
        self.new = {"version": "999.2.1", "sha256": "a" * 64}
        self.output = self.root / "output"
        self.summary = self.root / "summary"
        for manager in (
            patch.object(update, "ROOT", self.root),
            patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(self.summary),
                                    "GITHUB_REF": "refs/heads/main", "GITHUB_OUTPUT": str(self.output)}),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            manager.__enter__()
            self.addCleanup(manager.__exit__, None, None, None)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, text=True, stderr=subprocess.STDOUT).strip()

    def init_repo(self):
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", "/dev/null")
        self.git("add", "Casks")
        self.git("commit", "-m", "Test pins")
        self.git("clone", "--bare", ".", "remote.git")
        self.git("remote", "add", "origin", str(self.root / "remote.git"))

    def finish(self, verified, job="success"):
        with patch.dict(os.environ, {"SCAN": json.dumps(self.report), "VERIFIED": json.dumps(verified),
                                    "VERIFY_JOB": job}):
            return update.ci("finish")

    def test_round_trip_all_casks(self):
        self.assertEqual(sorted(p.stem for p in (self.root / "Casks").glob("*.rb")), update.TOKENS)
        for token in update.TOKENS:
            with self.subTest(token=token):
                update.cask(token).write_text(update.render(token, self.new))
                self.assertEqual(update.pinned(token), self.new)

    def test_no_candidate_for_unchanged_multilogin_and_noop_workflow(self):
        def same(token, _sha, _version):
            if token == "multilogin":
                return None
            pin = update.pinned(token)
            return {**pin, "url": update.stable_url(token, pin["version"])}

        with patch.object(update, "discover", side_effect=same), patch.object(update, "publish") as push:
            self.assertEqual(update.ci("scan"), 0)
            self.assertIn("changed=false", self.output.read_text())
            self.assertEqual(self.finish({}, job="skipped"), 0)
            push.assert_not_called()

    def test_repack_and_downgrade_never_reach_macos(self):
        version = update.pinned("multilogin")["version"]
        for bad in (version, version + ".0", "0.1"):
            release = {**self.new, "version": bad, "url": update.stable_url("multilogin", bad)}
            with patch.object(update, "discover", return_value=release):
                result = update.run_all(["multilogin"], update.detect)
            self.assertEqual(update.candidates(result), {})
            self.assertIn("error", result["multilogin"])
            self.report.update(result)
            self.assertEqual(self.finish({}, job="skipped"), 1)

    def test_linux_candidates_filter_errors(self):
        def mixed(token):
            if token == "manggo":
                raise RuntimeError("GitCode unavailable")
            return self.new if token == "multilogin" else None
        with patch.object(update, "detect", side_effect=mixed):
            self.assertEqual(update.ci("scan"), 0)
        outputs = dict(line.split("=", 1) for line in self.output.read_text().splitlines())
        self.assertEqual(outputs["changed"], "true")
        report = json.loads(outputs["report"])
        self.assertIn("error", report["manggo"])
        self.assertEqual(update.candidates(report), {"multilogin": self.new})

    def test_pushes_only_good_cask_before_failing(self):
        self.init_repo()
        self.report.update({"manggo": self.new, "multilogin": self.new, "fladder": {"error": "timeout"}})
        def verify(token, candidate):
            if token == "multilogin":
                raise ValueError("invalid signature")
            return candidate
        with patch.dict(os.environ, {"SCAN": json.dumps(self.report)}), patch.object(
            update, "validate_candidate", side_effect=verify
        ):
            self.assertEqual(update.ci("verify"), 0)
        verified = json.loads(self.output.read_text().splitlines()[0].split("=", 1)[1])
        self.assertEqual(self.finish(verified), 1)
        self.assertEqual(self.git("--git-dir=remote.git", "diff", "--name-only", "main~", "main"),
                         "Casks/manggo.rb")
        self.assertIn("timeout", self.summary.read_text())
        self.assertIn("invalid signature", self.summary.read_text())
        self.assertEqual(update.pinned("manggo"), self.new)
        self.assertEqual(self.finish(verified), 1)
        self.assertEqual(self.git("--git-dir=remote.git", "rev-list", "--count", "main"), "2")

    def test_missing_malformed_and_drifted_verifications_fail_closed(self):
        self.report["multilogin"] = self.new
        for result in ({}, {"multilogin": {**self.new, "sha256": "b" * 64}},
                       {"multilogin": {"error": "SHA-256 mismatch"}}):
            with patch.object(update, "publish") as push:
                self.assertEqual(self.finish(result), 1)
                push.assert_not_called()
        with patch.object(update, "publish") as push:
            self.assertEqual(self.finish({"multilogin": self.new}, job="failure"), 1)
            push.assert_not_called()

    def test_all_success_and_push_failure(self):
        self.report["stacher7"] = self.new
        with patch.object(update, "publish", side_effect=RuntimeError("push denied")):
            self.assertEqual(self.finish({"stacher7": self.new}), 1)
            self.assertIn("push denied", self.summary.read_text())
        self.report = dict.fromkeys(update.TOKENS)
        self.report["fladder"] = self.new
        with patch.object(update, "publish") as push:
            self.assertEqual(self.finish({"fladder": self.new}), 0)
            push.assert_called_once_with({"fladder": self.new})


if __name__ == "__main__":
    unittest.main()
