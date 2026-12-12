<#
.SYNOPSIS
  Verify a Forge Office offline bundle on Windows (PowerShell 5.1 or 7) or under pwsh on Linux.

.DESCRIPTION
  The same checks as verify_bundle.py, for a PC without Python: the manifest's shape (the fields the checks rely
  on), the signature with ssh-keygen -Y verify against a pinned allowed-signers file kept OUTSIDE the bundle, every
  listed file's size and SHA-256, no unlisted file, and each image's parts against the image's whole SHA-256.
  The full JSON Schema check is verify_bundle.py's; this script refuses an unknown manifest format.
  Exit code 0 when verified, 1 when not, 2 on a usage error.

.EXAMPLE
  .\Verify-Bundle.ps1 -BundleDir D:\bundles\forge-office-0.1.0 -AllowedSigners C:\ForgeOffice\allowed_signers -RequireRelease
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BundleDir,
    [string]$AllowedSigners,
    [string]$Principal,
    [switch]$RequireRelease,
    [switch]$SkipSignature
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$Namespace = 'forge-office-bundle'
$script:Failures = New-Object System.Collections.Generic.List[string]

function Add-Failure([string]$Message) { $script:Failures.Add($Message) }

function Test-Prop($Object, [string]$Name) {
    return ($null -ne $Object) -and ($Object.PSObject.Properties.Name -contains $Name)
}

function Get-HexString([byte[]]$Bytes) {
    return ([System.BitConverter]::ToString($Bytes) -replace '-', '').ToLowerInvariant()
}

function Test-SafeRelPath([string]$Rel) {
    if ($Rel -notmatch '^[A-Za-z0-9._+-]+(/[A-Za-z0-9._+-]+)*$') { return $false }
    foreach ($seg in $Rel.Split('/')) { if ($seg -eq '.' -or $seg -eq '..') { return $false } }
    return $true
}

