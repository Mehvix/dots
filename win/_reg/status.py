#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["textual>=1,<9"]
# ///
"""Inspect, snapshot, and apply the Windows tweaks in this directory."""

import argparse
import ctypes
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Label, Log

if sys.platform == "win32":
    import winreg

ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "registry.snapshot.json"
VALUE = re.compile(r'(@|"(?:[^"\\]|\\["\\])*")\s*=\s*(.*)')
STRING = re.compile(r'"(?:[^"\\]|\\["\\])*"')
HIVES = {"HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE"}
TWEAK_FILE = re.compile(r"(.+)\.(on|off)\.(reg|ps1)")
# Only settings whose Windows default is equivalent to an explicit DWORD 0.
ZERO_DEFAULT_VALUES = {
    (r"HKEY_CURRENT_USER\Software\Microsoft\Clipboard", "EnableClipboardHistory"),
    (r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
     "NavPaneExpandToCurrentFolder"),
}


@dataclass
class Tweak:
    name: str
    files: dict[str, Path]


def discover(root=ROOT):
    tweaks = {}
    for path in sorted(root.rglob("*")):
        match = TWEAK_FILE.fullmatch(path.relative_to(root).as_posix())
        if match and path.is_file():
            name, state, kind = match.groups()
            tweaks.setdefault((name, kind), {})[state] = path
    return [Tweak(name, files) for (name, _), files in sorted(tweaks.items())]


def unquote(text):
    return re.sub(r'\\(["\\])', r'\1', text[1:-1])


def read_value(key, name):
    try:
        return winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None


def expected_value(data):
    if data == "-":
        return None
    if STRING.fullmatch(data):
        return unquote(data), winreg.REG_SZ
    if re.fullmatch(r"dword:[0-9a-fA-F]{8}", data):
        return int(data[6:], 16), winreg.REG_DWORD
    if re.fullmatch(r"hex:(?:[0-9a-fA-F]{2}(?:,\s*[0-9a-fA-F]{2})*)?", data):
        return bytes.fromhex(data[4:].replace(",", " ")), winreg.REG_BINARY
    raise ValueError(f"unsupported value: {data}")


def read_source(path):
    raw = path.read_bytes()
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return raw.decode(encoding)


def parse_reg(path):
    lines = read_source(path).replace("\\\r\n", "").replace("\\\n", "").splitlines()
    if not lines or lines[0] != "Windows Registry Editor Version 5.00":
        raise ValueError("missing .reg header")
    sections = []
    for line in map(str.strip, lines[1:]):
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            key = line[1:-1]
            hive, _, subkey = key.removeprefix("-").partition("\\")
            if hive not in HIVES or not subkey:
                raise ValueError(f"unsupported key: {key}")
            sections.append((key.removeprefix("-"), key.startswith("-"), []))
        elif (match := VALUE.fullmatch(line)) and sections and not sections[-1][1]:
            name, data = match.groups()
            sections[-1][2].append(("" if name == "@" else unquote(name), expected_value(data)))
        else:
            raise ValueError(f"unsupported line: {line}")
    if not sections:
        raise ValueError("no registry sections")
    return sections


def open_key(key):
    hive, subkey = key.split("\\", 1)
    return winreg.OpenKey(getattr(winreg, hive), subkey,
                          access=winreg.KEY_READ | winreg.KEY_WOW64_64KEY)


def value_matches(key, name, live, expected):
    if live == expected:
        return True
    if (key, name) not in ZERO_DEFAULT_VALUES:
        return False
    zero = (0, winreg.REG_DWORD)
    return (live, expected) in ((None, zero), (zero, None))


def section_matches(key, deleted, values):
    try:
        handle = open_key(key)
    except FileNotFoundError:
        return deleted or (bool(values) and all(value_matches(key, name, None, value)
                                               for name, value in values))
    with handle:
        return not deleted and all(value_matches(key, name, read_value(handle, name), value)
                                   for name, value in values)


def run_command(*args):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace", check=False)


def power_status():
    result = run_command("powercfg.exe", "/getactivescheme")
    if result.returncode:
        raise OSError(result.stdout.strip() or f"powercfg exited with {result.returncode}")
    guid = re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", result.stdout, re.I)
    if not guid:
        raise ValueError("could not read active power scheme")
    if guid[0].lower() == "381b4222-f694-41f0-9685-ff5bb260df2e":
        return "off"
    if (guid[0].lower() in {"e9a42b02-d5df-448d-aa00-03f14749eb61", "8c5e7fda-e8bf-4a96-9a85-cf3e3a8a7e2b"}
            or re.search(r"\((?:Ultimate|High) Performance\)\s*$", result.stdout, re.I)):
        return "on"
    return "other"


