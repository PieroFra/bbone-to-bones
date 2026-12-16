# run_gates.ps1 - 4 Gate comuni su BBone to Bones
param([string]$BlenderBin = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $PSScriptRoot 'find_blender.ps1')
$install = Get-BlenderInstall $BlenderBin
if (-not $install -or [string]::IsNullOrWhiteSpace($install.BlenderExe)) { throw 'BLENDER_NOT_FOUND' }
$blender = $install.BlenderExe
$py = $install.BlenderPython
Write-Host "Gate run: blender=$blender"
# Gate 1 py_compile
Write-Host '=== GATE 1: py_compile ==='
$pyFiles = @(
  (Join-Path $root '__init__.py'),
  (Join-Path $root 'core\__init__.py'),
  (Join-Path $root 'core\segments.py'),
  (Join-Path $root 'core\revert.py'),
  (Join-Path $root 'core\weights.py'),
  (Join-Path $root 'core\bake.py'),
  (Join-Path $root 'core\export.py'),
  (Join-Path $root 'core\diagnostics.py')
) + @(Get-ChildItem (Join-Path $root 'ui\*.py') | ForEach-Object { $_.FullName })
& $py -m py_compile $pyFiles
if ($LASTEXITCODE -ne 0) { throw "GATE1_FAIL" }
Write-Host "GATE1_OK | py_compile files=$($pyFiles.Count)"
# Gate 1b versioni
Write-Host '=== GATE 1b: check_versions ==='
& $py (Join-Path $PSScriptRoot 'check_versions.py')
if ($LASTEXITCODE -ne 0) { throw 'VERSION_FAIL' }
# Gate 1c hardcoded
Write-Host '=== GATE 1c: hardcoded_paths ==='
& $py (Join-Path $PSScriptRoot 'hardcoded_paths.py') --root $root
if ($LASTEXITCODE -ne 0) { throw 'HARDCODED_FAIL' }
# Gate 2 suite: every suite in tests/ runs here. The expected total is not
# written by hand: each verdict must be internally consistent
# (passati + falliti = totale) and the overall count must have failed=0.
# The numbers quoted in AGENTS.md and README.md come from this log.
Write-Host '=== GATE 2: suite ==='
$suites = @(
  'tests\test_export_sanitizer_suite.py',
  'tests\test_adaptive_lod_suite.py',
  'tests\run.py',
  'tests\test_revert_suite.py',
  'tests\test_core_segments_revert_suite.py',
  'tests\test_core_weights_bake_suite.py',
  'tests\test_core_export_suite.py',
  'tests\test_ui_operators_suite.py',
  'tests\test_addon_meta_suite.py',
  'tests\test_zip_install_suite.py',
  'tests\test_v030.py',
  'tests\test_chain_length_suite.py',
  'tests\test_export_copy_non_destructive_suite.py',
  'tests\test_revert_all_actions_suite.py',
  'tests\test_check_rig_suite.py',
  'tests\test_preflight_suite.py',
  'tests\test_compat_suite.py',
  'tests\test_bug_hunt_suite.py'
)
$totalPassed = 0; $totalFailed = 0
foreach ($s in $suites) {
  $prevEA = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $out = & $blender -b -noaudio --python (Join-Path $root $s) 2>&1
    $suiteExit = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prevEA
  }
  $verdict = $out | Select-String 'RISULTATO passati=' | Select-Object -Last 1
  Write-Host "$s => $($verdict.Line)"
  if ($suiteExit -ne 0) { throw "GATE2_FAIL | $s exit=$suiteExit" }
  if ($verdict.Line -match 'passati=(\d+) falliti=(\d+) totale=(\d+)') {
    $p = [int]$Matches[1]; $f = [int]$Matches[2]; $t = [int]$Matches[3]
    if ($p + $f -ne $t) { throw "GATE2_FAIL | $s inconsistent verdict: $p + $f != $t" }
    $totalPassed += $p; $totalFailed += $f
  }
  else { throw "GATE2_FAIL | $s no verdict" }
}
Write-Host "GATE2 totals suites=$($suites.Count) passed=$totalPassed failed=$totalFailed"
if ($totalFailed -ne 0) { throw "GATE2_FAIL | failed=$totalFailed" }
Write-Host 'GATE2_OK'
# Gate 2b UI probe: the Sidebar labels are measured with blf in a real window
# and the screenshots are validated by ui_math_check.py (flagged=0 required).
Write-Host '=== GATE 2b: UI probe ==='
$probe = Join-Path $PSScriptRoot 'btob_ui_probe.py'
$uiCheck = Join-Path $PSScriptRoot 'ui_math_check.py'
$outDir = Join-Path $env:TEMP 'btob_gui'
$prevEA = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
  $probeOut = & $blender --factory-startup --no-window-focus --python $probe 2>&1
  $probeExit = $LASTEXITCODE
} finally {
  $ErrorActionPreference = $prevEA
}
$probeOut | Select-String 'UI_SUMMARY' | ForEach-Object { Write-Host $_.Line }
if ($probeExit -ne 0) { throw "GATE2B_FAIL | probe exit=$probeExit" }
$summaryLines = @($probeOut | Select-String 'UI_SUMMARY .*flagged=0')
if ($summaryLines.Count -lt 2) { throw 'GATE2B_FAIL | UI_SUMMARY flagged=0 missing (it and en)' }
& $py $uiCheck $outDir
if ($LASTEXITCODE -ne 0) { throw 'GATE2B_FAIL | ui_math_check' }
Write-Host 'GATE2B_OK'
# Gate 3/4 packaging + install + audit
Write-Host '=== GATE 3/4: packaging + install + audit ==='
$pkg = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'scripts\package_release.ps1') -OutputDir dist -BlenderBin $blender 2>&1
$pkg | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) { throw 'GATE34_BUILD_FAIL' }
$zip = Get-ChildItem (Join-Path $root 'dist\bbone_to_bones-*.zip') | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $zip) { throw 'GATE34_FAIL | zip missing' }
& $py (Join-Path $PSScriptRoot 'install_isolated.py') --zip $zip.FullName --blender $blender
if ($LASTEXITCODE -ne 0) { throw 'GATE3_FAIL' }
& $py (Join-Path $PSScriptRoot 'audit_zip.py') $zip.FullName
if ($LASTEXITCODE -ne 0) { throw 'GATE4_FAIL' }
Write-Host "ALL_GATES_OK | zip=$($zip.Name)"
exit 0