function ConvertTo-QuotedArg([string]$Arg) {
    if ($Arg -eq '') { return '""' }
    if ($Arg -notmatch '[\s"]') { return $Arg }
    return '"' + ($Arg -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

if (-not (Test-Path -LiteralPath $BundleDir -PathType Container)) { Write-Host "not a folder: $BundleDir"; exit 2 }
if (-not $SkipSignature -and -not $AllowedSigners) { Write-Host 'give -AllowedSigners (the pinned key), or -SkipSignature'; exit 2 }
$Bundle = (Resolve-Path -LiteralPath $BundleDir).Path.TrimEnd('\', '/')
$ManifestPath = Join-Path $Bundle 'manifest.json'
if (-not (Test-Path -LiteralPath $ManifestPath)) { Write-Host 'FAIL manifest.json: missing'; exit 1 }
try {
    $manifest = [System.IO.File]::ReadAllText($ManifestPath) | ConvertFrom-Json
} catch {
    Write-Host ('FAIL manifest.json: not valid JSON (' + $_.Exception.Message + ')'); exit 1
}

# ---- shape
foreach ($k in @('schema', 'version', 'commit', 'signing', 'images', 'files')) {
    if (-not (Test-Prop $manifest $k)) { Add-Failure "manifest: missing '$k'" }
}
if ($script:Failures.Count -eq 0) {
    if ($manifest.schema -ne 'forge-office-bundle/1') { Add-Failure ('manifest: unknown format ' + $manifest.schema) }
    if ($manifest.version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$') { Add-Failure 'manifest: bad version' }
    foreach ($k in @('status', 'namespace', 'principal')) { if (-not (Test-Prop $manifest.signing $k)) { Add-Failure "manifest: signing.$k missing" } }
}
if ($script:Failures.Count -gt 0) { foreach ($f in $script:Failures) { Write-Host ('FAIL ' + $f) }; exit 1 }

# ---- signature
if (-not $SkipSignature) {
    $sig = Join-Path $Bundle 'manifest.json.sig'
    $signers = (Resolve-Path -LiteralPath $AllowedSigners).Path
    if ($signers.StartsWith($Bundle + [System.IO.Path]::DirectorySeparatorChar)) {
        Add-Failure '-AllowedSigners must not come from inside the bundle'
    } elseif (-not (Test-Path -LiteralPath $sig)) {
        Add-Failure 'manifest.json.sig: missing'
    } else {
        $who = $Principal
        if (-not $who) { $who = [string]$manifest.signing.principal }
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'ssh-keygen'
        $psi.Arguments = ((@('-Y', 'verify', '-f', $signers, '-I', $who, '-n', $Namespace, '-s', $sig) | ForEach-Object { ConvertTo-QuotedArg $_ }) -join ' ')
        $psi.UseShellExecute = $false
        $psi.RedirectStandardInput = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $p = [System.Diagnostics.Process]::Start($psi)
        $bytes = [System.IO.File]::ReadAllBytes($ManifestPath)
        $p.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
        $p.StandardInput.Close()
        $out = $p.StandardOutput.ReadToEndAsync()
        $err = $p.StandardError.ReadToEndAsync()
        $p.WaitForExit()
        if ($p.ExitCode -ne 0) { Add-Failure ("signature does not verify for '{0}': {1}" -f $who, ($err.Result + $out.Result).Trim()) }
    }
}
if ($RequireRelease -and $manifest.signing.status -ne 'release') {
    Add-Failure ("signing.status is '{0}': not a release bundle" -f $manifest.signing.status)
}

# ---- files
$listed = @{}
$badParts = @{}
foreach ($entry in $manifest.files) {
    $rel = [string]$entry.path
    if ($listed.ContainsKey($rel)) { Add-Failure "${rel}: listed twice"; continue }
    $listed[$rel] = $entry
    if ($rel -eq 'manifest.json' -or $rel -eq 'manifest.json.sig') { Add-Failure "${rel}: must not be listed"; continue }
    if (-not (Test-SafeRelPath $rel)) { Add-Failure "${rel}: unsafe path"; $badParts[$rel] = $true; continue }
    $full = Join-Path $Bundle $rel
    $item = Get-Item -LiteralPath $full -ErrorAction SilentlyContinue
    if ($null -eq $item -or $item.PSIsContainer) { Add-Failure "${rel}: missing"; $badParts[$rel] = $true; continue }
    if ($item.Length -ne [long]$entry.size) { Add-Failure ("{0}: size {1}, manifest says {2}" -f $rel, $item.Length, $entry.size); $badParts[$rel] = $true; continue }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $full).Hash.ToLowerInvariant()
    if ($hash -ne [string]$entry.sha256) { Add-Failure "${rel}: SHA-256 mismatch"; $badParts[$rel] = $true }
}
foreach ($f in (Get-ChildItem -LiteralPath $Bundle -Recurse -File)) {
    $rel = $f.FullName.Substring($Bundle.Length + 1).Replace('\', '/')
    if (-not $listed.ContainsKey($rel) -and $rel -ne 'manifest.json' -and $rel -ne 'manifest.json.sig') {
        Add-Failure "${rel}: present but not in the manifest"
    }
}

# ---- images: the parts in order hash to the whole tar
foreach ($image in $manifest.images) {
    $name = [string]$image.name
    $skip = $false
    $sum = 0L
    foreach ($part in $image.parts) {
        if (-not $listed.ContainsKey([string]$part)) { Add-Failure "image ${name}: part $part not in files"; $skip = $true }
        elseif ($badParts.ContainsKey([string]$part)) { $skip = $true }
        else { $sum += [long]$listed[[string]$part].size }
    }
    if ($skip) { Add-Failure "image ${name}: a part failed its own check"; continue }
    if ($sum -ne [long]$image.size) { Add-Failure "image ${name}: part sizes do not add up"; continue }
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $buffer = New-Object byte[] (4MB)
    foreach ($part in $image.parts) {
        $in = [System.IO.File]::OpenRead((Join-Path $Bundle ([string]$part)))
        try {
            while (($n = $in.Read($buffer, 0, $buffer.Length)) -gt 0) { [void]$sha.TransformBlock($buffer, 0, $n, $null, 0) }
        } finally { $in.Dispose() }
    }
    [void]$sha.TransformFinalBlock((New-Object byte[] 0), 0, 0)
    if ((Get-HexString $sha.Hash) -ne [string]$image.sha256) { Add-Failure "image ${name}: SHA-256 of the whole tar does not match" }
}

if ($script:Failures.Count -gt 0) {
    foreach ($f in $script:Failures) { Write-Host ('FAIL ' + $f) }
    exit 1
}
Write-Host ('OK   forge-office {0} ({1}): {2} files, {3} images' -f $manifest.version, $manifest.signing.status, @($manifest.files).Count, @($manifest.images).Count)
exit 0
