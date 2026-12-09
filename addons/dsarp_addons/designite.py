"""Add-on A2, Designite side: run DesigniteJava on a tree and read its architecture smells.

A run that the licence or the trial cap refused writes header-only CSVs and exits 0; that is
reported as None (unavailable), never as "no smells" -- see smell_reduction.trial_limit_hit.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from dsarp.experiments.smell_reduction import designite_health, designite_jar, trial_limit_hit
from dsarp.tools.arcan_runner import jdk_home_for

from .outcomes import read_csv


def rows_from(out_dir: Path) -> Optional[List[Dict[str, str]]]:
    f = Path(out_dir) / "ArchitectureSmells.csv"
    if not f.is_file() or trial_limit_hit(out_dir):
        return None
    return read_csv(f)


def run(tree: Path, out_dir: Path, timeout: int = 7200) -> Optional[List[Dict[str, str]]]:
    jar, jdk = designite_jar(), jdk_home_for("26", "25", "24", "23", "22")
    if not jar or not jdk:
        return None
    shutil.rmtree(out_dir, ignore_errors=True)
    Path(out_dir).mkdir(parents=True)
    try:
        subprocess.run([str(Path(jdk) / "bin" / "java"), "-jar", str(jar), "-i", str(tree), "-o", str(out_dir)],
                       capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return rows_from(out_dir)


def healthy(work: Path) -> Dict[str, object]:
    """Licence and determinism check on the canary repo (one known alpha <-> beta cycle)."""
    canary = Path(r"C:\Users\Rohit\PycharmProjects\dsarp-unified\data\samples\mini-java-repo")
    return designite_health(Path(work), canary=canary)
