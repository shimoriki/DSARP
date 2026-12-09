# Designite (licensed Professional 2.9.1) on each smell-mix repo at its pinned commit, so T ingests it by `path`
# (T's own `detect` stage cannot run on Windows: shlex strips the backslashes of {repo}).
# Output: C:\Users\Rohit\dsarp-runs\final-e2e\designite\<name>\  (sources in ...\designite-src\<name>)
$ErrorActionPreference = 'Continue'
$java = 'C:\Program Files\Java\jdk-26.0.1\bin\java.exe'
$jar = 'C:\Users\Rohit\PycharmProjects\dsarp-project\tools\DesigniteJava.jar'
$base = 'C:\Users\Rohit\dsarp-runs\final-e2e'
foreach ($cfg in Get-ChildItem C:\Users\Rohit\PycharmProjects\dsarp-final\configs\apache-*.yaml) {
  $name = $cfg.BaseName
  $url = (Select-String -Path $cfg.FullName -Pattern '^repo_url: (.+)$').Matches[0].Groups[1].Value
  $commit = (Select-String -Path $cfg.FullName -Pattern '^commit: (.+)$').Matches[0].Groups[1].Value
  $src = "$base\designite-src\$name"; $out = "$base\designite\$name"
  if (Test-Path "$out\ArchitectureSmells.csv") { "${name}: done earlier"; continue }
  if (-not (Test-Path "$src\.git")) { git clone -q $url $src }
  git -C $src checkout -q --force $commit
  Remove-Item $out -Recurse -Force -ErrorAction SilentlyContinue   # Designite refuses a non-empty output folder
  New-Item -ItemType Directory -Force $out | Out-Null
  & $java -jar $jar -i $src -o $out *> "$out.log"
  $rows = (Get-Content "$out\ArchitectureSmells.csv" -ErrorAction SilentlyContinue | Measure-Object -Line).Lines - 1
  $bad = Select-String -Path "$out\DesigniteLog*.txt" -Pattern 'trial version|crossed the threshold|validation unsuccessful' -Quiet
  "{0}: architecture rows {1}, refused {2}" -f $name, $rows, $bad
}
