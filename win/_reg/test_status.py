"""Run with uv run --with 'textual>=1,<9' python -m unittest discover -s win/_reg."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import status


@unittest.skipUnless(sys.platform == "win32", "Windows registry types required")
class StatusTests(unittest.TestCase):
    def test_zero_and_missing_match_only_for_known_defaults(self):
        tweaks = {t.name: t for t in status.discover()}
        dword = status.winreg.REG_DWORD
        for name in ("input/clipboard-history", "explorer/nav-pane-expand"):
            for live, expected in ((None, "off"), ((0, dword), "off"),
                                   ((1, dword), "on"), (("0", status.winreg.REG_SZ), "other")):
                with (self.subTest(name=name, live=live),
                      patch.object(status, "open_key", return_value=MagicMock()),
                      patch.object(status, "read_value", return_value=live)):
                    self.assertEqual(status.tweak_status(tweaks[name]), (expected, ""))
            with patch.object(status, "open_key", side_effect=FileNotFoundError):
                self.assertEqual(status.tweak_status(tweaks[name]), ("off", ""))

        # Zero hides Task View; a missing value must not match that override.
        with patch.object(status, "open_key", side_effect=FileNotFoundError):
            self.assertEqual(status.tweak_status(tweaks["taskbar/hide-task-view"]), ("off", ""))


@unittest.skipUnless(sys.platform == "win32", "Windows registry types required")
class SnapshotTests(unittest.TestCase):
    def test_dump_only_reads_tracked_entries(self):
        tweak = next(t for t in status.discover() if t.name == "explorer/classic-context-menu")
        parent, _, _ = status.parse_reg(tweak.files["off"])[0]
        child, _, _ = status.parse_reg(tweak.files["on"])[0]
        key = MagicMock()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            with (patch.object(status, "open_key", return_value=key) as open_key,
                  patch.object(status, "read_value", return_value=(b"\x00\xff", 3)) as read):
                status.dump_snapshot([tweak], path)
            self.assertEqual([call.args[0] for call in open_key.call_args_list], [parent, child])
            read.assert_called_once_with(key, "")
            self.assertEqual(json.loads(path.read_bytes()), {parent: {}, child: {"": {"type": 3, "data": "00ff"}}})

            with patch.object(status, "open_key", side_effect=FileNotFoundError):
                status.dump_snapshot([tweak], path)
            self.assertEqual(json.loads(path.read_bytes()), {parent: None, child: None})

            with patch.object(status, "open_key", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    status.dump_snapshot([tweak], path)
            self.assertEqual(json.loads(path.read_bytes()), {parent: None, child: None})

    def test_dispatches_reg_and_power_scripts(self):
        tweaks = {t.name: t for t in status.discover()}
        reg = tweaks["explorer/classic-context-menu"].files["on"]
        ps1 = tweaks["power/ultimate-performance"].files["off"]
        with patch.object(status, "run_command") as run:
            status.apply_tweak(reg)
            run.assert_called_once_with("reg.exe", "import", str(reg), "/reg:64")
            run.reset_mock()
            status.apply_tweak(ps1)
            self.assertEqual(run.call_args.args[0], "powershell.exe")
            self.assertEqual(run.call_args.args[-2:], ("-File", str(ps1)))


@unittest.skipUnless(sys.platform == "win32", "Windows registry types required")
class TuiTests(unittest.IsolatedAsyncioTestCase):
    async def test_confirm_cancel_apply_and_dump(self):
        tweak = next(t for t in status.discover() if t.name == "explorer/classic-context-menu")
        app = status.StatusApp([tweak], status.SNAPSHOT)
        result = subprocess.CompletedProcess([], 0, "test output")
        with (patch.object(status, "tweak_status", side_effect=[("off", ""), ("on", "")]),
              patch.object(status, "apply_tweak", return_value=result) as apply,
              patch.object(status, "dump_snapshot") as dump):
            async with app.run_test() as pilot:
                await pilot.press("enter")
                self.assertIsInstance(app.screen, status.Confirm)
                await pilot.press("escape")
                apply.assert_not_called()
                await pilot.press("enter")
                self.assertTrue(await pilot.click("#confirm"))
                await app.workers.wait_for_complete()
                apply.assert_called_once_with(tweak.files["on"])
                self.assertEqual(app.statuses, [("on", "")])
                self.assertTrue(any("test output" in line for line in app.query_one(status.Log).lines))

                await pilot.press("d")
                self.assertTrue(await pilot.click("#confirm"))
                await app.workers.wait_for_complete()
                dump.assert_called_once_with([tweak], status.SNAPSHOT)
