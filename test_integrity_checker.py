"""Tests for the standalone frontend integrity checker.

Run with:
    python -m unittest -v test_integrity_checker.py

The tests use temporary directories and never touch the live web folder.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import integrity_checker as checker


class IntegrityCheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="chatapp-integrity-test-")
        self.root = Path(self.tmp.name)
        self.web = self.root / "web"
        self.trusted = self.root / "trusted_web"
        self.log = self.root / "integrity.log"
        for base in (self.web, self.trusted):
            base.mkdir()
        self.write(self.trusted / "index.html", b"<h1>trusted</h1>\n")
        self.write(self.trusted / "assets" / "app.js", b"console.log('trusted');\n")
        self.copy_tree(self.trusted, self.web)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def write(path: Path, data: bytes):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    @staticmethod
    def copy_tree(source: Path, destination: Path):
        for item in source.rglob("*"):
            if item.is_file():
                target = destination / item.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(item.read_bytes())

    def run_check(self, *, dry_run=False):
        with checker.Log(self.log, quiet=True) as log:
            return checker.check_once(self.web, self.trusted, log, dry_run=dry_run)

    def test_clean_tree_passes(self):
        self.assertEqual(self.run_check(), 0)
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("summary checked=2", text)
        self.assertIn("modified=0 missing=0", text)

    def test_modified_file_is_restored(self):
        (self.web / "index.html").write_bytes(b"<h1>tampered</h1>\n")
        self.assertEqual(self.run_check(), 0)
        self.assertEqual((self.web / "index.html").read_bytes(), b"<h1>trusted</h1>\n")
        self.assertIn("modified path=index.html", self.log.read_text(encoding="utf-8"))

    def test_missing_file_is_restored(self):
        (self.web / "assets" / "app.js").unlink()
        self.assertEqual(self.run_check(), 0)
        self.assertEqual(
            (self.web / "assets" / "app.js").read_bytes(),
            b"console.log('trusted');\n",
        )
        self.assertIn("missing path=assets/app.js", self.log.read_text(encoding="utf-8"))

    def test_unexpected_file_is_reported_and_left_in_place(self):
        extra = self.web / "surprise.txt"
        extra.write_text("do not delete me", encoding="utf-8")
        self.assertEqual(self.run_check(), 1)
        self.assertTrue(extra.exists())
        self.assertIn("unexpected path=surprise.txt", self.log.read_text(encoding="utf-8"))

    def test_dry_run_changes_nothing(self):
        (self.web / "index.html").write_bytes(b"tampered")
        self.assertEqual(self.run_check(dry_run=True), 1)
        self.assertEqual((self.web / "index.html").read_bytes(), b"tampered")
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("dry_run=1", text)
        self.assertIn("restored=0", text)

    def test_update_trusted_snapshot(self):
        (self.web / "index.html").write_bytes(b"<h1>new release</h1>\n")
        with checker.Log(self.log, quiet=True) as log:
            self.assertEqual(checker.update_trusted(self.web, self.trusted, log, True), 0)
        self.assertEqual((self.trusted / "index.html").read_bytes(), b"<h1>new release</h1>\n")
        self.assertIn("trusted_updated files=2", self.log.read_text(encoding="utf-8"))

    def test_safe_join_rejects_parent_escape(self):
        with self.assertRaises(checker.UnsafePath):
            checker.safe_join(self.web, Path("..") / "outside.txt")

    def test_symlink_is_not_followed(self):
        outside = self.root / "outside-secret.txt"
        outside.write_text("secret", encoding="utf-8")
        link = self.web / "linked.txt"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is not permitted on this machine")
        self.assertEqual(self.run_check(), 1)
        self.assertTrue(outside.exists())
        self.assertIn("unsafe path=linked.txt", self.log.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
