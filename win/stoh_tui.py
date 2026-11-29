# /// script
# requires-python = ">=3.11"
# dependencies = ["textual>=8.2,<9"]
# ///
"""Full-screen drift review, launched by `stoh sync`."""

from __future__ import annotations

import difflib
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from stoh import FilePair, _is_ignored, _norm_text, copy_filtered, decode_text, safe_diff_line, scan_drift


@dataclass
class Review:
    pair: FilePair
    state: str
    repo_bytes: bytes | None = None
    live_bytes: bytes | None = None
    repo: list[str] = field(default_factory=list)
    live: list[str] = field(default_factory=list)
    hunks: list[list[tuple[str, int, int, int, int]]] = field(default_factory=list)
    staged: set[int] = field(default_factory=set)
    index: int = 0
    newline: str = "\n"
    message: str = ""

    @classmethod
    def load(cls, pair: FilePair, state: str) -> Review:
        review = cls(pair, state)
        if pair.mapping.fonts_mode:
            review.message = f"Font drift is read-only. Use stoh install {pair.package}."
        elif state == "blocked":
            review.message = "The live path isn't a regular file. Resolve it manually."
        else:
            review.repo_bytes = pair.repo.read_bytes()
            repo = decode_text(review.repo_bytes)

            def managed(text: str) -> list[str]:
                return [line for line in text.splitlines(keepends=True)
                        if not _is_ignored(line.rstrip(), pair.mapping.ignore)]

            if state == "missing":
                review.message = "Missing on live. Push to install the repo copy.\n"
                if repo is not None:
                    review.repo = managed(repo)
                return review

            review.live_bytes = pair.live.read_bytes()
            live = decode_text(review.live_bytes)
            if repo is None or live is None:
                review.message = "Binary or non-UTF-8 file. You can pull or push the whole file."
            else:
                review.repo, review.live = managed(repo), managed(live)
                matcher = difflib.SequenceMatcher(a=_norm_text(repo, pair.mapping.ignore),
                                                  b=_norm_text(live, pair.mapping.ignore), autojunk=False)
                review.hunks = list(matcher.get_grouped_opcodes())
                eol = re.search(r"\r\n|\n|\r", repo) or re.search(r"\r\n|\n|\r", live)
                if eol:
                    review.newline = eol[0]
                if not review.hunks:
                    review.message = "No managed text differences."
        return review

    def unchanged(self) -> bool:
        pair = self.pair
        if not pair.repo.is_file() or pair.repo.read_bytes() != self.repo_bytes:
            return False
        if self.state == "missing":
            return not pair.live.exists() and not pair.live.is_symlink()
        return pair.live.is_file() and pair.live.read_bytes() == self.live_bytes

    def merged_bytes(self) -> bytes:
        result: list[str] = []
        end = 0
        for index in sorted(self.staged):
            for tag, i, j, k, l in self.hunks[index]:
                if tag != "equal":
                    result.extend(self.repo[end:i])
                    result.extend(re.sub(r"(?:\r\n|\n|\r)\Z", self.newline, line) for line in self.live[k:l])
                    end = j
        result.extend(self.repo[end:])
        # An unterminated final line from either side can end up in the middle.
        return "".join(
            line if index == len(result) - 1 or line.endswith(("\r", "\n")) else line + self.newline
            for index, line in enumerate(result)
        ).encode("utf-8")

    def diff(self) -> tuple[Text, list[int]]:
        """Render all hunks and return the row of each hunk header for navigation."""
        text = Text()
        rows: list[int] = []
        if not self.hunks:
            text.append(self.message, "dim")
            if self.state == "missing" and self.repo:
                text.append("\n" + "\n".join(safe_diff_line(line.rstrip("\r\n")) for line in self.repo))
            return text, rows

        row = 0
        for index, group in enumerate(self.hunks):
            if index:
                text.append("\n")
                row += 1
            rows.append(row)
            old, new = group[0][1] + 1, group[0][3] + 1
            cursor = ">" if index == self.index else " "
            choice = "TAKE LIVE" if index in self.staged else "KEEP REPO"
            style = "bold bright_green" if index in self.staged else "cyan"
            text.append(f"{cursor} @@ {index + 1}/{len(self.hunks)}  repo:{old}  live:{new}  [{choice}]\n", style)
            row += 1
            for tag, i, j, k, l in group:
                if tag == "equal":
                    sections = [("  ", "dim", self.repo[i:j])]
                else:
                    sections = [("- ", "red", self.repo[i:j]), ("+ ", "green", self.live[k:l])]
                for prefix, color, lines in sections:
                    for line in lines:
                        text.append(prefix + safe_diff_line(line.rstrip("\r\n")) + "\n", color)
                        row += 1
        return text, rows


