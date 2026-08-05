<#
    One-off setup for a fresh machine.

        powershell -ExecutionPolicy Bypass -File setup.ps1

    Creates a virtual environment in this folder, installs dependencies, downloads
    the models and runs the self-tests. Needs no admin rights.

    A virtual environment cannot be copied between machines - it hardcodes paths -
    so this script is how you set one up rather than shipping .venv itself.
#>

param(
    [switch]$SkipModels,
    [switch]$WithMoonshine
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "=== JustSquawk setup ===" -ForegroundColor Cyan

# --- Python -----------------------------------------------------------------
$python = $null
foreach ($candidate in @("python", "py")) {
    try {
        $version = & $candidate --version 2>&1
        if ($version -match "Python (\d+)\.(\d+)") {
            $major = [int]$Matches[1]; $minor = [int]$Matches[2]
            if ($major -eq 3 -and $minor -ge 10) { $python = $candidate; break }
            Write-Host "  found $version - needs 3.10 or newer" -ForegroundColor Yellow
        }
    } catch { }
}
if (-not $python) {
    Write-Host "No suitable Python found. Install 3.10+ from python.org" -ForegroundColor Red
    Write-Host "(the per-user installer needs no admin rights)."
    exit 1
}
Write-Host "  Python: $(& $python --version)"

# --- Virtual environment ----------------------------------------------------
if (Test-Path ".venv") {
    Write-Host "  .venv already exists, reusing it"
} else {
    Write-Host "  creating .venv..."
    & $python -m venv .venv
}
$venvPython = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "venv creation failed - no $venvPython" -ForegroundColor Red
    exit 1
}

# --- Config -----------------------------------------------------------------
# config.json is gitignored so nobody's vocabulary or device indices travel with
# the repo. A fresh clone therefore needs one creating.
if (Test-Path "config.json") {
    Write-Host "  config.json already exists, leaving it alone"
} elseif (Test-Path "config.example.json") {
    Copy-Item "config.example.json" "config.json"
    Write-Host "  created config.json from the example"
}

# --- Dependencies -----------------------------------------------------------
Write-Host "  upgrading pip..."
& $venvPython -m pip install --upgrade pip --quiet

Write-Host "  installing dependencies (a few minutes)..."
& $venvPython -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Write-Host "pip install failed" -ForegroundColor Red; exit 1 }

if ($WithMoonshine) {
    # Optional third backend. Commented out in requirements.txt because it drags
    # in librosa, numba, llvmlite, scipy and scikit-learn - about 320 MB, roughly
    # doubling the install - and it was the only backend seen to invent a
    # sentence that was never spoken.
    Write-Host "  installing the optional Moonshine backend (~320 MB extra)..."
    & $venvPython -m pip install useful-moonshine-onnx==20251121
    if ($LASTEXITCODE -ne 0) { Write-Host "  Moonshine install failed; continuing without it" -ForegroundColor Yellow }
    else { Write-Host "  add a moonshine profile to config.json to use it - see the comment there" }
}

# --- Models -----------------------------------------------------------------
if (-not $SkipModels) {
    Write-Host "  downloading models (~1.1 GB, cached in your user profile)..."
    $env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"
    & $venvPython -c @"
import json, pathlib
config = json.loads(pathlib.Path('config.json').read_text(encoding='utf-8-sig'))
import backends
defaults = {k: config[k] for k in ('model','cpu_threads','compute_type','beam_size','vad') if k in config}
for profile in config.get('profiles', []):
    label = profile.get('label', profile.get('backend'))
    backend, error = backends.build(profile, defaults)
    print(f'    {label}: {"ok" if backend else error}')
    del backend
"@
}

# --- Verify -----------------------------------------------------------------
Write-Host "  running self-tests..."
& $venvPython selftest.py

Write-Host ""
Write-Host "Done. Start it with:" -ForegroundColor Green
Write-Host "  .\.venv\Scripts\python.exe flow.py"
Write-Host "Launch at login with:"
Write-Host "  .\.venv\Scripts\python.exe install_startup.py"
Write-Host ""
Write-Host "Edit config.json to set your own vocabulary and replacements -" -ForegroundColor Yellow
Write-Host "the defaults are tuned to one person's jargon and colleagues' names."
