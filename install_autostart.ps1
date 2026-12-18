$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$cfgPath = Join-Path $root '.venv\pyvenv.cfg'
$homeLine = Get-Content -LiteralPath $cfgPath -Encoding UTF8 | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
if (-not $homeLine) { throw 'home line not found in .venv\pyvenv.cfg' }
$pyHome = ($homeLine -split '=', 2)[1].Trim()
$target = Join-Path $pyHome 'pythonw.exe'
if (-not (Test-Path -LiteralPath $target)) { throw "pythonw.exe not found: $target" }
$startup = [Environment]::GetFolderPath('Startup')
$lnk = Join-Path $startup 'PrivacyGuard.lnk'
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($lnk)
$sc.TargetPath = $target
$sc.Arguments = '"' + (Join-Path $root 'privacy_guard.py') + '" --config "' + (Join-Path $root 'config.json') + '"'
$sc.WorkingDirectory = $root
$sc.WindowStyle = 7
$sc.Description = 'PrivacyGuard - local webcam person-count screen cover'
$sc.Save()
Write-Host "Autostart shortcut created: $lnk"