class Confirm(ModalScreen[bool]):
    BINDINGS = [
        ("escape,n", "cancel", "Cancel"), ("y", "accept", "Confirm"),
        Binding("left,up", "focus_cancel", show=False),
        Binding("right,down", "focus_confirm", show=False),
    ]
    CSS = """
    Confirm { align: center middle; }
    Confirm > Vertical { width: 64; max-width: 90%; height: auto; padding: 1 2;
                         border: round $accent; background: $surface; }
    Confirm Horizontal { height: auto; margin-top: 1; }
    Confirm Button { margin-right: 1; }
    Confirm .hint { margin-top: 1; color: $text-muted; }
    """

    def __init__(self, message: str, label: str):
        super().__init__()
        self.message_text = message
        self.label = label

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static(Text(self.message_text))
            with Horizontal():
                yield Button("Cancel", id="cancel")
                yield Button(self.label, variant="warning", id="confirm")
            yield Static("←/→ Select · Enter Activate · Esc Cancel", classes="hint")

    def on_mount(self) -> None:
        self.action_focus_cancel()

    def action_focus_cancel(self) -> None:
        self.query_one("#cancel", Button).focus()

    def action_focus_confirm(self) -> None:
        self.query_one("#confirm", Button).focus()

    @on(Button.Pressed)
    def confirm_button(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_accept(self) -> None:
        self.dismiss(True)


class ToolButton(Button, can_focus=False):
    """Mouse controls that leave keyboard focus on the file list or diff."""


class SyncApp(App):
    TITLE = "stoh sync"
    BINDINGS = [
        Binding("p", "previous_hunk", "Prev hunk"), Binding("n", "next_hunk", "Next hunk"),
        Binding("t", "toggle", "Toggle hunk"), Binding("s", "save", "Save merge"),
        Binding("c", "pull", "Pull"), Binding("i", "push", "Push"),
        Binding("r", "rescan", "Rescan"), Binding("q,ctrl+q", "request_quit", "Quit"),
    ]
    CSS = """
    #workspace { height: 1fr; }
    #files { width: 33%; min-width: 18; max-width: 46; height: 1fr; border: round $secondary; }
    #review { width: 1fr; }
    #paths { height: auto; max-height: 4; padding: 0 1; color: $text-muted; }
    #diff { height: 1fr; border: round $secondary; }
    #summary { height: 1; padding: 0 1; }
    #tools { height: 3; }
    #tools Button { min-width: 5; margin-right: 1; }
    """

    def __init__(self, pkgs: list[Path]):
        super().__init__()
        self.pkgs = pkgs
        self.entries: list[tuple[FilePair, str]] = []
        self.reviews: dict[tuple[Path, Path], Review] = {}
        self.current: Review | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="workspace"):
            yield OptionList(id="files")
            with Vertical(id="review"):
                yield Static(id="paths")
                yield RichLog(wrap=False, id="diff")
                yield Static(id="summary")
        with Horizontal(id="tools"):
            for label, action in (("< Hunk", "previous_hunk"), ("Hunk >", "next_hunk"),
                                  ("Take live", "toggle"), ("Save merge", "save"),
                                  ("Pull", "pull"), ("Push", "push"), ("Rescan", "rescan")):
                yield ToolButton(label, id=action)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#files", OptionList).focus()
        self.action_rescan()

    @staticmethod
    def key(pair: FilePair) -> tuple[Path, Path]:
        return pair.repo, pair.live

    def action_rescan(self) -> None:
        files = self.query_one("#files", OptionList)
        previous = files.highlighted or 0
        selected = self.key(self.current.pair) if self.current else None
        try:
            entries = scan_drift(self.pkgs)
        except OSError as error:
            self.notify(str(error), severity="error")
            return
        keep = {}
        for pair, state in entries:
            key = self.key(pair)
            review = self.reviews.get(key)
            if review and review.staged and review.state == state and review.pair.mapping == pair.mapping:
                try:
                    if review.unchanged():
                        keep[key] = review
                except OSError:
                    pass
        if any(review.staged and key not in keep for key, review in self.reviews.items()):
            self.notify("Files changed; stale staged hunks were discarded.", severity="warning")
        self.reviews = keep
        self.entries = entries
        files.border_title = f"Drift · {len(entries)}"
        files.clear_options()
        files.add_options(Option(Text(f"[{state}] {pair.package}: {pair.relative}")) for pair, state in entries)
        index = (next((i for i, (pair, _) in enumerate(entries) if self.key(pair) == selected),
                      min(previous, len(entries) - 1)) if entries else None)
        files.highlighted = index
        self.select(index)

    @on(OptionList.OptionHighlighted, "#files")
    def highlight_file(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_index == event.option_list.highlighted:
            self.select(event.option_index)

    def select(self, index: int | None) -> None:
        self.current = None
        if index is not None and 0 <= index < len(self.entries):
            pair, state = self.entries[index]
            key = self.key(pair)
            try:
                if key not in self.reviews:
                    self.reviews[key] = Review.load(pair, state)
                self.current = self.reviews[key]
            except OSError as error:
                self.notify(str(error), severity="error")
        self.render_review(jump=True)

    def render_review(self, *, jump: bool = False) -> None:
        diff = self.query_one("#diff", RichLog)
        paths = self.query_one("#paths", Static)
        review = self.current
        x, y = diff.scroll_x, diff.scroll_y
        diff.clear()
        summary = ""
        if review:
            paths.update(Text(f"Repo: {review.pair.repo}\nLive: {review.pair.live}"))
            diff.border_title = "− Repo / + Live"
            text, rows = review.diff()
            diff.write(text, scroll_end=False)
            if rows:
                summary = f"Hunk {review.index + 1}/{len(rows)} · {len(review.staged)} staged · Writes only on confirmation"
                if jump:
                    y = rows[review.index]
            elif jump:
                y = 0
        else:
            paths.update("")
            diff.border_title = "Diff"
            diff.write("No drift. Press r to rescan or q to quit." if not self.entries else "Preview unavailable.")
            y = 0
        self.call_after_refresh(diff.scroll_to, x=0 if jump else x, y=y, animate=False, immediate=True)
        self.query_one("#summary", Static).update(Text(summary))
        states = {
            "previous_hunk": bool(review and review.index > 0),
            "next_hunk": bool(review and review.index + 1 < len(review.hunks)),
            "toggle": bool(review and review.hunks), "save": bool(review and review.staged),
            "pull": bool(review and review.state == "differs" and review.repo_bytes is not None),
            "push": bool(review and review.repo_bytes is not None),
        }
        for name, enabled in states.items():
            self.query_one(f"#{name}", Button).disabled = not enabled
        toggle = self.query_one("#toggle", Button)
        toggle.label = "Keep repo" if review and review.index in review.staged else "Take live"

    @on(Button.Pressed, "#tools Button")
    async def tool_pressed(self, event: Button.Pressed) -> None:
        await self.run_action(event.button.id)

    def move_hunk(self, offset: int) -> None:
        review = self.current
        if review and 0 <= review.index + offset < len(review.hunks):
            review.index += offset
            self.render_review(jump=True)

    def action_previous_hunk(self) -> None:
        self.move_hunk(-1)

    def action_next_hunk(self) -> None:
        self.move_hunk(1)

    def action_toggle(self) -> None:
        if self.current and self.current.hunks:
            self.current.staged.symmetric_difference_update({self.current.index})
            self.render_review()

    def action_save(self) -> None:
        self.confirm_write("save")

    def action_pull(self) -> None:
        self.confirm_write("pull")

    def action_push(self) -> None:
        self.confirm_write("push")

    def confirm_write(self, action: str) -> None:
        review = self.current
        if not review or self.query_one(f"#{action}", Button).disabled:
            return
        pair = review.pair
        if action == "save":
            message = f"Save {len(review.staged)} selected live hunk(s) to the repo?\n{pair.repo}\n\nLive will not change."
        elif action == "pull":
            message = f"Replace the repo file with the live copy?\n{pair.repo}"
        else:
            message = f"Copy the repo file to live?\n{pair.live}"
            if pair.mapping.ignore and review.state == "differs":
                message += "\n\nPush replaces the whole file, including machine-local lines."
        if review.staged and action != "save":
            message += "\n\nThis will discard the staged hunks."

        def apply(confirmed: bool | None) -> None:
            if not confirmed:
                return
            try:
                if not review.unchanged():
                    self.notify("A file changed since the preview. Nothing written.", severity="warning")
                    self.action_rescan()
                    return
                if action == "save":
                    pair.repo.write_bytes(review.merged_bytes())
                elif action == "pull":
                    copy_filtered(pair.live, pair.repo, pair.mapping.ignore)
                else:
                    pair.live.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(pair.repo, pair.live)
            except OSError as error:
                self.notify(str(error), severity="error")
                return
            self.reviews.pop(self.key(pair), None)
            self.notify({"save": "Merge saved to repo. Live unchanged.", "pull": "Pulled into repo.",
                         "push": "Pushed to live."}[action])
            self.action_rescan()

        self.push_screen(Confirm(message, {"save": "Save merge", "pull": "Pull", "push": "Push"}[action]), apply)

    def action_request_quit(self) -> None:
        if any(review.staged for review in self.reviews.values()):
            self.push_screen(Confirm("Quit and discard unsaved hunks?", "Quit"),
                             lambda confirmed: self.exit() if confirmed else None)
        else:
            self.exit()


if __name__ == "__main__":
    SyncApp([Path(pkg) for pkg in sys.argv[1:]]).run()
