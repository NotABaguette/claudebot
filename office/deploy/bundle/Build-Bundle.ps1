<#
.SYNOPSIS
  Build the Forge Office offline bundle forge-office-<version>/ (PLAN.md R4.6, U1).

.DESCRIPTION
  Builds the images from the lock files (server/package-lock.json with npm ci, office/desk/uv.lock with
  uv sync --frozen), pulls and retags postgres and caddy under local names, saves every image with docker save,
  cuts each tar into parts (256 MB by default) with a SHA-256 for every part, adds compose.yaml (with the version
  written in), caddy/Caddyfile, bin/ (U2's forge-office-update when it exists, and the verifier), docker/ (Docker
  Engine and Compose plugin packages for Ubuntu 24.04 amd64, optional), RUNBOOK.md and CHANGELOG.md, writes
  manifest.json and signs it with ssh-keygen -Y sign (namespace forge-office-bundle).

  Signing: with -SigningKey and -Release the manifest says signing.status=release. Without a key an ephemeral
  key is generated, the manifest says unsigned-test, and the matching allowed-signers file is written NEXT TO the
  bundle folder (never inside it). A test bundle is never presented as release-signed.

  Runs on Windows PowerShell 5.1 and PowerShell 7 (Windows with Docker Desktop, or pwsh on Linux CI). Needs
  docker (with BuildKit), ssh-keygen and, for the change log, git.

.EXAMPLE
  pwsh office/deploy/bundle/Build-Bundle.ps1 -OutDir /mnt/bundle
.EXAMPLE
  .\office\deploy\bundle\Build-Bundle.ps1 -SigningKey C:\keys\forge-office-release -Release -OutDir D:\bundles
