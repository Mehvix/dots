# Register the portable Oculante executable with Windows Default Apps and Open With.
[CmdletBinding()]
param(
    [string]$Executable,
    [string]$Path
)

$ErrorActionPreference = 'Stop'
if (-not $Path) { $Path = Join-Path (Split-Path -Parent $PSScriptRoot) 'default-app-associations.xml' }
if (-not $Executable) {
    $Executable = Join-Path $env:LOCALAPPDATA 'Programs\Oculante\oculante.exe'
}
$exe = Get-Item -LiteralPath $Executable
if ($exe.PSIsContainer -or $exe.Extension -ne '.exe') {
    throw "Expected an Oculante executable: $Executable"
}

$progId = 'Oculante.Image'
$capabilities = 'Software\Oculante\Capabilities'
$hive = [Microsoft.Win32.Registry]::CurrentUser

function Set-RegistryValues($path, $values) {
    $key = $hive.CreateSubKey($path)
    try {
        foreach ($entry in $values.GetEnumerator()) {
            $key.SetValue($entry.Key, $entry.Value, [Microsoft.Win32.RegistryValueKind]::String)
        }
    } finally {
        $key.Dispose()
    }
}

[xml]$defaults = Get-Content -LiteralPath $Path -Raw
$extensions = @{}
foreach ($association in $defaults.DefaultAssociations.Association) {
    if ($association.ProgId -eq $progId -and $association.Identifier -match '^\.[\w.+-]+$') {
        $extensions[$association.Identifier] = $progId
    }
}
if (-not $extensions.Count) { throw "No $progId file associations in '$Path'" }

Set-RegistryValues "Software\Classes\$progId" @{ '' = 'Oculante image'; FriendlyTypeName = 'Oculante image' }
Set-RegistryValues "Software\Classes\$progId\DefaultIcon" @{ '' = '"{0}",0' -f $exe.FullName }
$command = '"{0}" "%1"' -f $exe.FullName
Set-RegistryValues "Software\Classes\$progId\shell\open\command" @{ '' = $command }
Set-RegistryValues $capabilities @{
    ApplicationName = 'Oculante'
    ApplicationDescription = 'Oculante image viewer'
    ApplicationIcon = '"{0}",0' -f $exe.FullName
}
Set-RegistryValues "$capabilities\FileAssociations" $extensions
Set-RegistryValues 'Software\RegisteredApplications' @{ Oculante = $capabilities }

$app = 'Software\Classes\Applications\oculante.exe'
Set-RegistryValues $app @{ FriendlyAppName = 'Oculante' }
Set-RegistryValues "$app\shell\open\command" @{ '' = $command }
$supportedTypes = @{}
foreach ($extension in $extensions.Keys) {
    $supportedTypes[$extension] = ''
    $key = $hive.CreateSubKey("Software\Classes\$extension\OpenWithProgids")
    try {
        $key.SetValue($progId, [byte[]]@(), [Microsoft.Win32.RegistryValueKind]::None)
    } finally {
        $key.Dispose()
    }
}
Set-RegistryValues "$app\SupportedTypes" $supportedTypes
Write-Output "Registered Oculante for $($extensions.Count) image types."
