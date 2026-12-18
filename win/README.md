# stoh

Windows config tracker (GNU stow-inspired; copies instead of symlinks).

## Layout

```
win/
  stoh.py
  _scripts/      # standalone PowerShell scripts
  <pkg>/
    .stoh        # manifest
    <files...>   # mirror of subtree under target
```

## Manifest (`.stoh`)

Expands `%VAR%`, `$VAR`, and `~`. Ignores `#` comments and blank lines.

- **Bare line** (whole package -> target root):
  ```
  %APPDATA%
  ```
- **Explicit target** (required when using `source =`):
  ```
  target = %USERPROFILE%
  ```
- **Per-subdir mappings** (mutually exclusive with `target =`):
  ```
  roaming = %APPDATA%
  local   = %LOCALAPPDATA%
  home    = %USERPROFILE%
  ```
- **External source** (relative to `.stoh`; shares files with `stow/`, `collect` writes back to source):
  ```
  source = ../../stow/system
  target = %USERPROFILE%
  ```
- **Ignore lines** (repeatable per-line regex; skipped in diff/status/conflicts, stripped on `collect`):
  ```
  target = %ProgramFiles%\EqualizerAPO\config
  ignore = ^Window .* Position=
  ignore = ^Device( GUID)?=
  ```
- **Fonts mode** (copies to `C:\Windows\Fonts` and registers via `AddFontResource`; requires admin):
  ```
  fonts = true
  ```

## Commands

```sh
./stoh.py list              # packages + targets
./stoh.py status <pkg>      # per-file: ok / differs / missing
./stoh.py status --all --brief  # differing/missing only
./stoh.py diff --all        # live vs repo diff
./stoh.py sync [pkg ...]    # interactive drift review (defaults to all)
./stoh.py install <pkg>     # copy package -> system (prompts on conflict)
./stoh.py collect <pkg>     # pull tracked files back into package
./stoh.py evict <pkg>       # delete gitignored files from package
```

Flags: `--all`, `-n` (dry run), `-f` (force).

## Workflow

1. **New package:** `mkdir win/foo && echo '%APPDATA%\Foo' > win/foo/.stoh`, copy in files to track.
2. **Sync from disk:** `./stoh.py collect foo` (only refreshes already-tracked files; new files are opt-in).
3. **Fresh machine:** `./stoh.py install --all`.
4. **Drop junk:** add to `.gitignore`, then `./stoh.py evict foo`.

### Drift checks

In PowerShell, run `stoh-check` for a read-only drift check (requires `uv`).
PowerShell no longer scans at startup; Git Bash still does.

For automatic checks after merges and rebases, enable the Git hooks from the repo root:

```sh
git config --local core.hooksPath stow/git/.config/git/hooks
```

## Remove Microsoft Store (optional)

Elevated Windows PowerShell from repo root (existing accounts only):

```powershell
.\win\_scripts\remove-microsoft-store.ps1 -WhatIf  # preview
.\win\_scripts\remove-microsoft-store.ps1
```

## Default app associations

From repo root (default: `win/default-app-associations.xml`; supports `-Path`, `-WhatIf`):

```powershell
.\win\_scripts\default-app-associations.ps1 Export  # elevated: export via DISM
.\win\_scripts\default-app-associations.ps1 Import  # normal shell: restore to current account
```

`Import` needs apps installed first, Python on `PATH`, and [UserChoiceLatestHash](https://github.com/cssxn/UserChoiceLatestHash) (prompted download; `-HashTool`). Auto-registers portable `Oculante.Image` (`-OculanteExecutable`).
