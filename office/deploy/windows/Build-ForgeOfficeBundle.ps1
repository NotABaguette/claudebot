<#
.SYNOPSIS
  Build the Forge Office offline bundle on this Windows PC (instead of downloading the CI artifact).

.DESCRIPTION
  Checks the prerequisites, then runs office/deploy/bundle/Build-Bundle.ps1 from this repository. The result is a
  folder you pass to Install-ForgeOffice.ps1 or Update-ForgeOffice.ps1 with -Bundle. Bundles built here are test
  builds (not release-signed): install them with -AcceptUnsignedTestBundle.

  Needs:
    - Docker Desktop, running, with Linux containers (the default)
    - Git for Windows, and this repository cloned (git clone ...; the .gitattributes keeps LF line endings)
    - about 40 GB free on the output drive, and internet access (images, Docker packages, Nextcloud apps)

  It downloads several GB of container images, so the first build takes a while; later builds reuse
  Docker's cache.

.EXAMPLE
  .\Build-ForgeOfficeBundle.ps1
  .\Install-ForgeOffice.ps1 -Server 192.168.1.20 -User admin -KeyFile $HOME\.ssh\id_ed25519 -Bundle <printed path> -AcceptUnsignedTestBundle

.EXAMPLE
  .\Build-ForgeOfficeBundle.ps1 -OutDir D:\bundles -Pull
#>
[CmdletBinding()]
param(
    # Where the bundle folder is written.
    [string]$OutDir = (Join-Path $env:USERPROFILE 'ForgeOffice\bundles'),
    # Bundle version. Default: office/VERSION plus -local.<timestamp>, so every build is a new release on the server.
    [string]$Version,
    # Run "git pull" in the repository first, to build the newest code.
    [switch]$Pull,
    # Leave out the Docker Engine packages (only when the server already has Docker installed).
    [switch]$SkipDockerDebs
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Write-Step([string]$Message) { Write-Host ('==> ' + $Message) }

function Test-Command([string]$Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$builder = Join-Path $RepoRoot 'office\deploy\bundle\Build-Bundle.ps1'
if (-not (Test-Path -LiteralPath $builder)) {
    throw "Build-Bundle.ps1 not found. Run this script from a clone of the repository (office\deploy\windows), not from a bundle."
}

# ---- prerequisites
Write-Step 'checking prerequisites'
foreach ($tool in @('git', 'docker', 'tar')) {
    if (-not (Test-Command $tool)) { throw "$tool was not found on PATH. Install it (see the help of this script) and open a new PowerShell." }
}
$osType = (& docker info --format '{{.OSType}}' 2>$null)
if ($LASTEXITCODE -ne 0) { throw 'Docker is not running. Start Docker Desktop, wait until it says "Engine running", and try again.' }
if ("$osType".Trim() -ne 'linux') { throw 'Docker Desktop is set to Windows containers. Right-click its tray icon and choose "Switch to Linux containers".' }
& docker buildx version *> $null
if ($LASTEXITCODE -ne 0) { throw 'docker buildx is missing. Update Docker Desktop.' }
if (-not (Test-Command 'ssh-keygen')) { Write-Warning 'ssh-keygen not found: the bundle gets no test signature (it still installs with -AcceptUnsignedTestBundle).' }

$null = New-Item -ItemType Directory -Force -Path $OutDir
$OutDir = (Resolve-Path $OutDir).Path
$drive = Get-PSDrive -Name ($OutDir.Substring(0, 1)) -ErrorAction SilentlyContinue
if ($drive -and $drive.Free -lt 40GB) {
    Write-Warning ('only {0:N0} GB free on {1}: the build needs about 40 GB (bundle plus temporary files). Docker Desktop''s own disk needs room too.' -f ($drive.Free / 1GB), $drive.Root)
}

# ---- source
if ($Pull) {
    Write-Step 'git pull'
    & git -C $RepoRoot pull --ff-only
    if ($LASTEXITCODE -ne 0) { throw 'git pull failed' }
}
$autocrlf = (& git -C $RepoRoot config --get core.autocrlf)
if ("$autocrlf".Trim() -eq 'true') {
    Write-Step 'note: core.autocrlf is true; .gitattributes keeps LF anyway, and Build-Bundle.ps1 checks the Linux files'
}
$commit = (& git -C $RepoRoot rev-parse --short HEAD).Trim()
if (-not $Version) {
    $base = ([System.IO.File]::ReadAllText((Join-Path $RepoRoot 'office\VERSION'))).Trim()
    $Version = '{0}-local.{1}' -f $base, (Get-Date -Format 'yyyyMMddHHmm')
}
Write-Step "building Forge Office $Version from commit $commit into $OutDir"

# ---- build
$started = Get-Date
$buildArgs = @{ Version = $Version; OutDir = $OutDir }
if ($SkipDockerDebs) { $buildArgs.SkipDockerDebs = $true }
& $builder @buildArgs

$bundle = Join-Path $OutDir ('forge-office-' + $Version)
if (-not (Test-Path -LiteralPath (Join-Path $bundle 'SHA256SUMS'))) { throw "the build did not produce $bundle" }
$minutes = [int]((Get-Date) - $started).TotalMinutes

Write-Host ''
Write-Host "Bundle ready after $minutes min: $bundle"
Write-Host ''
Write-Host 'Install it (from this folder):'
Write-Host ("  .\Install-ForgeOffice.ps1 -Server <server-ip> -User <ssh-user> -KeyFile `$HOME\.ssh\id_ed25519 -Bundle `"{0}`" -AcceptUnsignedTestBundle" -f $bundle)
Write-Host 'Or update an existing install:'
Write-Host ("  .\Update-ForgeOffice.ps1 -Server <server-ip> -User <ssh-user> -KeyFile `$HOME\.ssh\id_ed25519 -Bundle `"{0}`" -AcceptUnsignedTestBundle" -f $bundle)
