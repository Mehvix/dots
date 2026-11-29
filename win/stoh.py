#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""stoh — stow-like config tracker for Windows.

Each package is a directory under win/ with a `.stoh` manifest. The manifest
chooses what to install where:

  Shorthand (one bare line) — whole package -> target:
    %USERPROFILE%

  Long form:
    source = ../stow/system     # optional; defaults to the package dir
    target = %USERPROFILE%      # whole-source target
    # OR per-subdir mappings:
    roaming = %APPDATA%
    local   = %LOCALAPPDATA%

Special handling:
  - Fonts: use `fonts = true` to install fonts from the source to Windows fonts directory

`collect` pulls live files into the source tree; `install` pushes them out;
`sync` reviews drift interactively; `evict` drops files that git ignores.
"""

from __future__ import annotations

import argparse
import difflib
import filecmp
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

WIN_DIR = Path(__file__).resolve().parent
MANIFEST = ".stoh"


def expand(path: str) -> Path:
    """Expand $VAR and %VAR% on any platform, then ~."""
    s = os.path.expandvars(path)
    # Also handle %VAR% on posix (expandvars there only does $VAR).
    while "%" in s:
        start = s.find("%")
        end = s.find("%", start + 1)
        if end == -1:
            break
        var = s[start + 1 : end]
        val = os.environ.get(var)
        if val is None:
            break
        s = s[:start] + val + s[end + 1 :]
    return Path(os.path.expanduser(s))


@dataclass
class Mapping:
    """A (subpath under source) -> (target root) mapping."""

    subpath: str  # "" means whole source tree
    target: Path
    source: Path  # already-resolved root to copy *from*
    fonts_mode: bool = False  # special handling for font installation
    ignore: tuple[re.Pattern[str], ...] = ()  # machine-local lines, never tracked

    def src_root(self) -> Path:
        return self.source if self.subpath == "" else self.source / self.subpath

    def dst_root(self) -> Path:
        return self.target if self.subpath == "" else self.target / self.subpath


# Reserved manifest keys that don't define a subpath mapping.
RESERVED_KEYS = {"source", "target", "fonts", "ignore"}


def parse_manifest(pkg_dir: Path) -> list[Mapping]:
    """Parse `.stoh`. Grammar:

      Whole-package shorthand (one bare line):
        %USERPROFILE%

      Long form (any combination):
        source = ../stow/system     # optional; defaults to package dir
        target = %USERPROFILE%      # whole-package target
        fonts = true                # enable font installation mode
        ignore = ^Window .* Position=   # regex; matching lines are machine-local (repeatable)
        <subdir> = <path>           # per-subdir target (mutually exclusive with `target`)
    """
    mf = pkg_dir / MANIFEST
    if not mf.exists():
        die(f"missing manifest: {mf}")
    lines = [
        ln.strip()
        for ln in mf.read_text().splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    if not lines:
        die(f"empty manifest: {mf}")

    # Shorthand: single bare line == whole package -> that target.
    if len(lines) == 1 and "=" not in lines[0]:
        return [Mapping("", expand(lines[0]), pkg_dir)]

    pkg_source: Path = pkg_dir
    pkg_target: Path | None = None
    fonts_mode: bool = False
    ignore: list[re.Pattern[str]] = []
    subs: list[tuple[str, str]] = []
    for ln in lines:
        if "=" not in ln:
            die(f"{mf}: expected key=value, got: {ln}")
        k, v = (s.strip() for s in ln.split("=", 1))
        if k == "source":
            pkg_source = (pkg_dir / expand(v)).resolve()
            if not pkg_source.is_dir():
                die(f"{mf}: source not a directory: {pkg_source}")
            continue
        if k == "target":
            pkg_target = expand(v)
            continue
        if k == "fonts":
            fonts_mode = v.lower() in ("true", "yes", "1")
            continue
        if k == "ignore":
            try:
                ignore.append(re.compile(v))
            except re.error as e:
                die(f"{mf}: bad ignore regex {v!r}: {e}")
            continue
        if not k or k in (".", ".."):
            die(f"{mf}: bad key: {k!r}")
        subs.append((k, v))

    if pkg_target is not None and subs:
        die(f"{mf}: cannot mix 'target=' with per-subdir mappings")
    if pkg_target is not None:
        return [Mapping("", pkg_target, pkg_source, fonts_mode, tuple(ignore))]
    if not subs and not fonts_mode:
        die(f"{mf}: no target specified")
    mappings: list[Mapping] = []
    if fonts_mode:
        # Font mode: source is the fonts directory, no target needed
        mappings.append(Mapping("", Path(), pkg_source, fonts_mode=True))
    else:
        for k, v in subs:
            sub = pkg_source / k
            if sub.exists() and not sub.is_dir():
                die(f"{mf}: {k} exists in source but is not a directory")
            mappings.append(Mapping(k, expand(v), pkg_source, ignore=tuple(ignore)))
    return mappings


def list_packages() -> list[Path]:
    return sorted(
        p for p in WIN_DIR.iterdir() if p.is_dir() and (p / MANIFEST).exists()
    )


def resolve_packages(names: list[str], all_flag: bool) -> list[Path]:
    if all_flag:
        return list_packages()
    if not names:
        die("specify package(s) or use --all")
    out = []
    for n in names:
        p = WIN_DIR / n
        if not p.is_dir():
            die(f"no such package: {n}")
        if not (p / MANIFEST).exists():
            die(f"package missing manifest: {n}/{MANIFEST}")
        out.append(p)
    return out


def walk_files(root: Path) -> list[Path]:
    """All files under root, excluding .stoh manifests and .git internals."""
    files: list[Path] = []
    if not root.exists():
        return files
    for p in root.rglob("*"):
        if p.is_file() and p.name != MANIFEST and ".git" not in p.parts:
            files.append(p)
    return files


Ignore = tuple[re.Pattern[str], ...]


def _is_ignored(line: str, ignore: Ignore) -> bool:
    return any(p.search(line) for p in ignore)


def _norm_text(text: str, ignore: Ignore = ()) -> list[str]:
    """Lines with trailing whitespace, trailing blank lines and ignored lines dropped.

    splitlines() already collapses CRLF/LF/CR, so this is line-ending- and
    trailing-whitespace-insensitive.
    """
    lines = [ln.rstrip() for ln in text.splitlines()]
    lines = [ln for ln in lines if not _is_ignored(ln, ignore)]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def same_content(a: Path, b: Path, ignore: Ignore = ()) -> bool:
    """True if two files are equal ignoring whitespace-only differences
    and lines matching an `ignore` pattern.

    Fast path is an exact byte compare; only files that differ byte-wise are
    decoded and re-compared with line endings and trailing whitespace ignored.
    Binary files that don't decode as UTF-8 fall back to the byte result.
    """
    if filecmp.cmp(a, b, shallow=False):
        return True
    try:
        return _norm_text(a.read_text(encoding="utf-8"), ignore) == _norm_text(
            b.read_text(encoding="utf-8"), ignore
        )
    except UnicodeDecodeError:
        return False


def copy_filtered(src: Path, dst: Path, ignore: Ignore = ()) -> None:
    """Copy src to dst, dropping ignored lines. Line endings are preserved.

    Binary files (NUL bytes or not UTF-8, e.g. .lnk) are copied verbatim.
    """
    if ignore:
        data = src.read_bytes()
        try:
            text = None if b"\0" in data else data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None:
            kept = [ln for ln in text.splitlines(keepends=True) if not _is_ignored(ln.rstrip(), ignore)]
            dst.write_bytes("".join(kept).encode("utf-8"))
            shutil.copystat(src, dst)
            return
    shutil.copy2(src, dst)


# ---------- font installation ----------


FONT_EXTENSIONS = {".ttf", ".otf", ".ttc", ".otc"}


def is_font_file(path: Path) -> bool:
    """Check if a file is a font file by extension."""
    return path.suffix.lower() in FONT_EXTENSIONS


# Per-user font registry key (HKCU). Writing here needs no admin rights,
# unlike C:\Windows\Fonts + HKLM. Supported since Windows 10 1809.
FONT_REG_SUBKEY = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"


def get_windows_fonts_dir() -> Path:
    """Get the per-user Windows Fonts directory (no admin required)."""
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        die("LOCALAPPDATA not set; cannot locate per-user fonts directory")
    return Path(local) / "Microsoft" / "Windows" / "Fonts"


def _font_reg_name(src: Path) -> str:
    """Registry value name Windows expects for a font, e.g. 'PT Mono (TrueType)'.

    We can't easily read the font's internal display name without parsing the
    file, so use the filename stem plus the type tag. This is the value name;
    the data is the full font path.
    """
    tag = "(OpenType)" if src.suffix.lower() in (".otf", ".otc") else "(TrueType)"
    return f"{src.stem} {tag}"


def _notify_font_change() -> None:
    """Notify windows without waiting for potentially unresponsive applications."""
    import ctypes
    from ctypes import wintypes

    HWND_BROADCAST = 0xFFFF
    WM_FONTCHANGE = 0x001D
    post_message = ctypes.windll.user32.PostMessageW
    post_message.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    post_message.restype = wintypes.BOOL
    # SendMessageW blocks until every recipient responds; one hung window can
    # stall the entire install. Queue this notification instead. A notification
    # failure must not roll back an otherwise successfully registered font.
    if not post_message(HWND_BROADCAST, WM_FONTCHANGE, 0, 0):
        print("  warning: could not broadcast font change; restart apps to refresh fonts")


def install_font_windows(src: Path, dry: bool = False) -> bool:
    """Install a font for the current user (no admin required).

    Copies into %LOCALAPPDATA%\\Microsoft\\Windows\\Fonts and registers it
    under HKCU so it persists across reboots.

    Returns True if the font was installed, False if it already exists.
    """
    if not sys.platform.startswith("win"):
        die("font installation is only supported on Windows")

    import ctypes

    fonts_dir = get_windows_fonts_dir()
    dst = fonts_dir / src.name

    # Check if font already installed (same bytes at destination).
    if dst.exists() and filecmp.cmp(src, dst, shallow=False):
        return False

    if dry:
        return True

    try:
        fonts_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

        # Register in the session so it's usable immediately...
        gdi32 = ctypes.windll.gdi32
        if gdi32.AddFontResourceW(str(dst)) <= 0:
            dst.unlink()
            print(f"  warning: failed to register font {src.name}")
            return False

        # ...and in HKCU so it survives a reboot. Per-user entries store the
        # full path as data (system fonts store just the filename).
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, FONT_REG_SUBKEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, _font_reg_name(src), 0, winreg.REG_SZ, str(dst))

        _notify_font_change()
        return True
    except Exception as e:
        print(f"  error installing {src.name}: {e}")
        if dst.exists():
            dst.unlink()
        return False


def uninstall_font_windows(font_file: Path, dry: bool = False) -> bool:
    """Uninstall a per-user font by its source file.

    Returns True if the font was uninstalled, False if it wasn't present.
    """
    if not sys.platform.startswith("win"):
        die("font uninstallation is only supported on Windows")

    import ctypes

    fonts_dir = get_windows_fonts_dir()
    font_path = fonts_dir / font_file.name

    if not font_path.exists():
        return False

    if dry:
        return True

    try:
        ctypes.windll.gdi32.RemoveFontResourceW(str(font_path))

        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, FONT_REG_SUBKEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, _font_reg_name(font_file))
        except FileNotFoundError:
            pass  # registry entry already gone

        font_path.unlink()
        _notify_font_change()
        return True
    except Exception as e:
        print(f"  error uninstalling {font_file.name}: {e}")
        return False


# ---------- conflict prompt ----------


class Prompter:
    def __init__(self, force: bool, dry: bool):
        self.force = force
        self.dry = dry
        self.yes_all = False
        self.no_all = False

    def confirm_overwrite(self, src: Path, dst: Path, ignore: Ignore = ()) -> bool:
        if self.force or self.yes_all:
            return True
        if self.no_all:
            return False
        # A dry run is a non-interactive preview: report the conflict and treat it
        # as "would overwrite" without blocking on input (which would EOF anyway).
        if self.dry:
            print(f"\nconflict: {dst}")
            print(f"  source: {src}")
            return True
        while True:
            print(f"\nconflict: {dst}")
            print(f"  source: {src}")
            try:
                ans = input("  overwrite? [y]es / [n]o / [a]ll / [s]kip-all / [d]iff / [q]uit: ").strip().lower()
            except EOFError:
                # No interactive stdin (piped/redirected). Refuse to guess; abort safely.
                die("no interactive input available; re-run with -f to force or -n to preview")
            except KeyboardInterrupt:
                sys.exit(130)
            if ans in ("y", "yes"):
                return True
            if ans in ("n", "no"):
                return False
            if ans == "a":
                self.yes_all = True
                return True
            if ans == "s":
                self.no_all = True
                return False
            if ans == "d":
                show_diff(src, dst, ignore)
                continue
            if ans == "q":
                sys.exit(130)


def decode_text(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def safe_diff_line(line: str) -> str:
    # Do not let config contents send terminal control sequences.
    return re.sub(r"[\x00-\x08\x0a-\x1f\x7f-\x9f]", lambda m: f"\\x{ord(m[0]):02x}", line)


def show_diff(a: Path, b: Path, ignore: Ignore = ()) -> None:
    a_text, b_text = decode_text(a.read_bytes()), decode_text(b.read_bytes())
    if a_text is None or b_text is None:
        print("  (binary or non-UTF-8, skipping diff)")
        return
    ta, tb = _norm_text(a_text, ignore), _norm_text(b_text, ignore)
    lines = list(difflib.unified_diff(tb, ta, fromfile=str(b), tofile=str(a), lineterm=""))
    if not lines:
        print("  (no managed text differences)")
        return
    for line in lines:
        print("  " + safe_diff_line(line))


# ---------- commands ----------


def cmd_install(pkgs: list[Path], prompter: Prompter) -> int:
    n_copied = n_skipped = n_same = 0
    n_fonts_installed = n_fonts_skipped = 0

    for pkg in pkgs:
        print(f"=== {pkg.name} ===", flush=True)
        for m in parse_manifest(pkg):
            src_root = m.src_root()

            if m.fonts_mode:
                # Font installation mode
                if not src_root.exists():
                    print(f"[{pkg.name}] skip: {src_root} (no source)")
                    continue

                for src in walk_files(src_root):
                    if not is_font_file(src):
                        continue

                    action = "would install font" if prompter.dry else "check/install font"
                    print(f"  {action} {src.name}", flush=True)
                    installed = install_font_windows(src, dry=prompter.dry)

                    if installed:
                        n_fonts_installed += 1
                    else:
                        n_fonts_skipped += 1
                continue

            # Regular file installation mode
            dst_root = m.dst_root()
            if not src_root.exists():
                print(f"[{pkg.name}] skip: {src_root} (no source)")
                continue
            for src in walk_files(src_root):
                rel = src.relative_to(src_root)
                dst = dst_root / rel
                if dst.exists() and dst.is_file():
                    if same_content(src, dst, m.ignore):
                        n_same += 1
                        continue
                    if not prompter.confirm_overwrite(src, dst, m.ignore):
                        print(f"  skip {dst}")
                        n_skipped += 1
                        continue
                action = f"would copy" if prompter.dry else "copy"
                print(f"  {action} {src} -> {dst}")
                if not prompter.dry:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                n_copied += 1

    if n_fonts_installed > 0 or n_fonts_skipped > 0:
        print(f"\ninstall: {n_copied} copied, {n_skipped} skipped, {n_same} unchanged, "
              f"{n_fonts_installed} fonts installed, {n_fonts_skipped} fonts already installed")
    else:
        print(f"\ninstall: {n_copied} copied, {n_skipped} skipped, {n_same} unchanged")
    return 0


def cmd_collect(pkgs: list[Path], prompter: Prompter) -> int:
    """Refresh tracked files from live system. Only files already present in pkg are pulled."""
    n_copied = n_skipped = n_same = n_missing = 0
    for pkg in pkgs:
        for m in parse_manifest(pkg):
            src_root = m.src_root()
            dst_root = m.dst_root()
            for tracked in walk_files(src_root):
                rel = tracked.relative_to(src_root)
                live = dst_root / rel
                if not live.exists():
                    print(f"  missing on disk: {live}")
                    n_missing += 1
                    continue
                if same_content(tracked, live, m.ignore):
                    n_same += 1
                    continue
                # live differs from tracked — pull live in
                if not prompter.confirm_overwrite(live, tracked, m.ignore):
                    print(f"  keep {tracked}")
                    n_skipped += 1
                    continue
                action = f"would pull" if prompter.dry else "pull"
                print(f"  {action} {live} -> {tracked}")
                if not prompter.dry:
                    copy_filtered(live, tracked, m.ignore)
                n_copied += 1
    print(
        f"\ncollect: {n_copied} pulled, {n_skipped} kept, {n_same} unchanged, {n_missing} missing-on-disk"
    )
    return 0


@dataclass
class FilePair:
    package: str
    relative: Path
    repo: Path
    live: Path
    mapping: Mapping

    def state(self) -> str:
        if not self.live.exists():
            return "blocked" if self.live.is_symlink() else "missing"
        if not self.live.is_file():
            return "blocked"
        equal = (
            filecmp.cmp(self.repo, self.live, shallow=False)
            if self.mapping.fonts_mode
            else same_content(self.repo, self.live, self.mapping.ignore)
        )
        return "ok" if equal else "differs"


def mapped_files(pkg: Path, m: Mapping, target: Path) -> Iterator[FilePair]:
    source = m.src_root()
    for repo in walk_files(source):
        if m.fonts_mode and not is_font_file(repo):
            continue
        relative = Path(repo.name) if m.fonts_mode else repo.relative_to(source)
        yield FilePair(pkg.name, relative, repo, target / relative, m)


def mapping_target(m: Mapping) -> Path:
    return get_windows_fonts_dir() if m.fonts_mode else m.dst_root()


def cmd_status(pkgs: list[Path], brief: bool = False) -> int:
    for pkg in pkgs:
        if not brief:
            print(f"=== {pkg.name} ===")
        for m in parse_manifest(pkg):
            target = mapping_target(m)
            if not brief:
                print(f"  {'fonts' if m.fonts_mode else m.subpath or '.'} -> {target}")
            for pair in mapped_files(pkg, m, target):
                state = pair.state()
                if not brief:
                    print(f"    [{state}] {pair.relative}")
                elif state != "ok":
                    print(f"stoh: [{state}] {pair.package}: {pair.relative}")
    return 0


def scan_drift(pkgs: list[Path]) -> list[tuple[FilePair, str]]:
    filecmp.clear_cache()
    drift = []
    for pkg in pkgs:
        for mapping in parse_manifest(pkg):
            for pair in mapped_files(pkg, mapping, mapping_target(mapping)):
                if (state := pair.state()) != "ok":
                    drift.append((pair, state))
    return sorted(drift, key=lambda item: (item[0].package, item[0].relative))


def cmd_sync(pkgs: list[Path]) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        die("sync requires an interactive terminal; use 'status' or 'diff' for scripts")
    uv = shutil.which("uv")
    if uv is None:
        die("sync requires uv to launch the TUI")
    try:
        return subprocess.run([
            uv, "run", "--script", str(WIN_DIR / "stoh_tui.py"),
            *(str(pkg.resolve()) for pkg in pkgs),
        ]).returncode
    except KeyboardInterrupt:
        return 130


def cmd_diff(pkgs: list[Path]) -> int:
    """Show a unified diff (live vs tracked) for every file that differs."""
    fonts_dir = get_windows_fonts_dir()
    n_diff = 0
    for pkg in pkgs:
        for m in parse_manifest(pkg):
            src_root = m.src_root()

            if m.fonts_mode:
                for tracked in walk_files(src_root):
                    if not is_font_file(tracked):
                        continue
                    installed_font = fonts_dir / tracked.name
                    if not installed_font.exists():
                        continue
                    if filecmp.cmp(tracked, installed_font, shallow=False):
                        continue
                    print(f"=== {pkg.name}: {tracked.name} ===")
                    show_diff(tracked, installed_font)
                    n_diff += 1
                continue

            dst_root = m.dst_root()
            for tracked in walk_files(src_root):
                rel = tracked.relative_to(src_root)
                live = dst_root / rel
                if not live.exists():
                    continue
                if same_content(tracked, live, m.ignore):
                    continue
                print(f"=== {pkg.name}: {rel} ===")
                show_diff(tracked, live, m.ignore)
                n_diff += 1
    if n_diff == 0:
        print("no differences")
    return 0


def cmd_evict(pkgs: list[Path], dry: bool) -> int:
    """Remove files from each package's source tree that git ignores."""
    repo_root = WIN_DIR.parent
    if not (repo_root / ".git").exists():
        die("evict: not in a git working tree")
    n_evicted = 0
    # collect distinct source roots (multiple mappings may share one)
    roots: list[Path] = []
    for pkg in pkgs:
        for m in parse_manifest(pkg):
            r = m.src_root()
            if r not in roots:
                roots.append(r)
    for root in roots:
        try:
            root.relative_to(repo_root)
        except ValueError:
            print(f"  skip {root} (outside repo)")
            continue
        files = walk_files(root)
        if not files:
            continue
        rels = [str(f.relative_to(repo_root)) for f in files]
        proc = subprocess.run(
            ["git", "check-ignore", "--stdin"],
            input="\n".join(rels),
            text=True,
            capture_output=True,
            cwd=repo_root,
        )
        ignored = set(proc.stdout.splitlines())
        for f, rel in zip(files, rels):
            if rel in ignored or rel.replace("\\", "/") in ignored:
                action = "would evict" if dry else "evict"
                print(f"  {action} {f}")
                if not dry:
                    f.unlink()
                n_evicted += 1
        if not dry:
            for d in sorted(
                (p for p in root.rglob("*") if p.is_dir()),
                key=lambda p: len(p.parts),
                reverse=True,
            ):
                try:
                    d.rmdir()
                except OSError:
                    pass
    print(f"\nevict: {n_evicted} file(s)")
    return 0


