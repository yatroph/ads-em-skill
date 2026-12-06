# Run a Python script with ADS's bundled Python and the environment ADS and RFPro need.
#   powershell -NoProfile -ExecutionPolicy Bypass -File run_ads.ps1 <script.py> [args...]
# Set HPEESOF_DIR to your ADS install (default: the newest C:\Program Files\Keysight\ADS* or D:\ADS*).
# The licence server comes from ADS_LICENSE_FILE, else from the FLEXlm registry key that Keysight
# License Manager writes, else 27009@localhost.
# Relative paths in the arguments are relative to the scripts folder, where Python runs; scripts that
# take paths resolve them against RUN_ADS_CWD, the folder this was started from.
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Script,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ads = $env:HPEESOF_DIR
if (-not $ads) {
    $ads = @(Get-ChildItem "C:\Program Files\Keysight\ADS*", "D:\ADS*" -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path "$($_.FullName)\tools\python\python.exe" } | Sort-Object Name -Descending |
        Select-Object -First 1 -ExpandProperty FullName)[0]
}
if (-not $ads) { Write-Error "ADS not found: set HPEESOF_DIR to the ADS install folder"; exit 2 }
$env:HPEESOF_DIR = $ads
$env:PATH = "$ads\bin;$env:PATH"
# ADS finds a local licence server by scanning default ports, but the RFPro/xxPro engine
# needs it set explicitly, and it reads EMPRO_LICENSE_FILE, not ADS_LICENSE_FILE.
# FlexNet reads environment variables before the registry, so take the registry's server (as set by
# Keysight License Manager) before falling back to localhost, or a remote server would be overridden.
function Get-FlexlmSetting([string]$Name) {
    foreach ($key in "HKCU:\Software\FLEXlm License Manager", "HKLM:\SOFTWARE\FLEXlm License Manager") {
        $v = (Get-ItemProperty $key -Name $Name -ErrorAction SilentlyContinue).$Name
        if ($v) { return $v }
    }
}
if (-not $env:ADS_LICENSE_FILE) {
    $lic = Get-FlexlmSetting "ADS_LICENSE_FILE"
    $env:ADS_LICENSE_FILE = if ($lic) { $lic } else { "27009@localhost" }
}
if (-not $env:EMPRO_LICENSE_FILE) {
    $lic = Get-FlexlmSetting "EMPRO_LICENSE_FILE"
    $env:EMPRO_LICENSE_FILE = if ($lic) { $lic } else { $env:ADS_LICENSE_FILE }
}
# ADS writes de_sim.cfg and hpeesofsim.cfg into the working directory: run from the script's folder,
# and tell the script where the user was.
$env:RUN_ADS_CWD = (Get-Location -PSProvider FileSystem).Path
$scriptPath = (Resolve-Path $Script).Path
Push-Location (Split-Path $scriptPath)
try { & "$ads\tools\python\python.exe" $scriptPath @Rest } finally { Pop-Location }
exit $LASTEXITCODE
