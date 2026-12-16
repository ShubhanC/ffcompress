<#
.SYNOPSIS
Install ffcompress from this checkout or a trusted native binary.
.DESCRIPTION
Requires ffmpeg and ffprobe on PATH. Building also requires Cargo/Rust.
Defaults to LOCALAPPDATA\Programs\ffcompress on Windows, or HOME/.local elsewhere.
The executable is placed in the prefix's bin directory. On Windows, adds that
bin directory to the current user's PATH unless -NoPathUpdate is specified.
Does not require Administrator privileges or change execution policy.
.EXAMPLE
.\install.ps1
.EXAMPLE
.\install.ps1 -Binary .\ffcompress.exe
.EXAMPLE
.\install.ps1 -Prefix C:\Tools\ffcompress -Binary .\ffcompress.exe -NoPathUpdate
#>
[CmdletBinding()]
param(
    [string]$Prefix,
    [string]$Binary,
    [switch]$NoPathUpdate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$OnWindows = $env:OS -eq 'Windows_NT'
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

foreach ($Tool in @('ffmpeg', 'ffprobe')) {
    if (-not (Get-Command $Tool -CommandType Application -ErrorAction SilentlyContinue)) {
        throw "$Tool is missing; install FFmpeg and add its bin directory to PATH."
    }
}
if ($Binary) {
    if (-not (Test-Path -LiteralPath $Binary -PathType Leaf)) {
        throw "Binary does not exist: $Binary"
    }
    $Binary = (Resolve-Path -LiteralPath $Binary).ProviderPath
} else {
    $Cargo = Get-Command cargo -CommandType Application -ErrorAction SilentlyContinue
    if (-not $Cargo) { throw 'Cargo is missing; install Rust from https://rustup.rs or use -Binary FILE.' }
}
$Existing = Get-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
if ($Existing -and ($Existing.PSIsContainer -or ($Existing.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
    throw "Refusing to replace a symlink or directory: $Destination"
}

if ($Binary) {
    [void][IO.Directory]::CreateDirectory($BinDir)
    $Stage = Join-Path $BinDir ('.ffcompress-install-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($Stage)
    try {
        $StagedBinary = Join-Path $Stage $Executable
        Copy-Item -LiteralPath $Binary -Destination $StagedBinary
        if (-not $OnWindows) {
            & chmod 755 $StagedBinary
            if ($LASTEXITCODE -ne 0) { throw 'Could not make the binary executable.' }
        }
        $Version = [string](& $StagedBinary --version)
        if ($LASTEXITCODE -ne 0 -or $Version -notmatch '^ffcompress [0-9]') {
            throw 'Supplied binary is not a runnable ffcompress executable.'
        }
        Move-Item -LiteralPath $StagedBinary -Destination $Destination -Force
    } finally {
        Remove-Item -LiteralPath $Stage -Recurse -Force
    }
} else {
    & $Cargo.Source install --path $PSScriptRoot --locked --root $Prefix --force
    if ($LASTEXITCODE -ne 0) { throw 'Cargo installation failed.' }
}

& $Destination --version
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
