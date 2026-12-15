# Add-ons A0-A5, A7, A8 on one finished baseline run: judge (baseline validity, final gates, Designite/Arcan
# confirmation, labels), A7 test-path repair of rejected patches, then facades on accepted API-breaking patches,
# then our planner where T has no plan.
# Usage: run_addons.ps1 <name>     Output: C:\Users\Rohit\dsarp-runs\final-e2e\<name>\results\addons\
param([string]$Name)
$ErrorActionPreference = 'Continue'
$root = "C:\Users\Rohit\dsarp-runs\final-e2e\$Name"
$env:JAVA_HOME = 'C:\Program Files\Eclipse Adoptium\jdk-17.0.19.10-hotspot'
# No Maven on PATH: find_mvn then returns dsarp-unified's bundled tools\apache-maven-*\bin\mvn.cmd as a full
# path. With mvn on PATH it returns bare "mvn", which CreateProcess cannot start on Windows (WinError 2).
$env:PATH = "C:\Program Files\Git\usr\bin;$env:JAVA_HOME\bin;$env:PATH"
# Ours first on the path: `dsarp` here is dsarp-unified's package, never T's.
$env:PYTHONPATH = 'C:\Users\Rohit\PycharmProjects\dsarp-final;C:\Users\Rohit\PycharmProjects\dsarp-unified'
$env:PYTHONIOENCODING = 'utf-8'; $env:PYTHONUTF8 = '1'
Set-Location 'C:\Users\Rohit\PycharmProjects\dsarp-unified'
foreach ($step in @(@('judge', @('-m', 'dsarp_addons.judge', $root)),
                    @('a7', @('-m', 'dsarp_addons.testpath', $root)),
                    @('facades', @('-m', 'dsarp_addons.fallbacks', 'facades', $root)),
                    @('oplanner', @('-m', 'dsarp_addons.fallbacks', 'oplanner', $root)),
                    @('llmplanner', @('-m', 'dsarp_addons.llm_planner', $root)))) {
  $t0 = Get-Date
  py @($step[1]) *> "$root\addons_$($step[0]).log"
  "{0}: exit {1}, {2:n0}s" -f $step[0], $LASTEXITCODE, ((Get-Date) - $t0).TotalSeconds | Tee-Object -Append "$root\addons_stages.txt"
}
