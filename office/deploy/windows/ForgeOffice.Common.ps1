# Shared by Install-ForgeOffice.ps1 and Update-ForgeOffice.ps1 (dot-sourced). Windows PowerShell 5.1 and 7.
# Uses the OpenSSH client built into Windows (ssh.exe, scp.exe) and, for downloads, the GitHub REST API.

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$script:ArtifactName = 'forge-office-bundle'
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
    param([string]$File, [string[]]$ArgList, [string]$StdinText)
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

# Newest unexpired bundle artifact of the repository's Actions runs, downloaded and unpacked under $WorkDir.
# For a build of a v* tag, the release signature (SHA256SUMS.sig, SIGNING) from that tag's release replaces the
# test signature. Returns the bundle folder.
function Get-LatestBundle([string]$Repo, [string]$WorkDir) {
    $token = Get-GitHubToken
    $headers = @{ Authorization = "Bearer $token"; Accept = 'application/vnd.github+json'; 'X-GitHub-Api-Version' = '2022-11-28' }
    $api = "https://api.github.com/repos/$Repo"
    Write-Step "looking up the newest $script:ArtifactName artifact in $Repo"
    $list = Invoke-RestMethod -Headers $headers -Uri "$api/actions/artifacts?name=$script:ArtifactName&per_page=30"
    $art = @($list.artifacts | Where-Object { -not $_.expired } | Sort-Object created_at -Descending)
    if ($art.Count -eq 0) { throw "no unexpired $script:ArtifactName artifact in $Repo (run the 'Office bundle' workflow)" }
    $a = $art[0]
    $branch = ''
    if ($a.PSObject.Properties['workflow_run'] -and $a.workflow_run) { $branch = [string]$a.workflow_run.head_branch }
    Write-Step ('artifact {0} from {1}, {2:N0} MB' -f $a.created_at, $branch, ($a.size_in_bytes / 1MB))
    $null = New-Item -ItemType Directory -Force -Path $WorkDir
    $zip = Join-Path $WorkDir ("artifact-{0}.zip" -f $a.id)
    if (-not (Test-Path -LiteralPath $zip)) {
        Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri $a.archive_download_url -OutFile ($zip + '.part')
        Move-Item -LiteralPath ($zip + '.part') -Destination $zip
    }
    $dir = Expand-Bundle $zip $WorkDir
    if ($branch -like 'v*') {
        try {
            $rel = Invoke-RestMethod -Headers $headers -Uri "$api/releases/tags/$branch"
            foreach ($name in @('SHA256SUMS.sig', 'SIGNING')) {
                $asset = @($rel.assets | Where-Object { $_.name -eq $name })
                if ($asset.Count -gt 0) {
                    Invoke-WebRequest -UseBasicParsing -Uri $asset[0].browser_download_url -OutFile (Join-Path $dir $name)
                }
            }
            Write-Step "release signature for $branch added"
        } catch {
            Write-Warning "no release signature found for $branch; the bundle keeps its test signature"
        }
    }
    return $dir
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
