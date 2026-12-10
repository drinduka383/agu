# agu one-line installer for Windows (PowerShell).
# Usage:
#   irm https://raw.githubusercontent.com/drinduka383/agu/main/install.ps1 | iex
param(
    [switch]$FromSource,
    [string]$Repo = "drinduka383/agu",
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "agu")
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$Target = Join-Path $InstallDir "agu.exe"

if ($FromSource) {
    if (-not (Get-Command go -ErrorAction SilentlyContinue)) {
        throw "Go 1.27+ is required for -FromSource."
    }
    Write-Host "Building agu from source..."
    $env:CGO_ENABLED = "0"
    $env:GOBIN = $InstallDir
    go install "github.com/$Repo/cmd/agu@latest"
} else {
    $Asset = "agu-windows-amd64.exe"
    $BaseUrl = "https://github.com/$Repo/releases/latest/download"
    $TmpFile = Join-Path ([System.IO.Path]::GetTempPath()) ("agu-" + [System.Guid]::NewGuid().ToString("N") + ".exe")
    $SumFile = $TmpFile + ".sha256"
    try {
        Write-Host "Downloading $Asset..."
        Invoke-WebRequest -Uri "$BaseUrl/$Asset" -OutFile $TmpFile -UseBasicParsing
        try {
            Invoke-WebRequest -Uri "$BaseUrl/checksums.txt" -OutFile $SumFile -UseBasicParsing
            $Line = Get-Content $SumFile | Where-Object { $_ -match "\s+$Asset$" } | Select-Object -First 1
            if ($Line) {
                $Expected = ($Line -split "\s+")[0].ToLowerInvariant()
                $Actual = (Get-FileHash -Path $TmpFile -Algorithm SHA256).Hash.ToLowerInvariant()
                if ($Actual -ne $Expected) {
                    throw "SHA-256 verification failed for $Asset."
                }
            }
        } catch {
            if ($_.Exception.Message -like "SHA-256*") { throw }
        }
        Move-Item -Force -Path $TmpFile -Destination $Target
    } finally {
        Remove-Item -Force -ErrorAction SilentlyContinue $TmpFile, $SumFile
    }
}

$UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
if ([string]::IsNullOrEmpty($UserPath)) {
    [Environment]::SetEnvironmentVariable("Path", $InstallDir, "User")
    $env:Path = "$InstallDir;$env:Path"
} elseif (-not ($UserPath -split ";" | Where-Object { $_ -eq $InstallDir })) {
    [Environment]::SetEnvironmentVariable("Path", ($UserPath.TrimEnd(";") + ";" + $InstallDir).TrimStart(";"), "User")
    $env:Path = "$InstallDir;$env:Path"
}

Write-Host ""
Write-Host "Installed agu to $Target"
Write-Host "Run 'agu' (or double-click agu.exe) to open the local settings & hosting studio."