def cmd_list() -> int:
    fonts_dir = get_windows_fonts_dir()
    for pkg in list_packages():
        ms = parse_manifest(pkg)
        redirected = ms[0].source != pkg
        suffix = f"  (source: {ms[0].source})" if redirected else ""

        if ms[0].fonts_mode:
            print(f"  {pkg.name} -> {fonts_dir} (fonts){suffix}")
        elif len(ms) == 1 and ms[0].subpath == "":
            print(f"  {pkg.name} -> {ms[0].target}{suffix}")
        else:
            print(f"  {pkg.name}{suffix}")
            for m in ms:
                print(f"    {m.subpath} -> {m.target}")
    return 0


def die(msg: str) -> None:
    print(f"stoh: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> int:
    ap = argparse.ArgumentParser(prog="stoh", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_pkg_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("packages", nargs="*")
        p.add_argument("--all", action="store_true", help="operate on every package")
        p.add_argument("-n", "--dry-run", action="store_true")
        p.add_argument("-f", "--force", action="store_true", help="overwrite without prompting")

    add_pkg_args(sub.add_parser("install", help="copy package files onto the system"))
    add_pkg_args(sub.add_parser("collect", help="pull live files back into the package"))

    p_status = sub.add_parser("status", help="show diff/missing per tracked file")
    p_status.add_argument("packages", nargs="*")
    p_status.add_argument("--all", action="store_true")
    p_status.add_argument("--brief", action="store_true", help="only report differing or missing files")

    p_diff = sub.add_parser("diff", help="show a unified diff for each differing file")
    p_diff.add_argument("packages", nargs="*")
    p_diff.add_argument("--all", action="store_true")

    p_sync = sub.add_parser("sync", help="interactively review and resolve drift (all packages by default)")
    p_sync.add_argument("packages", nargs="*")
    p_sync.add_argument("--all", action="store_true")

    p_evict = sub.add_parser("evict", help="remove gitignored files from packages")
    p_evict.add_argument("packages", nargs="*")
    p_evict.add_argument("--all", action="store_true")
    p_evict.add_argument("-n", "--dry-run", action="store_true")

    sub.add_parser("list", help="list packages and their manifests")

    args = ap.parse_args()

    if args.cmd == "list":
        return cmd_list()

    pkgs = resolve_packages(args.packages, args.all or (args.cmd == "sync" and not args.packages))

    if args.cmd == "install":
        return cmd_install(pkgs, Prompter(args.force, args.dry_run))
    if args.cmd == "collect":
        return cmd_collect(pkgs, Prompter(args.force, args.dry_run))
    if args.cmd == "status":
        return cmd_status(pkgs, brief=args.brief)
    if args.cmd == "diff":
        return cmd_diff(pkgs)
    if args.cmd == "sync":
        return cmd_sync(pkgs)
    if args.cmd == "evict":
        return cmd_evict(pkgs, args.dry_run)
    die(f"unknown command: {args.cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
