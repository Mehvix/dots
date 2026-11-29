Set-PSReadLineOption -EditMode Emacs    # MUST precede the oh-my-posh init below, as this resets ALL PSReadLine key handlers to the mode's default

# STFU
$ErrorView = 'CategoryView'
if (Get-Command Get-PSSubsystem -ErrorAction SilentlyContinue) {
    foreach ($feedback in (Get-PSSubsystem -Kind FeedbackProvider).Implementations) {
        if ($feedback.Name -eq 'General Feedback') {
            [System.Management.Automation.Subsystem.SubsystemManager]::UnregisterSubsystem('FeedbackProvider', $feedback.Id)
        }
    }
}

# --- oh-my-posh: cached + trimmed init ---
# oh-my-posh renders by spawning its 20MB binary, and process creation is slow
# on this box (EDR scans every launch, ~350ms each). We cache the generated init
# script and dot-source it; on regen we also strip the one spawn oh-my-posh makes
# at load time just to style the *continuation* prompt (the rare multi-line `>>`
# case), replacing it with a static string.
# The cache regenerates (and re-trims) whenever the exe or theme changes.
$ompCache = "$env:LOCALAPPDATA\omp_init.ps1"
$ompTheme = "$HOME\dots\stow\omp\.config\omp\theme.json"
$ompExe   = (Get-Command oh-my-posh -ErrorAction SilentlyContinue).Source
if ($ompExe) {
    $stale = -not (Test-Path $ompCache) -or
             (Get-Item $ompExe).LastWriteTime   -gt (Get-Item $ompCache).LastWriteTime -or
             (Get-Item $ompTheme).LastWriteTime -gt (Get-Item $ompCache).LastWriteTime
    if ($stale) {
        $lines = & $ompExe init pwsh --config $ompTheme --print
        $inject = "        `$Arguments = @('--config', '$ompTheme') + `$Arguments"
        # Trim the load-time `secondary` spawn -> static continuation prompt.
        $esc = [char]27
        $static = '    Set-PSReadLineOption -ContinuationPrompt ("' + $esc + '[38;2;97;175;239m>> ' + $esc + '[0m")'
        $lines = $lines | ForEach-Object {
            if     ($_ -match 'Set-PSReadLineOption -ContinuationPrompt.*Invoke-Utf8Posh.*secondary') { $static }
            elseif ($_ -match '^\s*param\(\[string\[\]\]\$Arguments = @\(\)\)') { $_; $inject }
            else   { $_ }
        }
        $lines | Out-File -FilePath $ompCache -Encoding utf8
    }
    . $ompCache
}

