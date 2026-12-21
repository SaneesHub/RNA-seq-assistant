# Record host RAM alongside the WSL measurement. Invoke from the checkout root.
param(
    [Parameter(Mandatory)][ValidatePattern('^m52[a-z0-9_-]*$')][string]$Project,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{32}$')][string]$Run,
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9_-]+$')][string]$Label,
    [switch]$WithholdSheet
)
$ErrorActionPreference = 'Stop'
$root = Join-Path (Get-Location) '.runtime/m52'
New-Item -ItemType Directory -Force -Path $root | Out-Null
$hostCsv = Join-Path $root "$Label-host.csv"
if ((Test-Path -LiteralPath $hostCsv) -or (Test-Path -LiteralPath (Join-Path $root $Label))) {
    throw 'Choose an unused measurement label'
}
$job = Start-Job -ArgumentList $hostCsv -ScriptBlock {
    param($path)
    'utc,total_B,used_B,free_B' | Set-Content -LiteralPath $path -Encoding ascii
    while ($true) {
        $info = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $free = [long]$info.FreePhysicalMemory * 1024
        $total = [long]$info.TotalVisibleMemorySize * 1024
        "$([datetime]::UtcNow.ToString('o')),$total,$($total-$free),$free" |
            Add-Content -LiteralPath $path -Encoding ascii
        Start-Sleep -Seconds 4
    }
}
try {
    for ($i=0; $i -lt 100; $i++) {
        if ((Test-Path -LiteralPath $hostCsv) -and (Get-Content -LiteralPath $hostCsv).Length -ge 2) {
            break
        }
        Start-Sleep -Milliseconds 100
    }
    if ($i -eq 100) { throw 'Windows RAM sampler unavailable' }
    $options = @()
    if ($WithholdSheet) { $options += '--withhold-sheet' }
    wsl.exe -d Ubuntu-24.04 --exec bash -lc 'set -e; source scripts/env.sh; export PYTHONPATH=$PWD/src; python tests/acceptance/m52.py "$@"' -- $Project $Run ".runtime/m52/$Label" @options
    if ($LASTEXITCODE -ne 0) { throw 'Check the study status and measurement directory' }
}
finally {
    Stop-Job -Job $job
    Receive-Job -Job $job
    Remove-Job -Job $job
}
