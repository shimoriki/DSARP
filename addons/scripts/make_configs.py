"""Write one T-pipeline config per repository into configs/.

Smell mix (9 repos): same commits and Arcan exports as the 300-smell trials.
log4j, struts: T's own pinned commits with the April Arcan + Designite (Enterprise) output.
Detector paths are absolute, which T's config loader accepts as-is.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIX = {
    "apache-commons-cli": "afb0fd148517b1bf8316ebbc44ec9ec8b201452a",
    "apache-commons-collections": "940edc77bb7a90ee564621cc6c362d4f743f56f0",
    "apache-commons-compress": "69a29b75922f7e525412dc6b7454b70d1f2be2bd",
    "apache-commons-csv": "673123864d868bc204fca916f284d301e046f555",
    "apache-commons-io": "797ae600c80b69967f703c2165866b656ed8e808",
    "apache-commons-lang": "5fd73e2d57b4a0be343b880e520237137c1283c2",
    "apache-commons-text": "79083a00a3c593592a42dd975b6e9ed27e35179a",
    "apache-commons-validator": "0b9d5dc6f6fff4f0f692c3a1b79a0f27f1ebc943",
    "apache-pdfbox": "bf37c60dfa43cb9fb21497b44a667d091d809084",
}
REPOS = "C:/Users/Rohit/PycharmProjects/dsarp-project/data/raw/repos"
ARCAN = "C:/Users/Rohit/dsarp-runs/arcan-trials"
DESIGNITE = "C:/Users/Rohit/dsarp-runs/final-e2e/designite"
APRIL ="C:/Users/Rohit/PycharmProjects/dsarp-project/DSARP dataset"
BIG = {
    "log4j": ("https://github.com/apache/logging-log4j2", "4f474b32751f4ccad67424ca585612584440cd63",
              "Arcan/Loggin_log4j", "Designite/logging_log4j"),
    "struts": ("https://github.com/apache/struts", "d59aea5f5d6099ba09e894cb8810e00a37e112b1",
               "Arcan/Struts", "Designite/struts"),
}


def config(name, url, commit, detectors):
    lines = [f"name: {name}", f"repo_url: {url}", f"commit: {commit}", "language: java",
             "build: maven", "detectors:"]
    for tool, path in detectors:
        lines += [f"  - tool: {tool}", f'    path: "{path}"']
    return "\n".join(lines + ["protected_api: []", ""])


def main():
    out = ROOT / "configs"
    out.mkdir(exist_ok=True)
    for name, commit in MIX.items():
        # Designite primary (run at the pinned commit by scripts/designite_inputs.ps1), Arcan secondary.
        text = config(name, f"{REPOS}/{name}", commit, [("designite", f"{DESIGNITE}/{name}"),
                                                        ("arcan", f"{ARCAN}/{name}/arcan2")])
        (out / f"{name}.yaml").write_text(text, encoding="utf-8")
    for name, (url, commit, arcan, designite) in BIG.items():
        text = config(name, url, commit, [("designite", f"{APRIL}/{designite}"), ("arcan", f"{APRIL}/{arcan}")])
        (out / f"{name}.yaml").write_text(text, encoding="utf-8")
    print("\n".join(sorted(p.name for p in out.glob("*.yaml"))))


if __name__ == "__main__":
    main()
