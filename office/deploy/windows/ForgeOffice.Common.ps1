# Shared by Install-ForgeOffice.ps1 and Update-ForgeOffice.ps1 (dot-sourced). Windows PowerShell 5.1 and 7.
# Uses the OpenSSH client built into Windows (ssh.exe, scp.exe) and, for downloads, the GitHub REST API.

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$script:ArtifactName = 'forge-office-bundle'
# Only artifacts of this workflow, pushed to this repository's main branch or a v* tag, are accepted.
$script:WorkflowPath = '.github/workflows/office-bundle.yml'
$script:MainBranch = 'claude/lucid-davinci-oc9mhf'
# The release signing public key ("ssh-ed25519 AAAA... comment"); the same line as RELEASE_PUBKEY in
# server/forge-office.sh. Empty until the owner creates the key (README.md, "Release signatures").
$script:ReleasePublicKey = ''
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding $false

function Write-Step([string]$Message) { Write-Host ('==> ' + $Message) }

function ConvertTo-QuotedArg([string]$Arg) {
    if ($Arg -eq '') { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    return '"' + ($Arg -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function ConvertFrom-Secure([System.Security.SecureString]$Secure) {
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}

function Get-SshOption([string]$KeyFile) {
    # accept-new: the server's host key is remembered on first use and checked on every later connection.
    return @('-i', $KeyFile, '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ServerAliveInterval=30')
}

# Runs a program with exact arguments; output goes straight to this console. With -StdinText the text is written
# to its standard input as UTF-8 and the stream is closed (that is how the sudo password travels: never on a
# command line, never in a file). Returns the exit code.
function Invoke-Program {
    param([string]$File, [string[]]$ArgList, [string]$StdinText, [byte[]]$StdinBytes)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $File
    $psi.Arguments = (($ArgList | ForEach-Object { ConvertTo-QuotedArg $_ }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $p = [System.Diagnostics.Process]::Start($psi)
    try {
        if ($StdinText) {
            $bytes = $script:Utf8NoBom.GetBytes($StdinText)
            $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
            [Array]::Clear($bytes, 0, $bytes.Length)
        }
        if ($StdinBytes) { $p.StandardInput.BaseStream.Write($StdinBytes, 0, $StdinBytes.Length) }
        $p.StandardInput.Close()
        $p.WaitForExit()
        return $p.ExitCode
    } finally { $p.Dispose() }
}

function Invoke-Remote {
    param([string]$Server, [string]$User, [string]$KeyFile, [string]$Command, [string]$StdinText)
    $sshArgs = (Get-SshOption $KeyFile) + @('-T', "$User@$Server", $Command)
    return Invoke-Program 'ssh' $sshArgs $StdinText
}

function Test-SshTool([string]$KeyFile) {
    foreach ($t in @('ssh', 'scp')) {
        if (-not (Get-Command $t -ErrorAction SilentlyContinue)) {
            throw "$t not found. Install the Windows feature 'OpenSSH Client' (Settings > Apps > Optional features)."
        }
    }
    if (-not (Test-Path -LiteralPath $KeyFile)) { throw "key file not found: $KeyFile" }
}

function Get-GitHubToken {
    if ($env:GITHUB_TOKEN) { return $env:GITHUB_TOKEN }
    if (Get-Command gh -ErrorAction SilentlyContinue) {
        $t = (& gh auth token 2>$null)
        if ($LASTEXITCODE -eq 0 -and $t) { return ([string]$t).Trim() }
    }
    $s = Read-Host -AsSecureString 'GitHub token (read access to Actions; downloads need one even for public repositories)'
    return ConvertFrom-Secure $s
}

# True for a workflow run we trust: the office-bundle workflow, a push, in this repository (not a fork), to the
# main branch or a v* tag.
function Test-TrustedRun([object]$Run, [long]$RepoId) {
    if ([string]$Run.path -ne $script:WorkflowPath) { return $false }
    if ([string]$Run.event -ne 'push') { return $false }
    if ([long]$Run.repository.id -ne $RepoId -or [long]$Run.head_repository.id -ne $RepoId) { return $false }
    $branch = [string]$Run.head_branch
    return ($branch -eq $script:MainBranch -or $branch -like 'v*')
}

# The bundle to install: the artifact of the newest v* release's run when there is one (with the release's
# SHA256SUMS.sig and SIGNING), otherwise the newest artifact of a trusted main-branch run (a test bundle).
# Artifacts are matched by workflow, event, branch and repository id, never by name alone. Returns the folder.
function Get-LatestBundle([string]$Repo, [string]$WorkDir) {
    $token = Get-GitHubToken
    $headers = @{ Authorization = "Bearer $token"; Accept = 'application/vnd.github+json'; 'X-GitHub-Api-Version' = '2022-11-28' }
    $api = "https://api.github.com/repos/$Repo"
    $repoId = [long](Invoke-RestMethod -Headers $headers -Uri $api).id

    $tag = ''
    $release = $null
    $releases = @(Invoke-RestMethod -Headers $headers -Uri "$api/releases?per_page=20")
    foreach ($r in $releases) {
        if (-not $r.draft -and -not $r.prerelease -and ([string]$r.tag_name) -like 'v*') { $release = $r; $tag = [string]$r.tag_name; break }
    }

    Write-Step "looking up $script:ArtifactName artifacts in $Repo"
    $list = Invoke-RestMethod -Headers $headers -Uri "$api/actions/artifacts?name=$script:ArtifactName&per_page=50"
    $candidates = @($list.artifacts | Where-Object {
            -not $_.expired -and $_.workflow_run -and [long]$_.workflow_run.repository_id -eq $repoId -and
            [long]$_.workflow_run.head_repository_id -eq $repoId
        } | Sort-Object created_at -Descending)
    $chosen = $null
    $fallback = $null
    $checked = 0
    foreach ($a in $candidates) {
        if ($checked -ge 25) { break }
        $checked++
        $run = Invoke-RestMethod -Headers $headers -Uri ("$api/actions/runs/{0}" -f $a.workflow_run.id)
        if (-not (Test-TrustedRun $run $repoId)) { continue }
        if ($tag -and [string]$run.head_branch -eq $tag) { $chosen = $a; break }
        if (-not $fallback -and [string]$run.head_branch -eq $script:MainBranch) { $fallback = $a }
        if (-not $tag -and $fallback) { break }
    }
    $fromRelease = $true
    if (-not $chosen) { $chosen = $fallback; $fromRelease = $false }
    if (-not $chosen) { throw "no trusted $script:ArtifactName artifact in $Repo (a push build of the office-bundle workflow)" }
    if ($fromRelease) { Write-Step "release $tag" } else { Write-Step "no release bundle found: newest main-branch build (a TEST bundle)" }
    Write-Step ('artifact {0}, {1:N0} MB' -f $chosen.created_at, ($chosen.size_in_bytes / 1MB))

    $null = New-Item -ItemType Directory -Force -Path $WorkDir
    $zip = Join-Path $WorkDir ("artifact-{0}.zip" -f $chosen.id)
    if (-not (Test-Path -LiteralPath $zip)) {
        Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri $chosen.archive_download_url -OutFile ($zip + '.part')
        Move-Item -LiteralPath ($zip + '.part') -Destination $zip
    }
    $dir = Expand-Bundle $zip $WorkDir
    if ($fromRelease) {
        foreach ($name in @('SHA256SUMS.sig', 'SIGNING')) {
            $asset = @($release.assets | Where-Object { $_.name -eq $name })
            if ($asset.Count -gt 0) { Invoke-WebRequest -UseBasicParsing -Uri $asset[0].browser_download_url -OutFile (Join-Path $dir $name) }
        }
    }
    return $dir
}

# Checks the bundle on this PC before anything is copied: every file against SHA256SUMS, nothing unlisted, and
# the release signature over SHA256SUMS against $ReleasePublicKey (ssh-keygen ships with Windows OpenSSH).
# Without a valid release signature it stops, unless $AcceptTest (-AcceptUnsignedTestBundle).
function Test-BundleIntegrity([string]$Dir, [bool]$AcceptTest) {
    Write-Step 'checking SHA-256 of every file'
    $sumsPath = Join-Path $Dir 'SHA256SUMS'
    $listed = @{}
    foreach ($line in [System.IO.File]::ReadAllLines($sumsPath)) {
        if (-not $line) { continue }
        $m = [regex]::Match($line, '^([0-9a-f]{64})  (.+)$')
        if (-not $m.Success) { throw "malformed SHA256SUMS line: $line" }
        $rel = $m.Groups[2].Value
        if ($rel -match '(^|/)\.\.(/|$)' -or $rel.StartsWith('/')) { throw "bad path in SHA256SUMS: $rel" }
        $file = Join-Path $Dir $rel
        if (-not (Test-Path -LiteralPath $file)) { throw "missing file: $rel" }
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLowerInvariant() -ne $m.Groups[1].Value) { throw "checksum mismatch: $rel" }
        $listed[$rel] = $true
    }
    $prefix = (Get-Item -LiteralPath $Dir).FullName.Length + 1
    foreach ($f in Get-ChildItem -LiteralPath $Dir -Recurse -File) {
        $rel = $f.FullName.Substring($prefix).Replace('\', '/')
        if (@('SHA256SUMS', 'SHA256SUMS.sig', 'SIGNING') -contains $rel) { continue }
        if (-not $listed.ContainsKey($rel)) { throw "file not in SHA256SUMS: $rel" }
    }
    $sig = Join-Path $Dir 'SHA256SUMS.sig'
    $signing = 'none'
    if (Test-Path -LiteralPath (Join-Path $Dir 'SIGNING')) { $signing = ([System.IO.File]::ReadAllText((Join-Path $Dir 'SIGNING'))).Trim() }
    $valid = $false
    if ($script:ReleasePublicKey -and (Test-Path -LiteralPath $sig)) {
        $signers = Join-Path ([System.IO.Path]::GetTempPath()) ('fo-signers-' + [guid]::NewGuid().ToString('N'))
        [System.IO.File]::WriteAllText($signers, ('forge-office-release namespaces="forge-office-bundle" ' + $script:ReleasePublicKey + "`n"), $script:Utf8NoBom)
        try {
            $code = Invoke-Program 'ssh-keygen' @('-Y', 'verify', '-f', $signers, '-I', 'forge-office-release', '-n', 'forge-office-bundle', '-s', $sig) -StdinBytes ([System.IO.File]::ReadAllBytes($sumsPath))
            $valid = ($code -eq 0)
        } finally { Remove-Item -LiteralPath $signers -Force }
    }
    if ($valid) { Write-Step 'release signature verified'; return }
    $why = "no valid release signature (signing: $signing; release key set in the scripts: $([bool]$script:ReleasePublicKey))"
    if (-not $AcceptTest) { throw "$why. Refused. For a test build only, run again with -AcceptUnsignedTestBundle." }
    Write-Warning "$why. Continuing because -AcceptUnsignedTestBundle was given: this bundle is NOT release-signed."
}

# A bundle folder as is, or a .zip (a downloaded artifact) unpacked next to it. Returns the folder.
function Expand-Bundle([string]$Path, [string]$WorkDir) {
    $item = Get-Item -LiteralPath $Path
    if ($item.PSIsContainer) { $dir = $item.FullName }
    else {
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $tmp = Join-Path $WorkDir ('unpack-' + [guid]::NewGuid().ToString('N'))
        Write-Step "unpacking $($item.Name)"
        [System.IO.Compression.ZipFile]::ExtractToDirectory($item.FullName, $tmp)
        $dir = $tmp
        $inner = @(Get-ChildItem -LiteralPath $tmp -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'VERSION') })
        if (-not (Test-Path -LiteralPath (Join-Path $tmp 'VERSION')) -and $inner.Count -eq 1) { $dir = $inner[0].FullName }
    }
    foreach ($f in @('VERSION', 'SHA256SUMS', 'forge-office.sh', 'compose.yaml')) {
        if (-not (Test-Path -LiteralPath (Join-Path $dir $f))) { throw "$Path is not a Forge Office bundle (no $f)" }
    }
    $version = ([System.IO.File]::ReadAllText((Join-Path $dir 'VERSION'))).Trim()
    if ($version -notmatch '^[0-9A-Za-z.\-]+$') { throw "bad VERSION in the bundle: $version" }
    $named = Join-Path (Split-Path -Parent $dir) ('forge-office-' + $version)
    if ($dir -ne $named -and -not $item.PSIsContainer) {
        if (Test-Path -LiteralPath $named) { Remove-Item -LiteralPath $named -Recurse -Force }
        Move-Item -LiteralPath $dir -Destination $named
        $dir = $named
    }
    return $dir
}

# Copies the bundle folder to ~/forge-office-upload/<folder name> on the server; returns that remote path.
function Copy-BundleToServer([string]$Server, [string]$User, [string]$KeyFile, [string]$Dir) {
    $name = Split-Path -Leaf $Dir
    if ($name -notmatch '^forge-office-[0-9A-Za-z.\-]+$') { throw "unexpected bundle folder name: $name" }
    $remote = "forge-office-upload/$name"
    $code = Invoke-Remote $Server $User $KeyFile "mkdir -p forge-office-upload; rm -rf '$remote'" ''
    if ($code -ne 0) { throw "ssh to $User@$Server failed ($code)" }
    Write-Step "copying $name to ${Server}:$remote (several GB; this takes a while)"
    $scpArgs = (Get-SshOption $KeyFile) + @('-r', '-q', $Dir, "$User@${Server}:forge-office-upload/")
    $code = Invoke-Program 'scp' $scpArgs ''
    if ($code -ne 0) { throw "scp failed ($code)" }
    return $remote
}
