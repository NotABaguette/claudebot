<#
.SYNOPSIS
  Build the Forge Office offline bundle folder forge-office-<version>/.

.DESCRIPTION
  Builds forge-server, forge-workspace and the Desk (Office tools) from this repository, pulls Caddy, PostgreSQL, Redis, Nextcloud and
  ONLYOFFICE Docs pinned by digest, retags every image as forge-office-<name>:<version>, saves each one with
  docker save (gzip), and adds:
    compose.yaml (version written in), caddy/Caddyfile + Caddyfile.coedit, forge-office.sh, README.md, windows/*.ps1,
    debs/      Docker Engine + Compose plugin for Ubuntu 24.04 amd64 (install works without internet),
    apps/      the ONLYOFFICE connector and External sites apps matching the bundled Nextcloud (app store),
    onlyoffice-plugins/forge-ai   when office/onlyoffice-plugin/forge-ai exists,
    VERSION, manifest.json, SHA256SUMS (every file), SHA256SUMS.sig + SIGNING.

  Signing: this script signs SHA256SUMS with an ephemeral key only, and SIGNING says "unsigned-test". The release
  signature is made by a separate CI job for v* tags (environment "release"), which replaces SHA256SUMS.sig and
  SIGNING; both are outside SHA256SUMS on purpose. The test allowed-signers file is written next to the bundle
  folder, never inside it.

  Runs on Windows PowerShell 5.1 and PowerShell 7 (CI uses pwsh on Ubuntu). Needs docker, ssh-keygen, git.
  On a Mac (or any Linux/macOS shell) use build-bundle.sh next to this file: the same bundle, the same pins.

.EXAMPLE
  pwsh office/deploy/bundle/Build-Bundle.ps1 -OutDir /mnt/bundle
#>
[CmdletBinding()]
param(
    [string]$Version,
    [string]$OutDir,
    [string]$Commit,
    [switch]$SkipDockerDebs,
    [switch]$SkipBuild,
    [string]$CaddyImage = 'caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0',
    [string]$PostgresImage = 'postgres:17.12-bookworm@sha256:1eff563f6c868b9b433566e9f3cf6e5c79fbd3b95bf70ec7277d376cdbfc50d7',
    [string]$RedisImage = 'redis:7.4.12-bookworm@sha256:6b645a37f49b0546582468706b32e71a8b7fbb5ba4583d0f9e27a8004716b738',
    [string]$NextcloudImage = 'nextcloud:35.0.4-apache@sha256:44580008a8e335bcaff0d0c4342e011389576b84c8593d01c1f335c158520447',
    [string]$OnlyofficeImage = 'onlyoffice/documentserver:9.4.0@sha256:e3da62a847b9a5d51a11f73cfea1d9c13c3be3809614490d4edddcf01dcf919b'
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
# Windows PowerShell 5.1 may still default to TLS 1.0/1.1, which GitHub, Docker and the app store refuse.
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { Write-Verbose 'TLS 1.2 could not be enabled; continuing with the defaults' }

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
    param([string]$File, [string[]]$ArgList)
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
    if ($p.ExitCode -ne 0) { throw ("{0} {1} failed ({2}): {3}" -f $File, $psi.Arguments, $p.ExitCode, $err.Result.Trim()) }
    return $out.Result
}

# Streams output (long builds); throws on a non-zero exit.
function Invoke-Native {
    param([string]$File, [string[]]$ArgList)
    & $File @ArgList
    if ($LASTEXITCODE -ne 0) { throw ("{0} {1} failed ({2})" -f $File, ($ArgList -join ' '), $LASTEXITCODE) }
}

function Get-Sha256([string]$Path) { return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant() }

function Write-Utf8([string]$Path, [string]$Text) { [System.IO.File]::WriteAllText($Path, $Text, $Utf8NoBom) }

function Initialize-Folder([string]$Path) { $null = New-Item -ItemType Directory -Force -Path $Path }

# docker save, then gzip with .NET (no gzip binary needed on Windows); docker load reads .tar.gz directly.
function Save-Image([string]$Ref, [string]$Dest) {
    $tar = $Dest + '.tmp.tar'
    Invoke-Native 'docker' @('save', '-o', $tar, $Ref)
    $in = [System.IO.File]::OpenRead($tar)
    try {
        $out = [System.IO.File]::Create($Dest)
        try {
            $gz = New-Object System.IO.Compression.GZipStream($out, [System.IO.Compression.CompressionLevel]::Fastest)
            try { $in.CopyTo($gz, 4MB) } finally { $gz.Dispose() }
        } finally { $out.Dispose() }
    } finally { $in.Dispose() }
    Remove-Item -LiteralPath $tar -Force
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
        $out += [ordered]@{ package = $name; version = $f['Version']; file = 'debs/' + [System.IO.Path]::GetFileName($file) }
    }
    return $out
}

# The release of a Nextcloud app that the app store lists as compatible with this Nextcloud version, saved as
# apps/<id>.tar.gz (installed offline by forge-office.sh).
function Get-NextcloudApp([object[]]$Apps, [string]$Id, [string]$Dest) {
    # Unroll explicitly: @(Invoke-RestMethod ...) can hold the whole JSON array as ONE element, and then
    # Where-Object matches it (its .id is every id) and the first app's release is taken for every $Id.
    $app = $null
    foreach ($a in $Apps) { foreach ($x in @($a)) { if ([string]$x.id -eq $Id) { $app = $x; break } }; if ($app) { break } }
    if (-not $app -or @($app.releases).Count -eq 0) { throw "no release of the Nextcloud app $Id for this Nextcloud" }
    $rel = @($app.releases)[0]
    $out = Join-Path $Dest "$Id.tar.gz"
    Invoke-WebRequest -UseBasicParsing -Uri $rel.download -OutFile $out
    # The archive must hold this app, not another one.
    $listing = & tar -tzf $out 2>$null
    if (-not ($listing | Where-Object { $_ -match "^(\./)?$([regex]::Escape($Id))/appinfo/info\.xml$" })) { throw "downloaded archive for $Id does not contain $Id/appinfo/info.xml" }
    return [ordered]@{ version = $rel.version; source = $rel.download; file = "apps/$Id.tar.gz" }
}

# ------------------------------------------------------------------------------------------------------------

if (-not $Version) { $Version = ([System.IO.File]::ReadAllText((Join-Path $RepoRoot 'office/VERSION'))).Trim() }
if ($Version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$') { throw "bad version: $Version" }
if (-not $OutDir) { $OutDir = Join-Path $RepoRoot 'dist/office-bundle' }
if (-not $Commit) { $Commit = (Invoke-Tool 'git' @('-C', $RepoRoot, 'rev-parse', 'HEAD')).Trim() }

# Files that run on Linux must have LF line endings. A Windows checkout made before .gitattributes existed, or
# with an editor that rewrote them, has CRLF, and bash on the server then fails with "$'\r': command not found".
$lfOnly = @(Get-ChildItem -LiteralPath (Join-Path $RepoRoot 'office/deploy'), (Join-Path $RepoRoot 'server/deploy') -Recurse -File |
    Where-Object { $_.Name -match '\.(sh|ya?ml|mjs|json|conf)$|^Caddyfile|Dockerfile' })
$lfOnly += Get-Item -LiteralPath (Join-Path $RepoRoot 'office/VERSION')
$crlf = @($lfOnly | Where-Object { ([System.IO.File]::ReadAllBytes($_.FullName)) -contains 13 } | ForEach-Object { $_.FullName.Substring($RepoRoot.Length + 1) })
if ($crlf.Count -gt 0) {
    throw ("These files have Windows (CRLF) line endings and would break on the Linux server:`n  " + ($crlf -join "`n  ") +
        "`nFix: in the repository run   git config core.autocrlf false; git rm -r --cached -q .; git reset --hard   (or clone again).")
}

Initialize-Folder $OutDir
$OutDir = (Resolve-Path $OutDir).Path
$BundleName = 'forge-office-' + $Version
$Bundle = Join-Path $OutDir $BundleName
if (Test-Path -LiteralPath $Bundle) { Remove-Item -LiteralPath $Bundle -Recurse -Force }
foreach ($d in @('images', 'caddy', 'apps', 'windows')) { Initialize-Folder (Join-Path $Bundle $d) }

# ---- images
$images = @()
if (-not $SkipBuild) {
    Write-Step 'build forge-server'
    Invoke-Native 'docker' @('build', '--platform', 'linux/amd64', '-f', "$DeployDir/images/forge-server.Dockerfile",
        '--build-context', "support=$DeployDir/images/support", '-t', "forge-office-server:$Version", "$RepoRoot/server")
    Write-Step 'build forge-workspace (team machines)'
    Invoke-Native 'docker' @('build', '--platform', 'linux/amd64', '-f', "$RepoRoot/server/deploy/workspace.Dockerfile",
        '-t', "forge-office-workspace:$Version", "$RepoRoot/server/deploy")
    Write-Step 'build forge-desk (Office tools, file index)'
    Invoke-Native 'docker' @('build', '--platform', 'linux/amd64', '-f', "$RepoRoot/office/desk/docker/desk-api.Dockerfile",
        '-t', "forge-office-desk:$Version", "$RepoRoot/office/desk")
}
$images += [ordered]@{ name = 'server'; source = 'built from server/' }
$images += [ordered]@{ name = 'workspace'; source = 'built from server/deploy/workspace.Dockerfile' }
$images += [ordered]@{ name = 'desk'; source = 'built from office/desk/docker/desk-api.Dockerfile' }
$upstream = [ordered]@{ caddy = $CaddyImage; postgres = $PostgresImage; redis = $RedisImage; nextcloud = $NextcloudImage; onlyoffice = $OnlyofficeImage }
foreach ($name in $upstream.Keys) {
    $src = $upstream[$name]
    if ($src -notmatch '@sha256:[0-9a-f]{64}$') { throw "$name image is not pinned by digest: $src" }
    Write-Step "pull $src"
    Invoke-Native 'docker' @('pull', '--platform', 'linux/amd64', $src)
    Invoke-Native 'docker' @('tag', $src, "forge-office-${name}:$Version")
    $images += [ordered]@{ name = $name; source = $src }
}
foreach ($img in $images) {
    $ref = 'forge-office-' + $img.name + ':' + $Version
    $file = 'images/' + $img.name + '.tar.gz'
    Write-Step "save $ref"
    Save-Image $ref (Join-Path $Bundle $file)
    $img['ref'] = $ref
    $img['id'] = (Invoke-Tool 'docker' @('image', 'inspect', '-f', '{{.Id}}', $ref)).Trim()
    $img['file'] = $file
}

# ---- Nextcloud ONLYOFFICE connector, matching the bundled Nextcloud
$ncEnv = Invoke-Tool 'docker' @('image', 'inspect', '-f', '{{range .Config.Env}}{{println .}}{{end}}', "forge-office-nextcloud:$Version")
$ncVersion = ([regex]::Match($ncEnv, '(?m)^NEXTCLOUD_VERSION=(\S+)')).Groups[1].Value
if (-not $ncVersion) { throw 'cannot read NEXTCLOUD_VERSION from the Nextcloud image' }
Write-Step "Nextcloud apps for $ncVersion (ONLYOFFICE connector, External sites)"
$storeApps = @(Invoke-RestMethod -Uri "https://apps.nextcloud.com/api/v1/platform/$ncVersion/apps.json")
$ncApps = [ordered]@{}
foreach ($id in @('onlyoffice', 'external')) { $ncApps[$id] = Get-NextcloudApp $storeApps $id (Join-Path $Bundle 'apps') }

# ---- Docker Engine packages
$debs = @()
if (-not $SkipDockerDebs) {
    Write-Step 'Docker Engine packages (Ubuntu 24.04 amd64)'
    Initialize-Folder (Join-Path $Bundle 'debs')
    $debs = @(Get-DockerDeb (Join-Path $Bundle 'debs'))
}

# ---- Forge AI plugin for ONLYOFFICE (built by its own package; copied when present)
$pluginSrc = Join-Path $RepoRoot 'office/onlyoffice-plugin/forge-ai'
$plugins = @()
if (Test-Path -LiteralPath (Join-Path $pluginSrc 'config.json')) {
    Write-Step 'ONLYOFFICE plugin forge-ai'
    Initialize-Folder (Join-Path $Bundle 'onlyoffice-plugins')
    Copy-Item -LiteralPath $pluginSrc -Destination (Join-Path $Bundle 'onlyoffice-plugins/forge-ai') -Recurse
    # Forge's live-sheet bridge is proxied at /livesheet/ on the editor's own origin (Caddyfile)
    Write-Utf8 (Join-Path $Bundle 'onlyoffice-plugins/forge-ai/settings.js') ("// Written by Build-Bundle.ps1: Forge's live-sheet bridge is at <same origin>/livesheet (Caddy).`nwindow.FORGE_BASE = `"`";`n")
    $plugins += 'forge-ai'
} else {
    Write-Step 'no office/onlyoffice-plugin/forge-ai/config.json: bundle has no Forge AI plugin'
}

# ---- compose, Caddyfile, scripts
$compose = [System.IO.File]::ReadAllText((Join-Path $DeployDir 'compose.yaml'))
if (-not $compose.Contains('__VERSION__')) { throw 'compose.yaml has no __VERSION__ placeholder' }
Write-Utf8 (Join-Path $Bundle 'compose.yaml') ($compose.Replace('__VERSION__', $Version))
Copy-Item -LiteralPath (Join-Path $DeployDir 'caddy/Caddyfile') -Destination (Join-Path $Bundle 'caddy/Caddyfile')
Copy-Item -LiteralPath (Join-Path $DeployDir 'caddy/Caddyfile.coedit') -Destination (Join-Path $Bundle 'caddy/Caddyfile.coedit')
Copy-Item -LiteralPath (Join-Path $DeployDir 'server/forge-office.sh') -Destination (Join-Path $Bundle 'forge-office.sh')
Copy-Item -LiteralPath (Join-Path $DeployDir 'README.md') -Destination (Join-Path $Bundle 'README.md')
Get-ChildItem -LiteralPath (Join-Path $DeployDir 'windows') -Filter '*.ps1' | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $Bundle ('windows/' + $_.Name))
}
Write-Utf8 (Join-Path $Bundle 'VERSION') ($Version + "`n")

# ---- manifest
$manifest = [ordered]@{
    format     = 'forge-office-bundle/2'
    version    = $Version
    commit     = $Commit
    built_at   = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
    target     = [ordered]@{ os = 'ubuntu-24.04'; arch = 'amd64' }
    images     = $images
    components = [ordered]@{ nextcloud = $ncVersion; nextcloud_apps = $ncApps; onlyoffice_plugins = $plugins }
    docker_debs = $debs
}
Write-Utf8 (Join-Path $Bundle 'manifest.json') (($manifest | ConvertTo-Json -Depth 8) + "`n")

# ---- SHA256SUMS over every file (sha256sum -c format), sorted by path
Write-Step 'SHA256SUMS'
$prefix = $Bundle.Length + 1
$exclude = @('SHA256SUMS', 'SHA256SUMS.sig', 'SIGNING')
$rels = @(Get-ChildItem -LiteralPath $Bundle -Recurse -File | ForEach-Object { $_.FullName.Substring($prefix).Replace('\', '/') } |
    Where-Object { $exclude -notcontains $_ })
[Array]::Sort($rels, [StringComparer]::Ordinal)
$sb = New-Object System.Text.StringBuilder
foreach ($r in $rels) { [void]$sb.Append((Get-Sha256 (Join-Path $Bundle $r)) + '  ' + $r + "`n") }
$sums = Join-Path $Bundle 'SHA256SUMS'
Write-Utf8 $sums $sb.ToString()

# ---- ephemeral test signature (release signatures come from the tag-only CI job)
# Best effort: older Windows OpenSSH (before 8.1) has no "ssh-keygen -Y". A test bundle installs without this
# signature anyway (only with --accept-test-bundle / -AcceptUnsignedTestBundle); SHA256SUMS still protects every file.
$keyDir = Join-Path ([System.IO.Path]::GetTempPath()) ('fo-key-' + [guid]::NewGuid().ToString('N'))
Initialize-Folder $keyDir
try {
    $key = Join-Path $keyDir 'forge-office-test'
    $null = Invoke-Tool 'ssh-keygen' @('-q', '-t', 'ed25519', '-N', '', '-C', 'forge-office-test (ephemeral, not a release key)', '-f', $key)
    $null = Invoke-Tool 'ssh-keygen' @('-Y', 'sign', '-f', $key, '-n', $Namespace, $sums)
    $fp = ((Invoke-Tool 'ssh-keygen' @('-l', '-E', 'sha256', '-f', $key)).Trim() -split '\s+')[1]
    $pub = (Invoke-Tool 'ssh-keygen' @('-y', '-f', $key)).Trim()
    Write-Utf8 (Join-Path $Bundle 'SIGNING') ("unsigned-test $fp`n")
    Write-Utf8 (Join-Path $OutDir ($BundleName + '.test_allowed_signers')) ('forge-office-test namespaces="' + $Namespace + '" ' + $pub + "`n")
} catch {
    Write-Warning ("no test signature ({0}); the bundle is still checked file by file against SHA256SUMS" -f $_.Exception.Message)
    $partial = Join-Path $Bundle 'SHA256SUMS.sig'
    if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial -Force }
    Write-Utf8 (Join-Path $Bundle 'SIGNING') "unsigned-test none`n"
} finally {
    Remove-Item -LiteralPath $keyDir -Recurse -Force
}

$size = (Get-ChildItem -LiteralPath $Bundle -Recurse -File | Measure-Object -Property Length -Sum).Sum
Write-Step ('bundle ready: {0} ({1:N0} MB, signing: unsigned-test)' -f $Bundle, ($size / 1MB))
