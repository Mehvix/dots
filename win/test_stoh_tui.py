"""Run: uv run --with 'textual>=8.2,<9' python -m unittest discover -s win -p 'test_stoh*.py'"""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if importlib.util.find_spec("textual") is None:
    raise unittest.SkipTest("Textual is only installed for the TUI; run with uv --with textual")

from textual.widgets import Button, RichLog

import stoh
from stoh_tui import Confirm, SyncApp


class SyncAppTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pkg, self.live = Path(folder.name) / "sample", Path(folder.name) / "live"
        self.pkg.mkdir()
        self.live.mkdir()
        self.repo_file, self.live_file = self.pkg / "config", self.live / "config"
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"STOH_TEST_LIVE": str(self.live)}).start()
        (self.pkg / ".stoh").write_text("target = %STOH_TEST_LIVE%\nignore = ^local=\n", encoding="utf-8")
        self.app = SyncApp([self.pkg])

    def diff(self):
        return "\n".join(line.text for line in self.app.query_one(RichLog).lines)

    async def test_diff_follows_selection_and_merge_keeps_staging_across_files(self):
        context = b"".join(f"{i}\n".encode() for i in range(8))
        repo_context = context.replace(b"\n", b"\r\n")
        self.repo_file.write_bytes(b"repo first\r\n" + repo_context + b"repo last\r\n\r\n")
        live = b"live first\nlocal=private\n" + context + b"live last\n"
        self.live_file.write_bytes(live)
        (self.pkg / "missing").write_bytes(b"missing preview\n")

        async with self.app.run_test(size=(100, 26)) as pilot:
            self.assertIn("- repo first", self.diff())
            self.assertIn("+ live first", self.diff())
            self.assertNotIn("local=private", self.diff())
            await pilot.click("#toggle")
            self.assertIn("[TAKE LIVE]", self.diff())
            await pilot.press("n", "down")
            self.assertIn("missing preview", self.diff())
            await pilot.press("up")
            self.assertEqual(self.app.current.staged, {0})
            self.assertEqual(self.app.current.index, 1)
            await pilot.press("s", "escape")
            self.assertTrue(self.repo_file.read_bytes().startswith(b"repo first\r\n"))
            await pilot.press("s", "y")
            self.assertEqual(self.repo_file.read_bytes(), b"live first\r\n" + repo_context + b"repo last\r\n\r\n")
            self.assertEqual(self.live_file.read_bytes(), live)
            self.assertNotIn("+ live first", self.diff())
            self.assertIn("+ live last", self.diff())

    async def test_pull_then_push_missing_rescans(self):
        self.repo_file.write_bytes(b"repo\n")
        self.live_file.write_bytes(b"live\r\nlocal=private\r\n")
        (self.pkg / "missing").write_bytes(b"install me\n")
        missing = self.live / "missing"
        async with self.app.run_test() as pilot:
            await pilot.click("#pull")
            await pilot.press("y")
            self.assertEqual(self.repo_file.read_bytes(), b"live\r\n")
            self.assertTrue(self.app.query_one("#pull", Button).disabled)
            await pilot.press("i", "enter")  # Cancel is focused by default.
            self.assertFalse(missing.exists())
            await pilot.press("i", "right")
            self.assertEqual(self.app.screen.focused.id, "confirm")
            await pilot.press("left", "enter")
            self.assertFalse(missing.exists())
            await pilot.press("i", "right", "enter")
            self.assertEqual(missing.read_bytes(), b"install me\n")
            self.assertIn("No drift", self.diff())

    async def test_refuses_to_overwrite_if_live_changed_since_preview(self):
        self.repo_file.write_bytes(b"repo\n")
        self.live_file.write_bytes(b"old\n")
        async with self.app.run_test() as pilot:
            await pilot.press("i")
            self.assertIsInstance(self.app.screen, Confirm)
            self.live_file.write_bytes(b"changed externally\n")
            await pilot.press("y")
            self.assertEqual(self.live_file.read_bytes(), b"changed externally\n")
            self.assertIn("+ changed externally", self.diff())

    async def test_binary_and_fonts_do_not_allow_hunk_merge(self):
        self.repo_file.write_bytes(b"repo\0")
        self.live_file.write_bytes(b"live\0")
        fonts = self.pkg.parent / "fonts"
        fonts.mkdir()
        (fonts / ".stoh").write_text("fonts = true\n", encoding="utf-8")
        (fonts / "example.ttf").write_bytes(b"font")
        app = SyncApp([fonts, self.pkg])
        with patch.object(stoh, "get_windows_fonts_dir", return_value=self.live):
            async with app.run_test() as pilot:
                self.assertTrue(app.query_one("#push", Button).disabled)
                await pilot.press("down")
                self.assertFalse(app.query_one("#push", Button).disabled)
                self.assertTrue(app.query_one("#toggle", Button).disabled)
