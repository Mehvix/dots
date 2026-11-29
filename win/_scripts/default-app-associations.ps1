# Export Windows default apps or restore them from the same XML.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('Export', 'Import')]
    [string]$Action,
    [string]$Path,
    [string]$HashTool = (Join-Path $HOME 'Downloads\UserChoiceLatestHash.exe'),
    [string]$OculanteExecutable
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false # Handle Python and DISM exit codes below.
if (-not $Path) { $Path = Join-Path (Split-Path -Parent $PSScriptRoot) 'default-app-associations.xml' }
$xmlPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)

if ($Action -eq 'Export') {
    if (-not $PSCmdlet.ShouldProcess($xmlPath, 'Export current Windows default apps')) { return }

    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this operation from an elevated PowerShell under your own Windows account.'
    }
} elseif (-not $PSCmdlet.ShouldProcess('current Windows account', "Restore default apps from '$xmlPath'")) {
    return
}

if ($Action -eq 'Import') {
    $python = Get-Command python -CommandType Application | Select-Object -First 1
    $xml = [xml](Get-Content -LiteralPath $xmlPath -Raw)
    if ($xml.DocumentElement.Name -ne 'DefaultAssociations') { throw "Not a default-app associations XML: $xmlPath" }
    if ($xml.DefaultAssociations.Association | Where-Object { $_.ProgId -eq 'Oculante.Image' -and $_.Identifier -match '^\.[\w.+-]+$' }) {
        & (Join-Path $PSScriptRoot 'register-oculante.ps1') -Path $xmlPath -Executable $OculanteExecutable
    }
    $toolPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($HashTool)
    $backend = Join-Path $PSScriptRoot 'default_app_associations.py'
    & $python.Source $backend $xmlPath $toolPath
    if ($LASTEXITCODE -eq 3) {
        Write-Host "UserChoiceLatestHash.exe is required for this import and was not found at:`n$toolPath"
        try {
            $answer = Read-Host 'Download from cssxn/UserChoiceLatestHash on GitHub, verify it, and continue? [y/N]'
        } catch {
            throw 'Cannot prompt for download. Run Import interactively or supply the executable with -HashTool.'
        }
        if (([string]$answer).Trim() -notmatch '^(y|yes)$') {
            Write-Output 'Import cancelled. No default app choices were changed.'
            return
        }
        & $python.Source $backend $xmlPath $toolPath --download-hash-tool
    }
    if ($LASTEXITCODE -ne 0) { throw "Import did not complete for the current account (exit $LASTEXITCODE)." }
    return
}

$dism = Join-Path ([Environment]::SystemDirectory) 'Dism.exe'
& $dism /Online "/Export-DefaultAppAssociations:$xmlPath"
if ($LASTEXITCODE -eq 3010) { Write-Warning 'DISM completed; restart required.' }
elseif ($LASTEXITCODE -ne 0) { throw "DISM export failed (exit $LASTEXITCODE). See $env:WINDIR\Logs\DISM\dism.log." }