def tweak_status(tweak):
    try:
        on, off = (tweak.files[state] for state in ("on", "off"))
        if on.suffix == ".reg":
            on_matches, off_matches = (all([section_matches(*s) for s in parse_reg(path)])
                                       for path in (on, off))
            return {(True, False): "on", (False, True): "off",
                    (False, False): "other", (True, True): "both"}[on_matches, off_matches], ""
        if tweak.name == "power/ultimate-performance":
            return power_status(), "active plan only"
        return "unknown", "no live check for this script"
    except KeyError:
        return "unknown", "missing .on or .off file"
    except (OSError, ValueError) as error:
        return "unknown", str(error)


def snapshot(tweaks):
    """Read only keys and value names mentioned in the tweak files, never whole branches."""
    tracked = {}
    for tweak in tweaks:
        for path in tweak.files.values():
            if path.suffix != ".reg":
                continue
            try:
                for key, _, values in parse_reg(path):
                    tracked.setdefault(key, set()).update(name for name, _ in values)
            except (OSError, ValueError) as error:
                raise ValueError(f"{path}: {error}") from error

    result = {}
    for key, names in sorted(tracked.items()):
        try:
            handle = open_key(key)
        except FileNotFoundError:
            result[key] = None  # Absent key, not just an absent value.
            continue
        with handle:
            result[key] = values = {}
            for name in sorted(names):
                live = read_value(handle, name)
                if live is None:
                    values[name] = None
                else:
                    data, kind = live
                    values[name] = {"type": kind, "data": data.hex() if isinstance(data, bytes) else data}
    return result


def dump_snapshot(tweaks, path):
    if path.suffix.lower() != ".json":
        raise ValueError("snapshot path must end in .json")
    data = json.dumps(snapshot(tweaks), sort_keys=True, indent=2) + "\n"
    # Do not clobber the previous snapshot if the registry read or write fails.
    temp = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp_path = Path(temp.name)
    try:
        with temp:
            temp.write(data.encode("utf-8"))
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


def requires_admin(path):
    if path.suffix == ".reg":
        return any(key.startswith("HKEY_LOCAL_MACHINE\\") for key, _, _ in parse_reg(path))
    return False