# Reset terminal modes at every prompt (wraps oh-my-posh's prompt, so must follow it).
# If a program dies without its teardown -- e.g. ssh dropped by PC sleep, so the
# remote tmux never disables its modes -- WT is left in alt-screen + mouse
# reporting and the wheel stops scrolling / cycles history. Programs re-enable
# what they need on startup, so this only clears leftovers. Same idea as the
# ble.sh PRECMD reset in stow/bash/.config/blesh/init.sh.
# No ?1049l (leave alt-screen): WT 1.27+ restores the saved cursor on it even when
# already on the main screen, and since this also runs during omp's transient
# redraw on Enter, command output then overwrites the prompt line.
$__promptInner = $function:prompt
function prompt {
    $p = & $__promptInner   # first: omp reads $? / $LASTEXITCODE, which any statement here would clobber
    $e = [char]27
    [Console]::Write("$e[?1000l$e[?1002l$e[?1003l$e[?1006l$e[?1004l$e[?2004l$e[?25h")
    # dupe cwd
    if ($env:WT_SESSION -and $PWD.Provider.Name -eq 'FileSystem') {
        [Console]::Write("$e]9;9;`"$($PWD.ProviderPath)`"$e\")
    }
    $p
}

Set-PSReadLineOption -HistoryNoDuplicates                  # HIST_IGNORE_ALL_DUPS
Set-PSReadLineOption -MaximumHistoryCount 100000           # HISTSIZE
Set-PSReadLineOption -HistorySaveStyle SaveIncrementally   # INC_APPEND_HISTORY / histappend
Set-PSReadLineOption -HistorySearchCursorMovesToEnd
# no as-you-type prediction popup; history recall is on-demand via up/down below.
# guarded because it throws when output is redirected (scripts/CI).
try { Set-PSReadLineOption -PredictionSource None } catch {}

# tab cycle matches inline (rather than displaying all)
Set-PSReadLineKeyHandler -Key Tab       -Function TabCompleteNext
Set-PSReadLineKeyHandler -Key Shift+Tab -Function TabCompletePrevious

# up/down = substring history search (zsh history-substring-search)
Set-PSReadLineKeyHandler -Key UpArrow   -Function HistorySearchBackward
Set-PSReadLineKeyHandler -Key DownArrow -Function HistorySearchForward
# ctrl+backspace / ctrl+arrows = word ops (^H backward-kill-word, Ctrl+Left/Right)
Set-PSReadLineKeyHandler -Key Ctrl+Backspace  -Function BackwardKillWord
Set-PSReadLineKeyHandler -Key Ctrl+LeftArrow  -Function BackwardWord
Set-PSReadLineKeyHandler -Key Ctrl+RightArrow -Function ForwardWord
# ctrl+n = cd .. (zsh cd-up-widget)
Set-PSReadLineKeyHandler -Key Ctrl+n -ScriptBlock {
    [Microsoft.PowerShell.PSConsoleReadLine]::RevertLine()
    [Microsoft.PowerShell.PSConsoleReadLine]::Insert('cd ..')
    [Microsoft.PowerShell.PSConsoleReadLine]::AcceptLine()
}

# --- fzf: on-demand only (spawns on keypress, never at startup) ---
if (Get-Command fzf -ErrorAction SilentlyContinue) {
    # ctrl+r = fuzzy history (honors your FZF_CTRL_R_OPTS: no-sort, exact, inline)
    Set-PSReadLineKeyHandler -Key Ctrl+r -ScriptBlock {
        $h = [System.Collections.ArrayList]@(Get-Content -ErrorAction SilentlyContinue (Get-PSReadLineOption).HistorySavePath)
        $h.Reverse()
        # -Unique keeps the first (most-recent) occurrence, dropping older dupes
        $pick = $h | Select-Object -Unique | fzf --no-sort --no-preview --wrap --exact --info=inline --reverse --height=40%
        if ($pick) {
            [Microsoft.PowerShell.PSConsoleReadLine]::RevertLine()
            [Microsoft.PowerShell.PSConsoleReadLine]::Insert($pick)
        }
    }


    # ctrl+t = fuzzy file picker, inserts the path
    Set-PSReadLineKeyHandler -Key Ctrl+t -ScriptBlock {
        $pick = fzf --reverse --height=40%
        if ($pick) { [Microsoft.PowerShell.PSConsoleReadLine]::Insert("$pick") }
    }
}

# aliases
Set-Alias v    nvim
Set-Alias vim  nvim
Set-Alias c    Clear-Host
function o { Invoke-Item @args }
function q { exit }
function mk { mkdir @args }
function mkcd { param($d) New-Item -ItemType Directory -Force -Path $d | Out-Null; Set-Location $d }
function get { curl.exe -O -L @args }
function ipp { Write-Host "Your ip is:"; (Invoke-RestMethod https://api.ipify.org) }
function npp { & "C:\Program Files\Notepad++\notepad++.exe" $args }
function m { mwinit.exe -f }
# Pin the GitHub Win32-OpenSSH build (winget Microsoft.OpenSSH.Preview); the inbox
# C:\Windows\System32\OpenSSH copy lags behind and can win on PATH.
$sshExe = 'C:\Program Files\OpenSSH\ssh.exe'
if (-not (Test-Path $sshExe)) { $sshExe = 'ssh.exe' }
# A dropped connection (e.g. PC sleep) kills ssh before the remote tmux sends rmcup,
# so WT stays in alt-screen: the cursor sits a line off and the next tmux comes up a
# row short until a resize. ?1049h then ?1049l gets back to the main screen either
# way. If ssh exited cleanly it's a save+restore no-op; a lone ?1049l would restore
# a stale cursor (see the prompt wrapper note above). Only runs after ssh, never per prompt.
#
# Remote link opens: for hosts with dots/scripts/open-local (it's $BROWSER and xdg-open
# there), forward a socket to ssh-url-opener.ps1 so links open in the Windows browser,
# never on the remote. Fresh socket path per connection, because sshd leaves the file
# behind when a session ends and won't bind over it (open-local --gc cleans up).
$sshUrlOpener = "$PSScriptRoot\Scripts\ssh-url-opener.ps1"
$sshUrlHosts  = 'etx', 'etx-slurm'
function Invoke-Ssh {
    $fwd = @()
    if (($args | Where-Object { $_ -in $sshUrlHosts }) -and (Test-Path $sshUrlOpener)) {
        $m = $null
        if ([Threading.Mutex]::TryOpenExisting('Local\ssh-url-opener', [ref]$m)) { $m.Dispose() }
        else {
            Start-Process "$PSHOME\pwsh.exe" -WindowStyle Hidden -ArgumentList '-NoProfile', '-NonInteractive', '-File', "`"$sshUrlOpener`""
        }
        $id = [guid]::NewGuid().ToString('N').Substring(0, 12)
        $fwd = '-R', "/tmp/$env:USERNAME-open-local.$id.sock:127.0.0.1:47213"
    }
    & $sshExe @fwd @args
    $rc = $LASTEXITCODE
    $e = [char]27
    [Console]::Write("$e[?1049h$e[?1049l")
    $global:LASTEXITCODE = $rc
}
function s { Invoke-Ssh @args }
function se { s etx @args }

