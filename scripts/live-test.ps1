# =====================================================================
#  WINDOW 3 - LIVE TESTING
#  Sends requests to a REAL AI model over the internet (Groq's free tier,
#  through the adapter's OpenAI-compatible "openai" provider).
#
#  The API server only knows the real provider if start-all.ps1 was given
#  a Groq key when it started. The key lives only inside the SERVER window;
#  this window never sees it.
#
#  Fallback to the fake provider is switched off in live mode, so a
#  successful answer here is guaranteed to come from the real model.
#
#  Started automatically by start-all.ps1. To run it on its own:
#      powershell -ExecutionPolicy Bypass -File .\scripts\live-test.ps1
#  Add -NoPause to run every test without waiting for Enter.
# =====================================================================
param(
    [string]$ApiUrl = "http://127.0.0.1:8000",   # where the API server listens
    [string]$Model = "openai/gpt-oss-120b",      # must be one of the models the server was started with
    [switch]$NoPause                             # skip the "press Enter" prompts
)

$ErrorActionPreference = "Stop"
try { $Host.UI.RawUI.WindowTitle = "3 - LIVE TESTING (real AI model)" } catch { }

# ---------- Small helpers to keep the output readable on a projector ----------

# Prints a clear banner before each test.
function Write-Step {
    param([string]$Number, [string]$Title, [string]$Explain)
    Write-Host ""
    Write-Host ("=" * 70) -ForegroundColor DarkMagenta
    Write-Host " TEST $Number : $Title" -ForegroundColor Magenta
    Write-Host " $Explain" -ForegroundColor Gray
    Write-Host ("=" * 70) -ForegroundColor DarkMagenta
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
    $params = @{ Method = $Method; Uri = "$ApiUrl$Path"; TimeoutSec = 120 }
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

# Points out the fields that prove the answer came from the real model.
function Show-Proof {
    param($Result)
    if ($null -eq $Result) { return }
    Write-Host ""
    Write-Host "PROOF IT IS REAL:" -ForegroundColor Yellow
    Write-Host "  provider        = $($Result.provider)"
    Write-Host "  providers_tried = $($Result.providers_tried -join ', ')"
    Write-Host "  fallback_used   = $($Result.fallback_used)"
}

# ---------- Make sure the server was started in live mode ----------

Write-Host "LIVE PROVIDER TESTS against $ApiUrl (model: $Model)" -ForegroundColor Yellow

try {
    $providers = Invoke-RestMethod -Uri "$ApiUrl/api/v1/providers" -TimeoutSec 10
}
catch {
    Write-Host "Cannot reach the API at $ApiUrl. Check the SERVER window (window 1)." -ForegroundColor Red
    return
}
if (-not ($providers | Where-Object { $_.name -eq "openai" })) {
    Write-Host ""
    Write-Host "LIVE MODE IS OFF: the server was started without a Groq key." -ForegroundColor Red
    Write-Host "Close all four windows and run start-all.ps1 again, then paste the key when asked." -ForegroundColor Red
    return
}

# ---------- The tests, in presentation order ----------

# 1. Can the server actually reach the real provider with this key?
Write-Step "1" "Real provider health" "Makes an authenticated call to Groq. 'healthy' proves the key works."
Wait-Presenter
Invoke-Api -Path "/api/v1/providers/openai/health" | Out-Null

# 2. A real text-generation request.
Write-Step "2" "Text generation (live)" "Expect provider=openai, providers_tried=[openai], fallback_used=false."
Wait-Presenter
$gen = Invoke-Api -Method POST -Path "/api/v1/generate" -Body @{
    provider    = "openai"
    model       = $Model
    messages    = @(@{ role = "user"; content = "Reply with exactly this sentence: The AI adapter is online." })
    temperature = 0.2
    max_tokens  = 256
}
Show-Proof $gen

# 3. The main use case, now answered by the real model.
Write-Step "3" "Fault report summary (live)" "Expect extraction=provider and every summary field filled in."
Wait-Presenter
$report = "Machine: Server rack 2`nFault: Cooling fan failure caused overheating`nTemperature: 78 C`nDowntime: 45 minutes`nAction taken: Replaced the cooling fan and restarted the rack`nSeverity: high"
$fault = Invoke-Api -Method POST -Path "/api/v1/fault-reports/summarize" -Body @{
    provider = "openai"
    model    = $Model
    report   = $report
}
Show-Proof $fault

# 4. Monitoring now shows real and fake traffic side by side.
Write-Step "4" "Monitoring summary" "by_provider separates 'fake' and 'openai'. Refresh the dashboard to show it."
Wait-Presenter
Invoke-Api -Path "/api/v1/monitoring/summary?window=24h" | Out-Null

Write-Host ""
Write-Host "All live tests finished. Refresh the dashboard (window 2) to show them." -ForegroundColor Green
