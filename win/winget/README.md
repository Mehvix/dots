# winget

As admin,
```powershell
winget source remove --name msstore
```

## Refresh

Reconcile installed packages against `packages.json`:
```sh
./refresh.py        # interactive; prompts on new entries
./refresh.py -n     # dry run (packages, PATH audit, Start shortcuts)
./refresh.py -y     # add all new entries without prompting
```

Ignored entries go to `.ignore` (gitignored, per-machine). Refresh also audits `PATH` (read-only) and updates Start menu shortcuts.

## Import

```sh
winget import -i packages.json --accept-package-agreements --accept-source-agreements
```
