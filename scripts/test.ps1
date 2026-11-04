param(
    [switch]$Live
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '..\.venv310\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "Expected Python environment at $python"
}
if ($Live) {
    & $python (Join-Path $PSScriptRoot 'http_integration_check.py')
} else {
    & $python -m pytest
}
exit $LASTEXITCODE
