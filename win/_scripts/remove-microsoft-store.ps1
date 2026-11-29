#Requires -RunAsAdministrator

<#
.SYNOPSIS
Removes the Microsoft Store app for all existing Windows user accounts.
.DESCRIPTION
Leaves provisioning for future accounts and the WinGet msstore source unchanged.
#>
[CmdletBinding(SupportsShouldProcess)]
param()

$ErrorActionPreference = 'Stop'
$store = 'Microsoft.WindowsStore'

function Get-InstalledStorePackage {
    Get-AppxPackage -AllUsers -Name $store |
        Where-Object { $_.PackageUserInformation.InstallState -contains 'Installed' }
}

$packages = @(Get-InstalledStorePackage | Sort-Object -Property PackageFullName -Unique)
if ($packages.Count -eq 0) {
    Write-Output 'Microsoft Store is already absent from all existing accounts.'
    return
}

$removed = @(
    foreach ($package in $packages) {
        if ($PSCmdlet.ShouldProcess($package.PackageFullName, 'Remove for all existing users')) {
            Remove-AppxPackage -Package $package.PackageFullName -AllUsers -Confirm:$false | Out-Null
            $package.PackageFullName
        }
    }
)

if ($removed.Count -gt 0) {
    $remaining = @(Get-InstalledStorePackage | Where-Object { $_.PackageFullName -in $removed })
    if ($remaining.Count -gt 0) {
        throw "Microsoft Store is still installed for at least one account: $($remaining.PackageFullName -join ', ')"
    }
    Write-Output 'Removed the selected Microsoft Store packages for all existing accounts.'
}
