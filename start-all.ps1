# =====================================================================
#  FAILSAFE AI GATEWAY - PRESENTATION LAUNCHER
#
#  One command opens five labelled PowerShell windows:
#      1 - SERVER         the FastAPI gateway          http://127.0.0.1:8000
#      2 - DASHBOARD      the operations dashboard     http://127.0.0.1:8501
#      3 - LIVE TESTING   requests to a real AI model (Groq)
#      4 - FAKE TESTING   requests to the built-in fake provider
#      5 - HELP DESK      example application built on the gateway
#                                                      http://127.0.0.1:8502
#
#  Run it from the project folder:
#      powershell -ExecutionPolicy Bypass -File .\start-all.ps1
#
#  It asks for a Groq API key (typing is hidden). Press Enter without a key
#  to run fake-only; the LIVE window will then say live mode is off.
#  Use -FakeOnly to skip the question entirely.
# =====================================================================
param(
    [switch]$FakeOnly,                                          # skip the key prompt, fake provider only
    [string]$LiveBaseUrl = "https://api.groq.com/openai/v1",    # OpenAI-compatible endpoint (Groq)
    [string]$LiveModels = "openai/gpt-oss-120b,openai/gpt-oss-20b",
    [string]$LiveModel = "openai/gpt-oss-120b",                 # model used by the LIVE window
    [string]$LiveManifest = "config/model_versions.groq.json"   # must list every model above
)

$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
Set-Location $ProjectRoot
try { $Host.UI.RawUI.WindowTitle = "0 - LAUNCHER" } catch { }

Write-Host "Starting FailSafe AI Gateway (presentation mode)..." -ForegroundColor Cyan

# ---------------------------------------------------------------------
# Step 1: Check the virtual environment exists.
# ---------------------------------------------------------------------
if (-not (Test-Path (Join-Path $ProjectRoot ".venv\Scripts\python.exe"))) {
    throw "Virtual environment not found. Run .\scripts\setup.ps1 first."
}

# ---------------------------------------------------------------------
# Step 2: Free ports 8000, 8501 and 8502.
# A server left over from an earlier run would answer instead of the new
# one, with old settings. Anything listening on these ports is stopped
# (with its child processes) so the demo always starts clean.
# ---------------------------------------------------------------------
foreach ($port in 8000, 8501, 8502) {
    $owners = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($procId in $owners) {
        Write-Host "Port $port is busy (process $procId). Stopping it..." -ForegroundColor Yellow
        & taskkill /PID $procId /T /F | Out-Null
    }
}

# ---------------------------------------------------------------------
# Step 3: Ask for the Groq key (only needed for live testing).
# The key is read hidden, kept in memory only, and handed to the SERVER
# window through its environment. It is never written to disk, never put
# on a command line, and removed from this window right after.
# ---------------------------------------------------------------------
$liveMode = $false
if (-not $FakeOnly) {
    Write-Host ""
    $secure = Read-Host "Paste your Groq API key for LIVE testing (hidden), or press Enter for fake-only" -AsSecureString
    $key = [System.Net.NetworkCredential]::new("", $secure).Password
    if ($key) { $liveMode = $true }
}

# Settings that switch the server into live mode. Environment variables
# override .env, so .env itself is never changed.
$liveSettings = @{
    OPENAI_API_KEY                 = $key
    OPENAI_BASE_URL                = $LiveBaseUrl
    OPENAI_MODELS                  = $LiveModels
    OPENAI_DEFAULT_MODEL           = $LiveModel
    MODEL_VERSION_MANIFEST         = $LiveManifest
    RELIABILITY_MAX_ATTEMPTS       = "1"     # show real failures instead of retrying
    RELIABILITY_SECONDARY_PROVIDER = " "     # a single space = disabled (blank would be ignored)
    RELIABILITY_FALLBACK_PROVIDER  = " "     # no fake fallback, so live answers are provably real
    HELPDESK_MAX_TOKENS            = "1024"  # reasoning models need more room
}

# Demonstration features, on in both modes: the offline Simulated AI writes
# proper ticket JSON, and the "faults" provider acts out provider failures for
# the console's Failure demo page. Their models are listed in the Groq manifest.
$demoSettings = @{
    FAKE_PROVIDER_STRUCTURED_OUTPUT = "true"
    FAULT_SIMULATOR_ENABLED         = "true"
    MODEL_VERSION_MANIFEST          = $LiveManifest
    RELIABILITY_TIMEOUT_SECONDS     = "10"
}

