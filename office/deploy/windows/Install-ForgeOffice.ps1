<#
.SYNOPSIS
  First install of Forge Office on the air-gapped Ubuntu 24.04 server, from this Windows PC.

.DESCRIPTION
  1. Asks for the server's sudo password (hidden), the address people will use, and the LLM gateway URL and key.
  2. Uses -Bundle (a bundle folder or a downloaded artifact .zip), or downloads the newest bundle artifact from
     GitHub Actions (needs internet on this PC and a GitHub token; gh is used for the token when installed).
  3. Copies the bundle to the server with scp (your SSH key) and runs `sudo forge-office.sh install` there.
     The sudo password and the answers go over the SSH connection's standard input only: never on a command
     line, never in a file.
  4. Prints the addresses, where the generated admin password and app token are stored (never the secrets), and health.

  Windows PowerShell 5.1 or PowerShell 7, with the built-in OpenSSH client.

.EXAMPLE
  .\Install-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519
.EXAMPLE
  .\Install-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519 -Bundle D:\forge-office-0.2.0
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

# The sudo password first, before anything slow happens.
$sudo = Read-Host -AsSecureString "sudo password for $User on $Server"
$siteHost = Read-Host "Address people type in the browser (LAN IP or DNS name) [$Server]"
if (-not $siteHost) { $siteHost = $Server }
if ($siteHost -notmatch '^[A-Za-z0-9.\-]+$') { throw "not a host name or IP address: $siteHost" }
$modelUrl = Read-Host 'LLM gateway base URL, e.g. http://10.0.0.5:4000 (blank: set it later in Forge Settings)'
$modelKey = ConvertFrom-Secure (Read-Host -AsSecureString 'LLM gateway API key (hidden; blank: later)')
$provider = Read-Host 'Gateway API style: openai or anthropic [openai]'
if (-not $provider) { $provider = 'openai' }
if ($provider -notmatch '^(openai|anthropic)$') { throw 'API style must be openai or anthropic' }

if ($Bundle) { $dir = Expand-Bundle $Bundle $WorkDir } else { $dir = Get-LatestBundle $Repo $WorkDir }
Write-Step ('bundle ' + (Split-Path -Leaf $dir))
Test-BundleIntegrity $dir ([bool]$AcceptUnsignedTestBundle)
$flag = ''
if ($AcceptUnsignedTestBundle) { $flag = '--accept-test-bundle ' }
$remote = Copy-BundleToServer $Server $User $KeyFile $dir

Write-Step "installing on $Server (first start of Nextcloud and ONLYOFFICE takes several minutes)"
# Line 1 is for sudo -S; the script ignores everything before its marker line.
$lines = @((ConvertFrom-Secure $sudo), 'FORGE-OFFICE-INPUT', "HOST=$siteHost", "MODEL_BASE_URL=$modelUrl",
    "MODEL_API_KEY=$modelKey", "MODEL_PROVIDER=$provider", 'END')
$stdin = ($lines -join "`n") + "`n"
$code = Invoke-Remote $Server $User $KeyFile "sudo -k -S -p '' bash '$remote/forge-office.sh' install $flag'$remote'" $stdin
$stdin = $null; $lines = $null; $modelKey = $null
if ($code -ne 0) {
    Write-Host ''
    Write-Host "Install FAILED (exit $code). The output above says why. Status: ssh $User@$Server sudo forge-office status"
    exit $code
}
Write-Host ''
$null = Invoke-Remote $Server $User $KeyFile "rm -rf '$remote'" ''
Write-Host 'Done. The addresses are printed above; read the passwords on the server from the files named there.'
Write-Host "Next: trust the certificate on each PC (README.md, 'Trust the certificate'), then open https://$siteHost/"
