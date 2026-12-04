# Starts the IT Help Desk: an example application built on the FailSafe AI Gateway.
# The gateway API must be running (scripts\run-dev.ps1 or start-all.ps1).
param(
    [int]$Port = 8502,
    [string]$HostAddress = "127.0.0.1",
    [string]$GatewayUrl = "http://127.0.0.1:8000",
    [string]$Provider = ""      # e.g. "openai" to prefer the live AI model
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

if ($HostAddress -notin @("127.0.0.1", "localhost", "::1")) {
    throw "Refusing to expose the Help Desk outside loopback."
}

$python = Join-Path $PWD ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Virtual environment not found. Run .\scripts\setup.ps1 first."
}

$env:SERVICEDESK_GATEWAY_URL = $GatewayUrl
$env:SERVICEDESK_PROVIDER = $Provider

# Its own colours (orange / teal), so it is clearly a different application
# from the gateway's purple operations dashboard.
& $python -m streamlit run servicedesk/app.py `
    --server.address $HostAddress `
    --server.port $Port `
    --server.headless true `
    --browser.gatherUsageStats false `
    --theme.primaryColor "#EA580C" `
    --theme.backgroundColor "#FFF8F1" `
    --theme.secondaryBackgroundColor "#FFEDD5" `
    --theme.sidebar.backgroundColor "#7C2D12" `
    --theme.sidebar.secondaryBackgroundColor "#9A3412" `
    --theme.sidebar.textColor "#FFF7ED" `
    --theme.sidebar.borderColor "#C2410C"
exit $LASTEXITCODE
