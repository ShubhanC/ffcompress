<#
.SYNOPSIS
Install ffcompress from a prebuilt release, this checkout, or a trusted native binary.
.DESCRIPTION
Requires ffmpeg and ffprobe on PATH. By default, downloads the native release for
this OS and CPU. Building with -FromSource requires Cargo/Rust.
Defaults to LOCALAPPDATA\Programs\ffcompress on Windows, or HOME/.local elsewhere.
The executable is placed in the prefix's bin directory. On Windows, adds that
bin directory to the current user's PATH unless -NoPathUpdate is specified.
Does not require Administrator privileges or change execution policy.
.EXAMPLE
.\install.ps1
.EXAMPLE
.\install.ps1 -Version v0.1.0 -Prefix C:\Tools\ffcompress
.EXAMPLE
.\install.ps1 -Binary .\ffcompress.exe -Prefix C:\Tools\ffcompress -NoPathUpdate
.EXAMPLE
.\install.ps1 -FromSource -Prefix C:\Tools\ffcompress
#>
[CmdletBinding()]
param(
    [string]$Prefix,
    [string]$Binary,
    [switch]$FromSource,
    [string]$Repository = 'ShubhanC/ffcompress',
    [string]$Version = 'latest',
    [string]$BaseUrl,
    [switch]$NoPathUpdate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-LoopbackHost([string]$HostName) {
    return $HostName -ieq 'localhost' -or $HostName -eq '127.0.0.1' -or $HostName -eq '::1'
}

function Get-ValidatedBaseUri([string]$Value) {
    if ([string]::IsNullOrWhiteSpace($Value)) {
        $Value = "https://github.com/$Repository"
    }
    try {
        $Uri = [Uri]$Value
    } catch {
        throw "BaseUrl is not a valid absolute URL: $Value"
    }
    if (-not $Uri.IsAbsoluteUri -or $Uri.UserInfo -or $Uri.Query -or $Uri.Fragment) {
        throw 'BaseUrl must be an absolute URL without credentials, query, or fragment.'
    }
    if ($Uri.Scheme -ieq 'https') {
        return $Uri
    }
    if ($Uri.Scheme -ieq 'http' -and (Test-LoopbackHost $Uri.Host)) {
        return $Uri
    }
    throw 'BaseUrl must use HTTPS (HTTP is allowed only for localhost, 127.0.0.1, or ::1 mirrors).'
}

function Get-ResponseUri($Response) {
    $BaseResponse = $Response.BaseResponse
    if ($BaseResponse -and $BaseResponse.PSObject.Properties.Name -contains 'ResponseUri' -and
        $BaseResponse.ResponseUri) {
        return [Uri]$BaseResponse.ResponseUri
    }
    if ($BaseResponse -and $BaseResponse.RequestMessage -and $BaseResponse.RequestMessage.RequestUri) {
        return [Uri]$BaseResponse.RequestMessage.RequestUri
    }
    throw 'The release server did not return a final URL.'
}

function Assert-AllowedResponseUri([Uri]$Uri, [Uri]$Base) {
    if ($Uri.Scheme -ieq 'https') { return }
    if ($Uri.Scheme -ieq 'http' -and $Base.Scheme -ieq 'http' -and (Test-LoopbackHost $Uri.Host)) {
        return
    }
    throw "Refusing insecure release redirect: $($Uri.AbsoluteUri)"
}

function Invoke-ReleaseDownload([Uri]$Uri, [string]$OutputPath, [Uri]$Base) {
    $Response = Invoke-WebRequest -Uri $Uri -MaximumRedirection 5 -UseBasicParsing -ErrorAction Stop
    $FinalUri = Get-ResponseUri $Response
    Assert-AllowedResponseUri $FinalUri $Base
    if ($Response.Content -is [byte[]]) {
        [IO.File]::WriteAllBytes($OutputPath, $Response.Content)
    } elseif ($Response.RawContentStream) {
        $FileStream = [IO.File]::Create($OutputPath)
        try {
            if ($Response.RawContentStream.CanSeek) { $Response.RawContentStream.Position = 0 }
            $Response.RawContentStream.CopyTo($FileStream)
        } finally {
            $FileStream.Dispose()
        }
    } else {
        throw 'The release server returned no downloadable content.'
    }
}

function Assert-SafeDestination([string]$Path) {
    $Item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($Item -and ($Item.PSIsContainer -or ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
        throw "Refusing to replace a symlink or directory: $Path"
    }
}

function Get-TargetTriple {
    $RuntimeInformation = [System.Runtime.InteropServices.RuntimeInformation]
    $OSPlatform = [System.Runtime.InteropServices.OSPlatform]
    if ($RuntimeInformation::IsOSPlatform($OSPlatform::Windows)) {
        $OS = 'pc-windows-msvc'
    } elseif ($RuntimeInformation::IsOSPlatform($OSPlatform::OSX)) {
        $OS = 'apple-darwin'
    } elseif ($RuntimeInformation::IsOSPlatform($OSPlatform::Linux)) {
        $OS = 'unknown-linux-musl'
    } else {
        throw 'Unsupported operating system; ffcompress releases target Windows, macOS, and Linux.'
    }

    switch ($RuntimeInformation::OSArchitecture.ToString()) {
        'X64' { $Arch = 'x86_64' }
        'Arm64' { $Arch = 'aarch64' }
        default { throw 'Unsupported CPU architecture; ffcompress releases target x86_64 and aarch64.' }
    }
    return "$Arch-$OS"
}

function Resolve-LatestTag([Uri]$Base) {
    $LatestUri = [Uri]::new($Base.AbsoluteUri.TrimEnd('/') + '/releases/latest')
    $Response = Invoke-WebRequest -Uri $LatestUri -Method Head -MaximumRedirection 10 -UseBasicParsing -ErrorAction Stop
    $FinalUri = Get-ResponseUri $Response
    Assert-AllowedResponseUri $FinalUri $Base

    $BasePath = $Base.AbsolutePath.TrimEnd('/')
    if ([string]::IsNullOrEmpty($BasePath)) { $BasePath = '' }
    $ExpectedPathPrefix = $BasePath + '/releases/tag/'
    if ($FinalUri.Scheme -ine $Base.Scheme -or $FinalUri.Host -ine $Base.Host -or
        $FinalUri.Port -ne $Base.Port -or $FinalUri.UserInfo -or
        -not $FinalUri.AbsolutePath.StartsWith($ExpectedPathPrefix, [StringComparison]::Ordinal)) {
        throw "Latest release resolved to an unexpected URL: $($FinalUri.AbsoluteUri)"
    }
    if ($FinalUri.Query -or $FinalUri.Fragment) {
        throw "Latest release resolved to an unexpected URL: $($FinalUri.AbsoluteUri)"
    }
    $Tag = $FinalUri.AbsolutePath.Substring($ExpectedPathPrefix.Length)
    if ($Tag -notmatch '\Av[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?\z') {
        throw "Latest release returned an invalid version tag: $Tag"
    }
    return $Tag
}

function Read-ChecksumManifest([string]$Path, [string]$Asset, [string]$LicenseAsset) {
    $Manifest = [IO.File]::ReadAllText($Path)
    $Pattern = '\A([0-9A-Fa-f]{64})  ([^\r\n]+)\r?\n([0-9A-Fa-f]{64})  ([^\r\n]+)\r?\n\z'
    $Match = [regex]::Match($Manifest, $Pattern)
    if (-not $Match.Success -or $Match.Groups[2].Value -ne $Asset -or
        $Match.Groups[4].Value -ne $LicenseAsset -or $Match.Groups[2].Value -eq $Match.Groups[4].Value) {
        throw 'Release checksum manifest is malformed; expected exactly the binary and license rows.'
    }
    return @{
        Binary = $Match.Groups[1].Value.ToLowerInvariant()
        License = $Match.Groups[3].Value.ToLowerInvariant()
    }
}

function Get-CheckedVersion([string]$Path, [bool]$RequireExact, [string]$ExpectedVersion) {
    if (-not $OnWindows) {
        & chmod 755 $Path
        if ($LASTEXITCODE -ne 0) { throw 'Could not make the binary executable.' }
    }
    $Output = (& $Path --version 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { throw 'The ffcompress executable could not run.' }
    if ($RequireExact) {
        if ($Output -ne "ffcompress $ExpectedVersion") {
            throw "Downloaded binary reported an unexpected version: $Output"
        }
        return $ExpectedVersion
    }
    if ($Output -notmatch '^ffcompress (?<Version>[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)') {
        throw 'Supplied binary is not a runnable ffcompress executable.'
    }
    return $Matches.Version
}

$RuntimeInformation = [System.Runtime.InteropServices.RuntimeInformation]
$OSPlatform = [System.Runtime.InteropServices.OSPlatform]
$OnWindows = $RuntimeInformation::IsOSPlatform($OSPlatform::Windows)
if ($FromSource -and -not [string]::IsNullOrWhiteSpace($Binary)) {
    throw '-FromSource and -Binary are mutually exclusive.'
}
if ($Repository -notmatch '\A[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\z' -or
    $Repository -match '\A(?:\.{1,2})/' -or $Repository -match '/(?:\.{1,2})\z') {
    throw 'Repository must be an ASCII OWNER/REPO path without . or .. segments.'
}
$Base = Get-ValidatedBaseUri $BaseUrl
if ($Version -ne 'latest' -and $Version -notmatch '\Av[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?\z') {
    throw 'Version must be latest or a release tag such as v0.1.0.'
}

if ([string]::IsNullOrWhiteSpace($Prefix)) {
    if ($OnWindows) {
        if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA must be set.' }
        $Prefix = Join-Path $env:LOCALAPPDATA 'Programs\ffcompress'
    } else {
        $Prefix = Join-Path $HOME '.local'
    }
}
$Prefix = [IO.Path]::GetFullPath($Prefix)
$BinDir = Join-Path $Prefix 'bin'
$Executable = if ($OnWindows) { 'ffcompress.exe' } else { 'ffcompress' }
$Destination = Join-Path $BinDir $Executable
Assert-SafeDestination $Destination

foreach ($Tool in @('ffmpeg', 'ffprobe')) {
    if (-not (Get-Command $Tool -CommandType Application -ErrorAction SilentlyContinue)) {
        throw "$Tool is missing; install FFmpeg and add its bin directory to PATH."
    }
}

$Mode = if ($FromSource) { 'source' } elseif (-not [string]::IsNullOrWhiteSpace($Binary)) { 'binary' } else { 'download' }
$Tag = $null
$Stage = $null
try {
    [void][IO.Directory]::CreateDirectory($BinDir)
    $Stage = Join-Path $BinDir ('.ffcompress-install-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($Stage)
    $StagedBinary = Join-Path $Stage $Executable
    $StagedNotice = $null

    if ($Mode -eq 'download') {
        $Tag = if ($Version -eq 'latest') { Resolve-LatestTag $Base } else { $Version }
        $Target = Get-TargetTriple
        $Asset = 'ffcompress-' + $Target + $(if ($Target -like '*-pc-windows-msvc') { '.exe' } else { '' })
        $LicenseAsset = $Asset + '.LICENSES.txt'
        $ManifestAsset = $Asset + '.sha256'
        $DownloadRoot = $Base.AbsoluteUri.TrimEnd('/') + '/releases/download/' + $Tag + '/'
        Invoke-ReleaseDownload ([Uri]::new($DownloadRoot + $Asset)) $StagedBinary $Base
        $StagedLicense = Join-Path $Stage $LicenseAsset
        $StagedManifest = Join-Path $Stage $ManifestAsset
        Invoke-ReleaseDownload ([Uri]::new($DownloadRoot + $LicenseAsset)) $StagedLicense $Base
        Invoke-ReleaseDownload ([Uri]::new($DownloadRoot + $ManifestAsset)) $StagedManifest $Base
        $Checksums = Read-ChecksumManifest $StagedManifest $Asset $LicenseAsset
        if ((Get-FileHash -LiteralPath $StagedBinary -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Checksums.Binary -or
            (Get-FileHash -LiteralPath $StagedLicense -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Checksums.License) {
            throw 'Release checksum verification failed.'
        }
        $ExpectedVersion = $Tag.Substring(1)
        Get-CheckedVersion $StagedBinary $true $ExpectedVersion | Out-Null
        $StagedNotice = Join-Path $Stage 'notice.txt'
        Copy-Item -LiteralPath $StagedLicense -Destination $StagedNotice
    } elseif ($Mode -eq 'binary') {
        if (-not (Test-Path -LiteralPath $Binary -PathType Leaf)) {
            throw "Binary does not exist: $Binary"
        }
        $Binary = (Resolve-Path -LiteralPath $Binary).ProviderPath
        Copy-Item -LiteralPath $Binary -Destination $StagedBinary
        Get-CheckedVersion $StagedBinary $false '' | Out-Null
    } else {
        $Cargo = Get-Command cargo -CommandType Application -ErrorAction SilentlyContinue
        if (-not $Cargo) { throw 'Cargo is missing; install Rust from https://rustup.rs or use -Binary FILE.' }
        & $Cargo.Source install --path $PSScriptRoot --locked --root $Stage --force
        if ($LASTEXITCODE -ne 0) { throw 'Cargo installation failed.' }
        $BuiltBinary = Join-Path (Join-Path $Stage 'bin') $Executable
        if (-not (Test-Path -LiteralPath $BuiltBinary -PathType Leaf)) { throw 'Cargo did not produce an ffcompress executable.' }
        Move-Item -LiteralPath $BuiltBinary -Destination $StagedBinary -Force
        Get-CheckedVersion $StagedBinary $false '' | Out-Null
    }

    if ($Mode -eq 'download') {
        $NoticeDir = Join-Path (Join-Path (Join-Path $Prefix 'share') 'ffcompress') $Tag
        $NoticeDestination = Join-Path $NoticeDir 'THIRD_PARTY_LICENSES.txt'
        Assert-SafeDestination $NoticeDestination
        [void][IO.Directory]::CreateDirectory($NoticeDir)
        Move-Item -LiteralPath $StagedNotice -Destination $NoticeDestination -Force
    }
    Move-Item -LiteralPath $StagedBinary -Destination $Destination -Force
} finally {
    if ($Stage -and (Test-Path -LiteralPath $Stage)) {
        Remove-Item -LiteralPath $Stage -Recurse -Force -ErrorAction SilentlyContinue
    }
}

& $Destination --version | Out-Host
if ($LASTEXITCODE -ne 0) { throw 'Installed ffcompress could not run.' }

# Keep existing entries exactly as stored; only append our own directory if absent.
if ($OnWindows -and -not $NoPathUpdate) {
    $UserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $Entries = @($UserPath -split ';' | Where-Object { $_ })
    $AlreadyPresent = @($Entries | Where-Object { $_.TrimEnd('\') -ieq $BinDir.TrimEnd('\') }).Count -gt 0
    if (-not $AlreadyPresent) {
        $Separator = if ($UserPath -and -not $UserPath.EndsWith(';')) { ';' } else { '' }
        [Environment]::SetEnvironmentVariable('Path', "$UserPath$Separator$BinDir", 'User')
    }
    if (@($env:Path -split ';' | Where-Object { $_.TrimEnd('\') -ieq $BinDir.TrimEnd('\') }).Count -eq 0) {
        $env:Path = "$BinDir;$env:Path"
    }
    Write-Host 'User PATH updated. Open a new terminal if installing from another process.'
}
Write-Host "Installed: $Destination"
if (-not $OnWindows -or $NoPathUpdate) {
    Write-Host "Ensure this directory is on PATH: $BinDir"
}
Write-Host 'Ready: ffcompress -i a.mp4 --size 15m -o b.mp4'