def apply_tweak(path):
    if path.suffix == ".reg":
        if requires_admin(path) and not ctypes.windll.shell32.IsUserAnAdmin():
            raise PermissionError("This tweak needs administrator rights. Restart status.cmd as administrator.")
        return run_command("reg.exe", "import", str(path), "/reg:64")
    if path.suffix == ".ps1":
        return run_command("powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                           "RemoteSigned", "-File", str(path))
    raise ValueError(f"unsupported tweak file: {path}")


class Confirm(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical { width: 80%; height: auto; padding: 1 2;
                         border: round $accent; background: $surface; }
    Confirm Label { width: 100%; height: auto; }
    Confirm Horizontal { height: auto; margin-top: 1; }
    Confirm Button { margin-right: 2; }
    """

    def __init__(self, message, verb):
        super().__init__()
        self.message = message
        self.verb = verb

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self.message, markup=False)
            with Horizontal():
                yield Button("Cancel", id="cancel")
                yield Button(self.verb, id="confirm", variant="primary")

    def on_mount(self):
        self.query_one("#cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed):
        self.dismiss(event.button.id == "confirm")

    def action_cancel(self):
        self.dismiss(False)


class StatusApp(App):
    TITLE = "Windows tweaks"
    BINDINGS = [
        Binding("enter", "toggle", "Toggle"),
        Binding("e", "apply('on')", "Enable"),
        Binding("x", "apply('off')", "Disable"),
        Binding("r", "reload", "Refresh"),
        Binding("d", "dump", "Dump snapshot"),
        Binding("q", "quit", "Quit"),
    ]
    CSS = "DataTable { height: 1fr; } Log { height: 6; border-top: solid $accent; }"

    def __init__(self, tweaks, snapshot_path):
        super().__init__()
        self.tweaks = tweaks
        self.snapshot_path = snapshot_path
        self.statuses = []
        self.busy = False

    def compose(self) -> ComposeResult:
        yield Header()
        yield DataTable(cursor_type="row")
        yield Log(highlight=False, max_lines=200)
        yield Footer()

    def on_mount(self):
        table = self.query_one(DataTable)
        table.add_columns("Tweak", "Status", "Details")
        table.focus()
        self.action_reload()
        self.log_result("Select a tweak. Enter toggles on/off; E enables and X disables explicitly.")

    def log_result(self, message):
        self.query_one(Log).write_line(message)

    def action_reload(self):
        if self.busy:
            return
        table = self.query_one(DataTable)
        row = table.cursor_row
        table.clear()
        self.statuses = [tweak_status(tweak) for tweak in self.tweaks]
        table.add_rows((tweak.name, *status) for tweak, status in zip(self.tweaks, self.statuses))
        if self.tweaks:
            table.move_cursor(row=row)

    def on_data_table_row_selected(self, event: DataTable.RowSelected):
        self.action_toggle()

    def action_toggle(self):
        if self.busy or not self.tweaks:
            return
        status, _ = self.statuses[self.query_one(DataTable).cursor_row]
        if status not in ("on", "off"):
            self.log_result(f"Status is {status}; choose E (enable) or X (disable) explicitly.")
            return
        self.action_apply("off" if status == "on" else "on")

    def action_apply(self, state):
        if self.busy or not self.tweaks:
            return
        tweak = self.tweaks[self.query_one(DataTable).cursor_row]
        path = tweak.files.get(state)
        if path is None:
            self.log_result(f"No {state} file for {tweak.name}.")
            return
        try:
            admin = requires_admin(path)
            applies = next((line[2:] for line in read_source(path).splitlines()
                            if line.startswith(("; applies:", "# applies:"))), "")
        except (OSError, ValueError) as error:
            self.log_result(f"Cannot read {path.name}: {error}")
            return
        verb = "Enable" if state == "on" else "Disable"
        message = f"{verb} {tweak.name}?\n\nRun {path.name}"
        if applies:
            message += f"\n{applies}"
        if admin:
            message += "\nRequires running status.cmd as administrator."
        self.push_screen(Confirm(message, verb), lambda yes: self.start_job(path) if yes else None)

    def action_dump(self):
        if not self.busy:
            self.push_screen(Confirm(f"Write the live registry snapshot to:\n{self.snapshot_path}\n"
                                     "This replaces any previous snapshot.", "Dump"),
                             lambda yes: self.start_job() if yes else None)

    def check_action(self, action, parameters):
        return not self.busy or action not in {"toggle", "apply", "reload", "dump", "quit"}

    def start_job(self, path=None):
        self.busy = True
        self.refresh_bindings()
        self.log_result(f"Running {path.name}…" if path else "Reading the live registry…")
        self.run_job(path)

    @work(thread=True)
    def run_job(self, path):
        try:
            if path is None:
                dump_snapshot(self.tweaks, self.snapshot_path)
                message = f"Wrote {self.snapshot_path}"
            else:
                result = apply_tweak(path)
                outcome = f"failed (exit {result.returncode})" if result.returncode else "ran successfully"
                message = f"{path.name}: {outcome}."
                if result.stdout.strip():
                    message += f"\n{result.stdout.strip()}"
        except (OSError, ValueError) as error:
            message = str(error)
        self.call_from_thread(self.finish_job, message, path is not None)

    def finish_job(self, message, reload_status):
        self.busy = False
        self.refresh_bindings()
        self.query_one(Log).write(message + "\n")
        if reload_status:
            self.action_reload()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="print live status instead of opening the TUI")
    mode.add_argument("--dump", nargs="?", type=Path, const=SNAPSHOT, metavar="PATH",
                      help=f"write live registry values to {SNAPSHOT.name} (or PATH)")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.exit(1, "Run with Windows Python to read the Windows registry.\n")
    tweaks = discover()
    if args.dump is not None:
        try:
            dump_snapshot(tweaks, args.dump)
        except (OSError, ValueError) as error:
            parser.exit(1, f"Snapshot failed: {error}\n")
        print(f"Wrote {args.dump}")
    elif args.list or not (sys.stdin.isatty() and sys.stdout.isatty()):
        for tweak in tweaks:
            status, detail = tweak_status(tweak)
            print(f"{tweak.name:<38} {status}" + (f" ({detail})" if detail else ""))
    else:
        StatusApp(tweaks, SNAPSHOT).run()


if __name__ == "__main__":
    main()
