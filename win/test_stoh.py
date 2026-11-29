"""Run: uv run --no-project python -m unittest discover -s win -p test_stoh.py"""

import contextlib
import ctypes
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import stoh


class FontNotificationTests(unittest.TestCase):
    def test_notification_is_queued_not_sent_synchronously(self):
        user32 = Mock()
        user32.PostMessageW.return_value = 1
        with patch.object(ctypes, "windll", Mock(user32=user32), create=True):
            stoh._notify_font_change()
        user32.PostMessageW.assert_called_once_with(0xFFFF, 0x001D, 0, 0)
        user32.SendMessageW.assert_not_called()
        self.assertEqual(len(user32.PostMessageW.argtypes), 4)

    def test_notification_failure_warns_without_raising(self):
        user32 = Mock()
        user32.PostMessageW.return_value = 0
        output = io.StringIO()
        with patch.object(ctypes, "windll", Mock(user32=user32), create=True):
            with contextlib.redirect_stdout(output):
                stoh._notify_font_change()
        self.assertIn("warning:", output.getvalue())


class BriefStatusTests(unittest.TestCase):
    def test_only_drift_is_printed_and_clean_is_silent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pkg, live = root / "sample", root / "live"
            pkg.mkdir()
            live.mkdir()
            mapping = stoh.Mapping("", live, pkg)
            (pkg / "same").write_text("same", encoding="utf-8")
            (live / "same").write_text("same", encoding="utf-8")
            output = io.StringIO()
            with patch.object(stoh, "parse_manifest", return_value=[mapping]), contextlib.redirect_stdout(output):
                self.assertEqual(stoh.cmd_status([pkg], brief=True), 0)
                self.assertEqual(output.getvalue(), "")
                (pkg / "changed").write_text("repo", encoding="utf-8")
                (live / "changed").write_text("live", encoding="utf-8")
                (pkg / "absent").touch()
                self.assertEqual(stoh.cmd_status([pkg], brief=True), 0)
            self.assertCountEqual(output.getvalue().splitlines(), [
                "stoh: [differs] sample: changed", "stoh: [missing] sample: absent",
            ])

    def test_woff2_is_not_a_windows_installable_font(self):
        self.assertFalse(stoh.is_font_file(Path("font.woff2")))
        self.assertTrue(stoh.is_font_file(Path("font.ttf")))


class SyncLaunchTests(unittest.TestCase):
    def test_passes_absolute_package_paths_to_uv_runner(self):
        package = Path("win/sample")
        with (
            patch.object(stoh.sys.stdin, "isatty", return_value=True),
            patch.object(stoh.sys.stdout, "isatty", return_value=True),
            patch.object(stoh.shutil, "which", return_value="uv"),
            patch.object(stoh.subprocess, "run", return_value=Mock(returncode=0)) as run,
        ):
            self.assertEqual(stoh.cmd_sync([package]), 0)
        run.assert_called_once_with([
            "uv", "run", "--script", str(stoh.WIN_DIR / "stoh_tui.py"), str(package.resolve()),
        ])


if __name__ == "__main__":
    unittest.main()
