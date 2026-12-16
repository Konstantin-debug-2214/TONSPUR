<#
.SYNOPSIS
    Builds the installer of Tonspur: dist\Tonspur-<version>-Setup.exe.

.DESCRIPTION
    Runs, in this order, and stops at the first step that fails:

      1. uv sync                      environment as in uv.lock
      2. ruff, mypy, pytest           the code is in order
      3. PyInstaller                  dist\Tonspur (packaging\tonspur.spec)
      4. packaging\smoke_test.py      the built programs work
      5. Inno Setup                   dist\Tonspur-<version>-Setup.exe (packaging\tonspur.iss)
      6. packaging\update_test.py     an update over an older installation leaves nothing old

    Needs uv, the binaries in vendor\ (ffmpeg.exe, ffprobe.exe, fpcalc.exe) and
    Inno Setup 6 (ISCC.exe in PATH or in its usual folders). The version comes from
    pyproject.toml. The smoke test shows the window of Tonspur for a moment.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File build.ps1
#>

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Invoke-Step {
    param([string]$Name, [scriptblock]$Command)
    Write-Host ""
    Write-Host "== $Name" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $Name (exit code $LASTEXITCODE)" -ForegroundColor Red
        exit 1
    }
}

function Find-InnoSetup {
    $command = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $folders = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6"),
        (Join-Path $env:ProgramFiles "Inno Setup 6")
    )
    foreach ($folder in $folders) {
        $candidate = Join-Path $folder "ISCC.exe"
        if (Test-Path $candidate) { return $candidate }
    }
    return $null
}

# Checked first: nothing is worse than failing at the last step.
$iscc = Find-InnoSetup
if (-not $iscc) {
    Write-Host "FAILED: ISCC.exe (Inno Setup 6) was not found." -ForegroundColor Red
    exit 1
}
foreach ($name in @("ffmpeg.exe", "ffprobe.exe", "fpcalc.exe")) {
    if (-not (Test-Path (Join-Path "vendor" $name))) {
        Write-Host "FAILED: vendor\$name is missing." -ForegroundColor Red
        exit 1
    }
}

Invoke-Step "uv sync" { uv sync }

$version = uv run python -c "import tomllib, pathlib; print(tomllib.loads(pathlib.Path('pyproject.toml').read_text(encoding='utf-8'))['project']['version'])"
if ($LASTEXITCODE -ne 0 -or -not $version) {
    Write-Host "FAILED: no version in pyproject.toml" -ForegroundColor Red
    exit 1
}
Write-Host "Tonspur $version"

Invoke-Step "ruff check" { uv run ruff check . }
Invoke-Step "ruff format" { uv run ruff format --check . }
Invoke-Step "mypy" { uv run mypy }
Invoke-Step "pytest" { uv run pytest -q }

# A clean start: nothing of an earlier build ends up in the installer.
foreach ($old in @("build", "dist\Tonspur")) {
    if (Test-Path $old) { Remove-Item $old -Recurse -Force }
}
Invoke-Step "PyInstaller" { uv run pyinstaller packaging\tonspur.spec --noconfirm --log-level WARN }
Invoke-Step "Smoke test" { uv run python packaging\smoke_test.py dist\Tonspur }
Invoke-Step "Inno Setup" { & $iscc "/DAppVersion=$version" /Q packaging\tonspur.iss }
Invoke-Step "Update test" { uv run python packaging\update_test.py $iscc }

$setup = Get-Item "dist\Tonspur-$version-Setup.exe"
$megabytes = [math]::Round($setup.Length / 1MB, 1)
Write-Host ""
Write-Host "Done: $($setup.FullName) ($megabytes MB)" -ForegroundColor Green
