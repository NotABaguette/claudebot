<#
.SYNOPSIS
  Update Forge Office on the air-gapped server from this Windows PC.

.DESCRIPTION
  Asks for the server's sudo password (hidden), takes -Bundle (a bundle folder or a downloaded artifact .zip) or
  downloads the newest bundle artifact from GitHub Actions, copies it with scp and runs
  `sudo forge-office.sh update` on the server: checksums, backup, load, start, health check, and an automatic
  rollback when anything fails. The sudo password goes over the SSH connection's standard input only.

  Windows PowerShell 5.1 or PowerShell 7, with the built-in OpenSSH client.

.EXAMPLE
  .\Update-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string]$User,
    [Parameter(Mandatory = $true)][string]$KeyFile,
    [string]$Bundle,
    # Install a bundle that is not release-signed (CI test builds). Never for production use.
    [switch]$AcceptUnsignedTestBundle,
    [string]$Repo = 'NotABaguette/claudebot',
    [string]$WorkDir = (Join-Path $env:USERPROFILE 'ForgeOffice')
)

. (Join-Path $PSScriptRoot 'ForgeOffice.Common.ps1')
Test-SshTool $KeyFile

$sudo = Read-Host -AsSecureString "sudo password for $User on $Server"

if ($Bundle) { $dir = Expand-Bundle $Bundle $WorkDir } else { $dir = Get-LatestBundle $Repo $WorkDir }
Write-Step ('bundle ' + (Split-Path -Leaf $dir))
Test-BundleIntegrity $dir ([bool]$AcceptUnsignedTestBundle)
$flag = ''
if ($AcceptUnsignedTestBundle) { $flag = '--accept-test-bundle ' }
$remote = Copy-BundleToServer $Server $User $KeyFile $dir

Write-Step "updating $Server"
$stdin = (ConvertFrom-Secure $sudo) + "`n"
$code = Invoke-Remote $Server $User $KeyFile "sudo -k -S -p '' forge-office update $flag'$remote'" $stdin
$stdin = $null
Write-Host ''
if ($code -eq 0) {
    Write-Host ('Update to {0} succeeded.' -f (Split-Path -Leaf $dir))
    $null = Invoke-Remote $Server $User $KeyFile "rm -rf '$remote'" ''
} else {
    Write-Host "Update FAILED (exit $code); the server rolled back to the previous version if it could (see above)."
    exit $code
}
