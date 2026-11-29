# fonts

`stoh` copies desktop fonts from `stow/fonts/.local/share/fonts/` to the current user's Windows Fonts directory and registers them for that user.

From `win/`:
```powershell
.\stoh.cmd status fonts         # check status
.\stoh.cmd install fonts -n     # dry run
.\_scripts\install-fonts.ps1    # install (auto-elevates)
.\stoh.cmd install fonts        # install for the current user
```