#>
[CmdletBinding()]
param(
    [string]$Version,
    [string]$OutDir,
    [string]$SigningKey,
    [switch]$Release,
    [string]$Principal,
    [switch]$SkipDockerDebs,
    [string]$DockerDebDir,
    [switch]$SkipBuild,
    [int]$PartSizeMB = 256,
    [string]$PostgresImage = 'postgres:16-bookworm',
    [string]$CaddyImage = 'caddy:2.10-alpine',
    [string]$UpdateFromMin = '0.1.0',
    [string]$Commit
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$Namespace = 'forge-office-bundle'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$DeployDir = Join-Path $RepoRoot 'office/deploy'
$Utf8NoBom = New-Object System.Text.UTF8Encoding $false

function Write-Step([string]$Message) { Write-Host ('==> ' + $Message) }

function ConvertTo-QuotedArg([string]$Arg) {
    if ($Arg -eq '') { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    return '"' + ($Arg -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

# Runs a program with exact arguments (empty strings included) on 5.1 and 7, returns stdout; throws on failure.
function Invoke-Tool {
    param([string]$File, [string[]]$ArgList, [switch]$AllowFailure)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $File
    $psi.Arguments = (($ArgList | ForEach-Object { ConvertTo-QuotedArg $_ }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    $out = $p.StandardOutput.ReadToEndAsync()
    $err = $p.StandardError.ReadToEndAsync()
    $p.WaitForExit()
    if ($p.ExitCode -ne 0 -and -not $AllowFailure) {
        throw ("{0} {1} failed ({2}): {3}" -f $File, $psi.Arguments, $p.ExitCode, $err.Result.Trim())
    }
    return $out.Result
}

# Streams output (long builds); throws on a non-zero exit.
function Invoke-Native {
    param([string]$File, [string[]]$ArgList)
    & $File @ArgList
    if ($LASTEXITCODE -ne 0) { throw ("{0} {1} failed ({2})" -f $File, ($ArgList -join ' '), $LASTEXITCODE) }
}

function Get-HexString([byte[]]$Bytes) {
    return ([System.BitConverter]::ToString($Bytes) -replace '-', '').ToLowerInvariant()
}

function Get-Sha256([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

function Write-Utf8([string]$Path, [string]$Text) {
    [System.IO.File]::WriteAllText($Path, $Text, $Utf8NoBom)
}

# Copies $Source into parts <DestPrefix>.partNNN of at most $PartBytes; one pass, hashing each part and the whole.
function Split-FileWithHash {
    param([string]$Source, [string]$DestPrefix, [long]$PartBytes)
    $whole = [System.Security.Cryptography.SHA256]::Create()
    $buffer = New-Object byte[] (4MB)
    $parts = @()
    $index = 0
    $total = 0L
    $in = [System.IO.File]::OpenRead($Source)
    try {
        while ($true) {
            $partPath = '{0}.part{1:D3}' -f $DestPrefix, $index
            $partHash = [System.Security.Cryptography.SHA256]::Create()
            $written = 0L
            $out = [System.IO.File]::Create($partPath)
            try {
                while ($written -lt $PartBytes) {
                    $want = [int][Math]::Min([long]$buffer.Length, $PartBytes - $written)
                    $n = $in.Read($buffer, 0, $want)
                    if ($n -le 0) { break }
                    $out.Write($buffer, 0, $n)
                    [void]$partHash.TransformBlock($buffer, 0, $n, $null, 0)
                    [void]$whole.TransformBlock($buffer, 0, $n, $null, 0)
                    $written += $n
                }
            } finally { $out.Dispose() }
            [void]$partHash.TransformFinalBlock((New-Object byte[] 0), 0, 0)
            if ($written -eq 0 -and $index -gt 0) { Remove-Item -LiteralPath $partPath; break }
            $parts += New-Object psobject -Property @{ Path = $partPath; Size = $written; Sha256 = (Get-HexString $partHash.Hash) }
            $total += $written
            $index++
            if ($written -lt $PartBytes) { break }
        }
    } finally { $in.Dispose() }
    [void]$whole.TransformFinalBlock((New-Object byte[] 0), 0, 0)
    return New-Object psobject -Property @{ Parts = $parts; Size = $total; Sha256 = (Get-HexString $whole.Hash) }
}

# The single Alembic head: the revision no other revision names as its down_revision.
function Get-AlembicHead([string]$VersionsDir) {
    $revs = @{}
    $downs = @{}
    foreach ($f in Get-ChildItem -LiteralPath $VersionsDir -Filter '*.py') {
        $text = [System.IO.File]::ReadAllText($f.FullName)
        $m = [regex]::Match($text, '(?m)^revision\s*(?::[^=]*)?=\s*["'']([^"'']+)["'']')
        if (-not $m.Success) { continue }
        $revs[$m.Groups[1].Value] = $true
        $d = [regex]::Match($text, '(?m)^down_revision\s*(?::[^=]*)?=\s*["'']([^"'']+)["'']')
        if ($d.Success) { $downs[$d.Groups[1].Value] = $true }
    }
    $heads = @($revs.Keys | Where-Object { -not $downs.ContainsKey($_) })
    if ($heads.Count -ne 1) { throw ('expected one Alembic head, found: ' + ($heads -join ', ')) }
    return $heads[0]
}

function Compare-DebVersion([string]$A, [string]$B) {
    $na = @([regex]::Matches($A, '\d+') | ForEach-Object { [long]$_.Value })
    $nb = @([regex]::Matches($B, '\d+') | ForEach-Object { [long]$_.Value })
    $n = [Math]::Max($na.Count, $nb.Count)
    for ($i = 0; $i -lt $n; $i++) {
        $x = 0L; $y = 0L
        if ($i -lt $na.Count) { $x = $na[$i] }
        if ($i -lt $nb.Count) { $y = $nb[$i] }
        if ($x -ne $y) { if ($x -lt $y) { return -1 } else { return 1 } }
    }
    return 0
}

# Newest docker-ce, docker-ce-cli, containerd.io, docker-buildx-plugin, docker-compose-plugin for Ubuntu 24.04
# amd64 from Docker's apt repository, each checked against the SHA-256 in the repository's Packages index.
function Get-DockerDeb([string]$Dest) {
    $base = 'https://download.docker.com/linux/ubuntu'
    $wanted = @('containerd.io', 'docker-ce', 'docker-ce-cli', 'docker-buildx-plugin', 'docker-compose-plugin')
    $index = (Invoke-WebRequest -UseBasicParsing -Uri "$base/dists/noble/stable/binary-amd64/Packages").Content
    if ($index -is [byte[]]) { $index = [System.Text.Encoding]::UTF8.GetString($index) }
    $best = @{}
    foreach ($stanza in ($index -split "`n`n")) {
        $fields = @{}
        foreach ($line in ($stanza -split "`n")) {
            $m = [regex]::Match($line, '^([A-Za-z0-9-]+):\s*(.*)$')
            if ($m.Success) { $fields[$m.Groups[1].Value] = $m.Groups[2].Value.Trim() }
        }
        if (-not $fields.ContainsKey('Package')) { continue }
        $name = $fields['Package']
        if ($wanted -notcontains $name) { continue }
        if (-not $best.ContainsKey($name) -or (Compare-DebVersion $fields['Version'] $best[$name]['Version']) -gt 0) {
            $best[$name] = $fields
        }
    }
    $out = @()
    foreach ($name in $wanted) {
        if (-not $best.ContainsKey($name)) { throw "Docker package $name not found in the repository index" }
        $f = $best[$name]
        $file = Join-Path $Dest ([System.IO.Path]::GetFileName($f['Filename']))
        Invoke-WebRequest -UseBasicParsing -Uri ("$base/" + $f['Filename']) -OutFile $file
        if ((Get-Sha256 $file) -ne $f['SHA256'].ToLowerInvariant()) { throw "checksum mismatch for $file" }
        $out += New-Object psobject -Property @{ Package = $name; Version = $f['Version']; FileName = [System.IO.Path]::GetFileName($file) }
    }
    return $out
}

# ------------------------------------------------------------------------------------------------------------

if (-not $Version) { $Version = ([System.IO.File]::ReadAllText((Join-Path $RepoRoot 'office/VERSION'))).Trim() }
if ($Version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$') { throw "bad version: $Version" }
if (-not $OutDir) { $OutDir = Join-Path $RepoRoot 'dist/office-bundle' }
if (-not $Commit) { $Commit = (Invoke-Tool 'git' @('-C', $RepoRoot, 'rev-parse', 'HEAD')).Trim() }
if ($Release -and -not $SigningKey) { throw '-Release needs -SigningKey (the release key)' }
if (-not $Principal) { if ($Release) { $Principal = 'forge-office-release' } else { $Principal = 'forge-office-test' } }

$null = New-Item -ItemType Directory -Force -Path $OutDir
$OutDir = (Resolve-Path $OutDir).Path
$BundleName = 'forge-office-' + $Version
$Bundle = Join-Path $OutDir $BundleName
if (Test-Path -LiteralPath $Bundle) { Remove-Item -LiteralPath $Bundle -Recurse -Force }
foreach ($d in @('images', 'bin', 'caddy')) { $null = New-Item -ItemType Directory -Force -Path (Join-Path $Bundle $d) }
$PartBytes = [long]$PartSizeMB * 1MB

# ---- images
$support = Join-Path $DeployDir 'images/support'
$images = @(
    @{ Name = 'forge-office-postgres'; Ref = "forge-office-postgres:$Version"; Source = $PostgresImage },
    @{ Name = 'forge-office-caddy'; Ref = "forge-office-caddy:$Version"; Source = $CaddyImage },
    @{ Name = 'forge-server'; Ref = "forge-server:$Version"; Dockerfile = 'office/deploy/images/forge-server.Dockerfile'; Context = 'server' },
    @{ Name = 'forge-office-desk'; Ref = "forge-office-desk:$Version"; Dockerfile = 'office/deploy/images/desk.Dockerfile'; Context = 'office/desk' },
    @{ Name = 'forge-workspace'; Ref = "forge-workspace:$Version"; Dockerfile = 'server/deploy/workspace.Dockerfile'; Context = 'server/deploy' }
)
foreach ($img in $images) {
    if ($img.ContainsKey('Source')) {
        Write-Step ('pull ' + $img.Source + ' as ' + $img.Ref)
        Invoke-Native 'docker' @('pull', '--platform', 'linux/amd64', $img.Source)
        Invoke-Native 'docker' @('tag', $img.Source, $img.Ref)
        $digest = (Invoke-Tool 'docker' @('image', 'inspect', '--format', '{{index .RepoDigests 0}}', $img.Source)).Trim()
        $img.SourceDigest = $digest
    } elseif (-not $SkipBuild) {
        Write-Step ('build ' + $img.Ref)
        Invoke-Native 'docker' @('build', '--platform', 'linux/amd64', '-f', (Join-Path $RepoRoot $img.Dockerfile),
            '--build-context', ('support=' + $support), '-t', $img.Ref, (Join-Path $RepoRoot $img.Context))
    }
}

$imageEntries = @()
$fileEntries = @()
$imagesBytes = 0L
foreach ($img in $images) {
    Write-Step ('save ' + $img.Ref)
    $id = (Invoke-Tool 'docker' @('image', 'inspect', '--format', '{{.Id}}', $img.Ref)).Trim()
    $tmpTar = Join-Path $OutDir ($img.Name + '.tar.tmp')
    Invoke-Native 'docker' @('save', '-o', $tmpTar, $img.Ref)
    $split = Split-FileWithHash -Source $tmpTar -DestPrefix (Join-Path $Bundle ('images/' + $img.Name + '.tar')) -PartBytes $PartBytes
    Remove-Item -LiteralPath $tmpTar
    $partPaths = @()
    foreach ($p in $split.Parts) {
        $rel = 'images/' + [System.IO.Path]::GetFileName($p.Path)
        $partPaths += $rel
    }
    $entry = [ordered]@{ name = $img.Name; ref = $img.Ref; id = $id }
    if ($img.ContainsKey('SourceDigest')) { $entry.source = $img.SourceDigest }
    $entry.size = $split.Size
    $entry.sha256 = $split.Sha256
    $entry.parts = $partPaths
    $imageEntries += $entry
    $imagesBytes += $split.Size
}

# ---- compose, Caddyfile, bin, docs
Write-Step 'compose.yaml, Caddyfile, bin, runbook, change log'
$compose = [System.IO.File]::ReadAllText((Join-Path $DeployDir 'compose.yaml'))
$compose = [regex]::Replace($compose, '\$\{FORGE_OFFICE_VERSION(:[?-][^}]*)?\}', $Version)
if ($compose -match 'FORGE_OFFICE_VERSION') { throw 'compose.yaml still mentions FORGE_OFFICE_VERSION after rendering' }
Write-Utf8 (Join-Path $Bundle 'compose.yaml') $compose
Copy-Item -LiteralPath (Join-Path $DeployDir 'caddy/Caddyfile') -Destination (Join-Path $Bundle 'caddy/Caddyfile')
Copy-Item -LiteralPath (Join-Path $DeployDir 'bundle/verify_bundle.py') -Destination (Join-Path $Bundle 'bin/verify_bundle.py')
Copy-Item -LiteralPath (Join-Path $DeployDir 'bundle/manifest.schema.json') -Destination (Join-Path $Bundle 'bin/manifest.schema.json')
$updater = Join-Path $DeployDir 'server/forge-office-update'
if (Test-Path -LiteralPath $updater) {
    Copy-Item -LiteralPath $updater -Destination (Join-Path $Bundle 'bin/forge-office-update')
    $selfcheck = Join-Path $DeployDir 'server/selfcheck.py'
    if (Test-Path -LiteralPath $selfcheck) { Copy-Item -LiteralPath $selfcheck -Destination (Join-Path $Bundle 'bin/selfcheck.py') }
} else {
    Write-Utf8 (Join-Path $Bundle 'bin/README.txt') "forge-office-update (U2) is not built yet: this bundle cannot install itself.`nLoad the images and start compose.yaml by hand (RUNBOOK.md, 'Manual start').`n"
}
$runbook = [System.IO.File]::ReadAllText((Join-Path $DeployDir 'RUNBOOK.md'))
Write-Utf8 (Join-Path $Bundle 'RUNBOOK.md') ($runbook.Replace('{{VERSION}}', $Version).Replace('{{COMMIT}}', $Commit))
$log = Invoke-Tool 'git' @('-C', $RepoRoot, 'log', '--no-merges', '-n', '60', '--pretty=format:- %h %s', '--', 'office', 'server') -AllowFailure
if (-not $log.Trim()) { $log = '- (no git history available)' }
Write-Utf8 (Join-Path $Bundle 'CHANGELOG.md') ("# Forge Office $Version`n`nBuilt from commit $Commit. Recent changes to office/ and server/:`n`n" + $log.Trim() + "`n")

# ---- Docker packages for a first install
$dockerPackages = $null
if (-not $SkipDockerDebs) {
    $dockerDir = Join-Path $Bundle 'docker'
    $null = New-Item -ItemType Directory -Force -Path $dockerDir
    if ($DockerDebDir) {
        Write-Step ('Docker packages from ' + $DockerDebDir)
        $dockerPackages = @()
        foreach ($deb in Get-ChildItem -LiteralPath $DockerDebDir -Filter '*.deb') {
            Copy-Item -LiteralPath $deb.FullName -Destination $dockerDir
            $parts = $deb.BaseName -split '_'
            $dockerPackages += New-Object psobject -Property @{ Package = $parts[0]; Version = $parts[1]; FileName = $deb.Name }
        }
    } else {
        Write-Step 'Docker packages from download.docker.com (Ubuntu 24.04 amd64)'
        $dockerPackages = Get-DockerDeb $dockerDir
    }
}

# ---- versions inside the images (informational)
$components = [ordered]@{}
$versions = Invoke-Tool 'docker' @('run', '--rm', '--network', 'none', '--entrypoint', 'cat', "forge-office-desk:$Version", '/opt/forge-office/versions') -AllowFailure
foreach ($line in ($versions -split "`n")) {
    $m = [regex]::Match($line.Trim(), '^([A-Za-z0-9._-]+)=(.+)$')
    if ($m.Success) { $components[$m.Groups[1].Value] = $m.Groups[2].Value }
}
$node = (Invoke-Tool 'docker' @('run', '--rm', '--network', 'none', '--entrypoint', 'node', "forge-server:$Version", '--version') -AllowFailure).Trim()
if ($node) { $components['node'] = $node }

# ---- file list
foreach ($f in (Get-ChildItem -LiteralPath $Bundle -Recurse -File)) {
    $rel = $f.FullName.Substring($Bundle.Length + 1).Replace('\', '/')
    $fileEntries += [ordered]@{ path = $rel; size = $f.Length; sha256 = (Get-Sha256 $f.FullName) }
}
# Ordinal order by path, the same as Python's sorted() (Sort-Object is culture-aware).
$paths = [string[]]($fileEntries | ForEach-Object { $_.path })
[System.Array]::Sort($paths, [System.StringComparer]::Ordinal)
$byPath = @{}
foreach ($e in $fileEntries) { $byPath[$e.path] = $e }
$fileEntries = @($paths | ForEach-Object { $byPath[$_] })
$bundleBytes = 0L
foreach ($e in $fileEntries) { $bundleBytes += [long]$e.size }

# ---- signing key
$tempKeyDir = $null
if (-not $SigningKey) {
    Write-Step 'no signing key given: ephemeral key, bundle marked unsigned-test'
    $tempKeyDir = Join-Path $OutDir ('.signing-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $tempKeyDir
    $SigningKey = Join-Path $tempKeyDir 'forge-office-test'
    $null = Invoke-Tool 'ssh-keygen' @('-q', '-t', 'ed25519', '-N', '', '-C', 'forge-office-test (ephemeral, not a release key)', '-f', $SigningKey)
}
$status = 'unsigned-test'
if ($Release) { $status = 'release' }
$fingerprintLine = (Invoke-Tool 'ssh-keygen' @('-l', '-E', 'sha256', '-f', $SigningKey)).Trim()
$fingerprint = ($fingerprintLine -split '\s+')[1]
$pubKey = (Invoke-Tool 'ssh-keygen' @('-y', '-f', $SigningKey)).Trim()

# ---- manifest
$manifest = [ordered]@{
    schema      = 'forge-office-bundle/1'
    version     = $Version
    commit      = $Commit
    built_at    = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    target      = [ordered]@{ os = 'ubuntu-24.04'; arch = 'amd64' }
    signing     = [ordered]@{ status = $status; namespace = $Namespace; principal = $Principal; key_fingerprint = $fingerprint }
    images      = $imageEntries
    files       = $fileEntries
    migrations  = [ordered]@{
        alembic_head = (Get-AlembicHead (Join-Path $RepoRoot 'office/desk/migrations/versions'))
        forge_head   = ([System.IO.Path]::GetFileNameWithoutExtension((Get-ChildItem -LiteralPath (Join-Path $RepoRoot 'server/migrations') -Filter '*.sql' | Sort-Object Name | Select-Object -Last 1).Name))
    }
    disk        = [ordered]@{ bundle_bytes = $bundleBytes; images_bytes = $imagesBytes; required_bytes = ($bundleBytes + 2 * $imagesBytes + 2GB) }
    update_from = [ordered]@{ min_version = $UpdateFromMin }
    components  = $components
}
if ($null -ne $dockerPackages) {
    $manifest.docker_packages = @($dockerPackages | ForEach-Object { [ordered]@{ package = $_.Package; version = $_.Version; file = ('docker/' + $_.FileName) } })
}
$manifestPath = Join-Path $Bundle 'manifest.json'
Write-Utf8 $manifestPath (($manifest | ConvertTo-Json -Depth 12) + "`n")

Write-Step ('sign manifest.json (' + $status + ', ' + $fingerprint + ')')
$null = Invoke-Tool 'ssh-keygen' @('-Y', 'sign', '-f', $SigningKey, '-n', $Namespace, $manifestPath)
$allowed = Join-Path $OutDir ($BundleName + '.allowed_signers')
Write-Utf8 $allowed ($Principal + ' namespaces="' + $Namespace + '" ' + $pubKey + "`n")
if ($tempKeyDir) { Remove-Item -LiteralPath $tempKeyDir -Recurse -Force }

Write-Step ('done: ' + $Bundle)
Write-Host ('    {0} files, {1:N0} MB; images {2:N0} MB; signing {3}' -f $fileEntries.Count, ($bundleBytes / 1MB), ($imagesBytes / 1MB), $status)
Write-Host ('    allowed signers for this key: ' + $allowed + ' (outside the bundle)')
