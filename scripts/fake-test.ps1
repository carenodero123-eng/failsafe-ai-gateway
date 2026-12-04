# =====================================================================
#  WINDOW 4 - FAKE TESTING
#  Sends requests to the built-in "fake" provider. The fake provider runs
#  inside the API itself: no internet, no API key, no cost, and the same
#  answer every time. It proves the whole pipeline works on its own.
#
#  Started automatically by start-all.ps1. To run it on its own:
#      powershell -ExecutionPolicy Bypass -File .\scripts\fake-test.ps1
#  Add -NoPause to run every test without waiting for Enter.
# =====================================================================
param(
    [string]$ApiUrl = "http://127.0.0.1:8000",   # where the API server listens
    [string]$Model = "fake-small",               # fake models: fake-small, fake-large
    [switch]$NoPause                             # skip the "press Enter" prompts
)

$ErrorActionPreference = "Stop"
try { $Host.UI.RawUI.WindowTitle = "4 - FAKE TESTING (no internet, no cost)" } catch { }

# ---------- Small helpers to keep the output readable on a projector ----------

# Prints a clear banner before each test.
function Write-Step {
    param([string]$Number, [string]$Title, [string]$Explain)
    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor DarkCyan
    Write-Host " TEST $Number : $Title" -ForegroundColor Cyan
    Write-Host " $Explain" -ForegroundColor Gray
    Write-Host ("=" * 70) -ForegroundColor DarkCyan
}

# Waits for the presenter to press Enter, so each test runs on cue.
function Wait-Presenter {
    if (-not $NoPause) {
        Write-Host ""
        Read-Host "Press Enter to run this test" | Out-Null
    }
}

# Calls the API and prints the JSON reply, or a readable error.
function Invoke-Api {
    param([string]$Method = "GET", [string]$Path, $Body = $null)
    $params = @{ Method = $Method; Uri = "$ApiUrl$Path"; TimeoutSec = 60 }
    if ($null -ne $Body) {
        $params.ContentType = "application/json"
        $params.Body = ($Body | ConvertTo-Json -Depth 6)
    }
    try {
        $result = Invoke-RestMethod @params
        Write-Host ($result | ConvertTo-Json -Depth 8)
        Write-Host "PASS" -ForegroundColor Green
        return $result
    }
    catch {
        Write-Host "FAIL: $($_.Exception.Message)" -ForegroundColor Red
        if ($_.ErrorDetails.Message) { Write-Host $_.ErrorDetails.Message -ForegroundColor Red }
        return $null
    }
}

# ---------- The tests, in presentation order ----------

Write-Host "FAKE PROVIDER TESTS against $ApiUrl" -ForegroundColor Yellow

# 1. Is the server up and are its parts (config, models, database) healthy?
Write-Step "1" "Server health" "Checks configuration, logging, models and the database."
Wait-Presenter
Invoke-Api -Path "/health/ready" | Out-Null

# 2. Which AI providers does the adapter know about?
Write-Step "2" "Registered providers" "Lists every provider and model the adapter can route to."
Wait-Presenter
Invoke-Api -Path "/api/v1/providers" | Out-Null

# 3. A normal text-generation request, answered by the fake provider.
Write-Step "3" "Text generation (fake)" "Expect provider=fake, providers_tried=[fake], fallback_used=false."
Wait-Presenter
Invoke-Api -Method POST -Path "/api/v1/generate" -Body @{
    provider    = "fake"
    model       = $Model
    messages    = @(@{ role = "user"; content = "Explain why deterministic fallback matters." })
    temperature = 0.2
    max_tokens  = 64
} | Out-Null

# 4. The main use case: turn a messy fault report into structured fields.
Write-Step "4" "Fault report summary (fake)" "Turns a free-text fault report into machine, fault, temperature, downtime, action, severity."
Wait-Presenter
$report = "Machine: Server rack 2`nFault: Cooling fan failure caused overheating`nTemperature: 78 C`nDowntime: 45 minutes`nAction taken: Replaced the cooling fan and restarted the rack`nSeverity: high"
Invoke-Api -Method POST -Path "/api/v1/fault-reports/summarize" -Body @{
    provider = "fake"
    model    = $Model
    report   = $report
} | Out-Null

# 5. Monitoring: the requests above are counted here and on the dashboard.
Write-Step "5" "Monitoring summary" "Request counts, success rate, latency, tokens and cost. Refresh the dashboard to see the same numbers."
Wait-Presenter
Invoke-Api -Path "/api/v1/monitoring/summary?window=24h" | Out-Null

Write-Host ""
Write-Host "All fake tests finished. Refresh the dashboard (window 2) to show them." -ForegroundColor Green