# Opens a new PowerShell window with a title, running one script.
# -NoExit keeps the window open so errors stay visible.
function Start-DemoWindow {
    param([string]$Title, [string]$Script, [string]$ScriptArgs = "")
    $command = "`$Host.UI.RawUI.WindowTitle = '$Title'; & '$Script' $ScriptArgs"
    Start-Process powershell.exe -WorkingDirectory $ProjectRoot `
        -ArgumentList "-NoExit -ExecutionPolicy Bypass -Command `"$command`""
}

# ---------------------------------------------------------------------
# Step 4: Window 1 - SERVER.
# In live mode the settings above are set only while this window starts
# (it inherits them), then cleared so no other window gets the key.
# ---------------------------------------------------------------------
Write-Host ""
foreach ($name in $demoSettings.Keys) { Set-Item "Env:$name" $demoSettings[$name] }
if ($liveMode) {
    Write-Host "Window 1: SERVER (live mode: fake + real Groq provider)" -ForegroundColor Yellow
    foreach ($name in $liveSettings.Keys) { Set-Item "Env:$name" $liveSettings[$name] }
}
else {
    Write-Host "Window 1: SERVER (fake-only mode)" -ForegroundColor Yellow
}

Start-DemoWindow -Title "1 - SERVER (API on port 8000)" -Script "$ProjectRoot\scripts\run-dev.ps1"

foreach ($name in $liveSettings.Keys) { Remove-Item "Env:$name" -ErrorAction SilentlyContinue }
foreach ($name in $demoSettings.Keys) { Remove-Item "Env:$name" -ErrorAction SilentlyContinue }
$key = $null
$secure = $null

# ---------------------------------------------------------------------
# Step 5: Wait until the server reports "ready" (up to 60 seconds).
# ---------------------------------------------------------------------
Write-Host "Waiting for the server to be ready..." -ForegroundColor Yellow
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:8000/health/ready" -TimeoutSec 2
        if ($health.status -eq "ready") { $ready = $true; break }
    }
    catch { }
    Start-Sleep -Seconds 2
}
if (-not $ready) {
    Write-Host "The server did not become ready. Read the error in window 1 (SERVER)." -ForegroundColor Red
    exit 1
}
Write-Host "Server is ready." -ForegroundColor Green

# ---------------------------------------------------------------------
# Step 6: Window 2 - DASHBOARD, then open it in the browser.
# ---------------------------------------------------------------------
Write-Host "Window 2: DASHBOARD" -ForegroundColor Yellow
Start-DemoWindow -Title "2 - DASHBOARD (port 8501)" -Script "$ProjectRoot\scripts\dashboard.ps1"

for ($i = 0; $i -lt 30; $i++) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:8501/_stcore/health" -UseBasicParsing -TimeoutSec 2 | Out-Null
        break
    }
    catch { Start-Sleep -Seconds 1 }
}
Start-Process "http://127.0.0.1:8501"

# ---------------------------------------------------------------------
# Step 7: Windows 3 and 4 - the test windows.
# Each one waits for Enter before every test, so you run them on cue.
# ---------------------------------------------------------------------
Write-Host "Window 3: LIVE TESTING" -ForegroundColor Yellow
Start-DemoWindow -Title "3 - LIVE TESTING" -Script "$ProjectRoot\scripts\live-test.ps1" -ScriptArgs "-Model '$LiveModel'"

Write-Host "Window 4: FAKE TESTING" -ForegroundColor Yellow
Start-DemoWindow -Title "4 - FAKE TESTING" -Script "$ProjectRoot\scripts\fake-test.ps1"

# ---------------------------------------------------------------------
# Step 8: Window 5 - IT HELP DESK, an example application that uses the
# gateway. In live mode it asks the gateway for the real AI model.
# ---------------------------------------------------------------------
Write-Host "Window 5: IT HELP DESK (application)" -ForegroundColor Yellow
$deskArgs = ""
if ($liveMode) { $deskArgs = "-Provider openai" }
Start-DemoWindow -Title "5 - IT HELP DESK (port 8502)" -Script "$ProjectRoot\scripts\servicedesk.ps1" -ScriptArgs $deskArgs
for ($i = 0; $i -lt 30; $i++) {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:8502/_stcore/health" -UseBasicParsing -TimeoutSec 2 | Out-Null
        break
    }
    catch { Start-Sleep -Seconds 1 }
}
Start-Process "http://127.0.0.1:8502"

Write-Host ""
Write-Host "All five windows are open." -ForegroundColor Green
Write-Host "  Gateway API: http://127.0.0.1:8000"
Write-Host "  Dashboard:   http://127.0.0.1:8501"
Write-Host "  Help Desk:   http://127.0.0.1:8502"
if (-not $liveMode) {
    Write-Host "  Live testing is OFF (no key given). Fake testing works normally." -ForegroundColor Yellow
}
Write-Host "To stop everything, close the five windows."
