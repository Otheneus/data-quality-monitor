# Daily entry point (used by the scheduled task). Runs the suite against the
# warehouse and appends output to logs\dqmon.log. Exit code: 0 ok, 1 failed, 2 error.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pgBin = if ($env:DQ_PG_BIN) { $env:DQ_PG_BIN } else { "$env:USERPROFILE\tools\pgsql\bin" }
$env:PATH = "$pgBin;$env:PATH"          # libpq for psycopg's pure-Python driver
$env:PSYCOPG_IMPL = 'python'
$env:PYTHONIOENCODING = 'utf-8'
New-Item -ItemType Directory -Force "$root\logs" | Out-Null
$log = "$root\logs\dqmon.log"
"=== $(Get-Date -Format s) ===" | Out-File -Append -Encoding ascii $log

# Start a local PostgreSQL if it is not running, and stop it again afterwards.
# Set DQ_PG_DATA to the data directory; leave it empty when the database runs as a service.
$pgData = if ($env:DQ_PG_DATA) { $env:DQ_PG_DATA } else { "$env:USERPROFILE\tools\pgdata" }
$startedPg = $false
if ((Test-Path "$pgData\PG_VERSION") -and (Test-Path "$pgBin\pg_ctl.exe")) {
    cmd /c "`"$pgBin\pg_ctl.exe`" -D `"$pgData`" status >nul 2>&1"
    if ($LASTEXITCODE -ne 0) {
        cmd /c "`"$pgBin\pg_ctl.exe`" -D `"$pgData`" -l `"$root\logs\postgres.log`" -w start >nul 2>&1"
        "started PostgreSQL" | Out-File -Append -Encoding ascii $log
        $startedPg = $true
    }
}

Push-Location $root
# cmd redirection keeps the log UTF-8 (PowerShell 5.1 redirection would write UTF-16)
cmd /c "`"$root\.venv\Scripts\python.exe`" -m dqmon run --target dw --triggered-by schedule >> `"$log`" 2>&1"
$code = $LASTEXITCODE
Pop-Location

if ($startedPg) {
    cmd /c "`"$pgBin\pg_ctl.exe`" -D `"$pgData`" -w stop >nul 2>&1"
}
exit $code
