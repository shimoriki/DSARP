# Baseline: the teammate pipeline (T/, github.com/indudhara59/DSARP @ b2bbe2e) end to end, its own stages only.
# Usage: run_baseline.ps1 <config-name>   (configs/<name>.yaml)
# Output: C:\Users\Rohit\dsarp-runs\final-e2e\<name>\  (results\report.html, stages.txt, one log per stage)
# Not run: detect (no 'command' entries; detector output is imported by path), review/advise (need an LLM endpoint).
# -From <stage>: start at that stage (earlier outputs kept). -ModelJdk <path>: JDK for the model stage only
# (javac 17 hits an AssertionError in Flow on log4j's sources analysed without libraries).
# -NoTestsModel: T's `model --no-tests` (log4j: javac's Flow analysis asserts on its test sources without libraries, JDK 17 and 26).
param([string]$Name, [string]$From = '', [string]$ModelJdk = '', [switch]$NoTestsModel)
$ErrorActionPreference = 'Continue'
$P = 'C:\Users\Rohit\PycharmProjects\dsarp-final'
$T = "$P\T"
$Cfg = "$P\configs\$Name.yaml"
$Root = "C:\Users\Rohit\dsarp-runs\final-e2e\$Name"
$work = "$Root\work"
$res = "$Root\results"
Set-Location $T          # py -m puts the cwd first, so T's own dsarp package is imported
$env:JAVA_HOME = 'C:\Program Files\Eclipse Adoptium\jdk-17.0.19.10-hotspot'
$env:PATH = "C:\Program Files\Git\usr\bin;$env:JAVA_HOME\bin;C:\Users\Rohit\.m2\wrapper\dists\apache-maven-3.9.8\8fbe43aa8cab8504a064f61871f5c160\bin;$env:PATH"
$env:PYTHONPATH = "$T;$P\compat";$env:PYTHONIOENCODING = 'utf-8'; $env:PYTHONUTF8 = '1'
New-Item -ItemType Directory -Force $Root | Out-Null
# Plain clone first: T's partial clone (--filter=blob:none) fails on Windows (pack rename lock); T skips cloning when .git exists.
$url = (Select-String -Path $Cfg -Pattern '^repo_url: (.+)$').Matches[0].Groups[1].Value
if (-not (Test-Path "$work\$Name\.git")) { git clone -q $url "$work\$Name" *> "$Root\clone.log" }
$stages = @(
  @('checkout',      @('checkout', $Cfg, '--workdir', $work)),
  @('ingest',        @('ingest', $Cfg, '--out', $res)),
  @('model',         @(@('model', $Cfg, '--workdir', $work, '--out', "$res\model", '--ingest', $res) + @(if ($NoTestsModel) { '--no-tests' }))),
  @('triage',        @('triage', $res)),
  @('learn',         @('learn', $res, '--workdir', $work)),
  @('plan',          @('plan', $res, '--groups', '200')),
  @('explain',       @('explain', $res)),
  @('prepare-build', @('prepare-build', $res, '--workdir', $work)),
  # --no-coverage: T's JaCoCo 0.8.12 agent clashes with a project's own JaCoCo agent (commons-parent 0.8.15:
  # "duplicate class definition for java.lang.$JaCoCo", forked JVM dies, 0 tests). T then skips only its
  # "coverage 0" rejection; acceptance otherwise unchanged.
  @('baseline',      @('baseline', $res, '--workdir', $work, '--no-coverage')),
  @('align',         @('align', $res, '--workdir', $work)),
  @('verify',        @('verify', $res, '--workdir', $work)),
  @('loop',          @('loop', $res, '--workdir', $work)),
  @('combine',       @('combine', $res, '--workdir', $work)),
  @('report',        @('report', $res))
)
$skip = [bool]$From
$jdk17 = $env:JAVA_HOME; $path17 = $env:PATH
foreach ($s in $stages) {
  if ($skip -and $s[0] -ne $From) { continue }
  $skip = $false
  if ($ModelJdk -and $s[0] -eq 'model') { $env:JAVA_HOME = $ModelJdk; $env:PATH = "$ModelJdk\bin;$path17" }
  else { $env:JAVA_HOME = $jdk17; $env:PATH = $path17 }
  $t0 = Get-Date
  py -m dsarp.cli @($s[1]) *> "$Root\$($s[0]).log"
  "{0}: exit {1}, {2:n0}s" -f $s[0], $LASTEXITCODE, ((Get-Date) - $t0).TotalSeconds | Tee-Object -Append "$Root\stages.txt"
}
