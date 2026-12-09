"""Windows compatibility for the teammate pipeline (T/), loaded by Python at start-up via PYTHONPATH.

T runs build wrappers as "./mvnw" / "./gradlew" (dsarp/verify/build.py). On Windows CreateProcess cannot run
those POSIX scripts and raises WinError 2, so every build stage fails on repositories that ship a wrapper
(log4j, struts). This maps them to the wrappers' Windows twins (mvnw.cmd, gradlew.bat) in the process's
working directory, else to mvn/gradle on PATH. Nothing in T is edited; on other platforms this does nothing.
"""
import os
import shutil
import subprocess
import sys

if sys.platform == "win32":
    _TWIN = {"./mvnw": ("mvnw.cmd", "mvn"), "mvnw": ("mvnw.cmd", "mvn"),
             "./gradlew": ("gradlew.bat", "gradle"), "gradlew": ("gradlew.bat", "gradle")}
    _init = subprocess.Popen.__init__

    def _resolve(exe, cwd):
        twin, fallback = _TWIN[exe]
        path = os.path.join(cwd or os.getcwd(), twin)
        return path if os.path.isfile(path) else (shutil.which(fallback) or fallback)

    def _popen(self, args, *a, **kw):
        if isinstance(args, (list, tuple)) and args and isinstance(args[0], str) and args[0] in _TWIN:
            args = [_resolve(args[0], kw.get("cwd"))] + list(args[1:])
        # Text-mode output: a byte the codec cannot decode kills Windows' reader thread silently and leaves
        # stdout None (T's build._run then fails on None + str). Replace such bytes instead.
        if (kw.get("text") or kw.get("universal_newlines") or kw.get("encoding")) and not kw.get("errors"):
            kw["errors"] = "replace"
        return _init(self, args, *a, **kw)

    subprocess.Popen.__init__ = _popen