function ws  { winget search --source winget @args }
function wi  { winget install --source winget @args }
function wu  { winget update --source winget @args }
function wua { winget upgrade --source winget --all @args }

# git
'gl', 'gp', 'gcm' | ForEach-Object { Remove-Item "Alias:$_" -Force -ErrorAction SilentlyContinue }
#^free up built-in aliases we want to reuse (they're ReadOnly, hence Remove-Item -Force)
function gs   { git status @args }
function gss  { git show @args }
function gb   { git branch @args }
function ga   { git add @args }
function gaa  { git add . }
function gcm  { git commit -m @args }
function gca  { git commit --amend @args }
function gcan { git commit --amend --no-edit @args }
function gco  { git checkout @args }
function gp   { git push @args }
function gf   { git fetch @args }
function gl   { git pull @args }
function gll  { git log @args }
function glo  { git log --oneline @args }
function gd   { git diff @args }
function gyc  { git cherry-pick --continue --no-edit }
function gys  { git cherry-pick --skip }
function gya  { git cherry-pick --abort }

function vp { nvim $PROFILE }
Remove-Item Alias:rp -Force -ErrorAction SilentlyContinue
function rp { . $PROFILE }

# at interactive startup:
if ($IsWindows -and $Host.Name -eq 'ConsoleHost' -and
    -not [Console]::IsInputRedirected -and -not [Console]::IsOutputRedirected) {
    $stohArgs = [Environment]::GetCommandLineArgs()
    $stohPath = "$HOME\dots\win\stoh.py"
    if (-not ($stohArgs -match '^-(NonInteractive|noni)$') -and
        (($stohArgs -match '^-(NoExit|noe)$') -or -not ($stohArgs -match '^-(Command|c|EncodedCommand|e|ec|File|f|CommandWithArgs|cwa)$')) -and
        (Test-Path -LiteralPath $stohPath -PathType Leaf) -and (Get-Command uv -ErrorAction SilentlyContinue)) {
        & uv run --offline --script $stohPath status --all --brief
    }
    Remove-Variable stohArgs, stohPath
}
