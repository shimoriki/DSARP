"""Which plan to verify next: a model of how likely a plan is to be accepted, learnt from earlier verifications.

Verification (build and tests) is the most expensive stage, and a group may be verified with up to
``FALLBACK_PLANS`` further plans when the recommended one does not fully work. The order of those fallbacks
decides how many accepted fixes a run finds in its time. This module learns that order from the verifications
already done (this repository's lessons, and optionally other repositories'):

* **Examples.** Every verified plan (each try of a group) with the outcome *accepted fix* or not, logged by
  :class:`dsarp.lessons.Lessons` under ``ranking``.
* **Features** (:func:`plan_features`), all known before verification: number of steps and the share of each kind
  of step (class moves, member moves, interfaces, deletions, imports), the public API the plan changes and the
  warnings of the checks, the planner's predicted benefit and new smells, its normalised cost, the confidence
  factors (agreement of the planners, test coverage of the changed classes) and the detector smells it removes.
* **Model.** Logistic regression on standardised features (scikit-learn, balanced classes): small and readable,
  like the affinity model. It is used only if it beats chance on data it was not trained on: the mean AUC of a
  5-fold cross-validation grouped by smell group must be at least ``MIN_AUC`` with at least ``MIN_EXAMPLES``
  examples and ``MIN_CLASS`` of each outcome. Otherwise the planner's order is kept unchanged.

The ranking only reorders the fallbacks (:func:`dsarp.verify.run.next_fallback`); the recommended plan is
always verified first and nothing is accepted or rejected because of it. Each try records its
``predicted_acceptance`` so that ``dsarp stats`` can check the predictions against the outcomes.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

KINDS = ("move_class", "move_member", "extract_interface", "delete_member", "remove_unused_import")
FEATURES = ("log_steps",) + tuple(f"share_{k}" for k in KINDS) + (
    "log_api_breaks", "warnings", "made_public", "benefit", "new_smells", "cost_normalised", "agreement",
    "coverage", "coverage_known", "detector_removed", "risky")
MIN_EXAMPLES = 30
MIN_CLASS = 5
MIN_AUC = 0.6


def plan_features(plan: dict) -> dict[str, float]:
    """Features of a plan entry of ``plans.json`` (see the module docstring)."""
    ops = plan.get("operations") or []
    n = max(1, len(ops))
    kinds = [o.get("op") for o in ops]
    chk = plan.get("checks") or {}
    conf = plan.get("confidence") or {}
    cov = conf.get("coverage")
    f = {"log_steps": math.log1p(len(ops))}
    for k in KINDS:
        f[f"share_{k}"] = kinds.count(k) / n
    f.update({"log_api_breaks": math.log1p(float(chk.get("api_breaks") or 0)),
              "warnings": float(chk.get("warnings") or 0) / n,
              "made_public": math.log1p(float(chk.get("made_public") or 0)),
              "benefit": float(plan.get("benefit") or 0),
              "new_smells": float(plan.get("new_smells") or 0),
              "cost_normalised": float(plan.get("cost_normalised") or 0),
              "agreement": float(conf.get("agreement") if conf.get("agreement") is not None else 0.5),
              "coverage": float(cov) if cov is not None else 0.0,
              "coverage_known": 1.0 if cov is not None else 0.0,
              "detector_removed": math.log1p(float((plan.get("detector") or {}).get("removed") or 0)),
              "risky": 1.0 if (chk.get("risky") or plan.get("risky")) else 0.0})
    return f


def _matrix(rows: list[dict]) -> np.ndarray:
    return np.array([[float(r.get(k, 0.0) or 0.0) for k in FEATURES] for r in rows], dtype=float)


class AcceptanceRanker:
    def __init__(self, coef: list[float], intercept: float, mean: list[float], std: list[float], info: dict):
        self.coef, self.intercept = np.array(coef), float(intercept)
        self.mean, self.std = np.array(mean), np.array(std)
        self.info = info

    def predict(self, plan: dict) -> float:
        x = (_matrix([plan_features(plan)])[0] - self.mean) / self.std
        z = float(self.intercept + x @ self.coef)
        return round(1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z)))), 4)

    def as_dict(self) -> dict:
        return {"features": list(FEATURES), "coef": [round(float(c), 5) for c in self.coef],
                "intercept": round(self.intercept, 5), "mean": [float(v) for v in self.mean],
                "std": [float(v) for v in self.std], **self.info}

    @classmethod
    def train(cls, examples: list[dict]) -> tuple["AcceptanceRanker | None", dict]:
        """``examples``: dicts with ``features``, ``accepted`` and ``group_id``. Returns the model (or None, with
        the reason in the information)."""
        ex = [e for e in examples if isinstance(e.get("features"), dict) and e.get("accepted") is not None]
        y = np.array([1 if e["accepted"] else 0 for e in ex])
        info = {"examples": len(ex), "accepted": int(y.sum()) if len(ex) else 0}
        if len(ex) < MIN_EXAMPLES or y.sum() < MIN_CLASS or len(ex) - y.sum() < MIN_CLASS:
            info["used"] = False
            info["why"] = (f"too few verified plans to learn from ({len(ex)} examples, {info['accepted']} accepted; "
                           f"needs {MIN_EXAMPLES} with at least {MIN_CLASS} of each outcome)")
            return None, info
        from sklearn.linear_model import LogisticRegression
        from sklearn.metrics import roc_auc_score
        from sklearn.model_selection import GroupKFold
        X = _matrix([e["features"] for e in ex])
        groups = np.array([str(e.get("group_id", i)) for i, e in enumerate(ex)])
        mean, std = X.mean(axis=0), X.std(axis=0)
        std[std == 0] = 1.0
        Z = (X - mean) / std
        aucs = []
        k = min(5, len(set(groups)))
        if k >= 2:
            for tr, te in GroupKFold(n_splits=k).split(Z, y, groups):
                if len(set(y[tr])) < 2 or len(set(y[te])) < 2:
                    continue
                m = LogisticRegression(class_weight="balanced", max_iter=1000).fit(Z[tr], y[tr])
                aucs.append(roc_auc_score(y[te], m.predict_proba(Z[te])[:, 1]))
        auc = float(np.mean(aucs)) if aucs else None
        info["cv_auc"] = round(auc, 3) if auc is not None else None
        if auc is None or auc < MIN_AUC:
            info["used"] = False
            info["why"] = ("the model does not predict acceptance on held-out groups better than "
                           f"AUC {MIN_AUC} (AUC {info['cv_auc']}): the planner's order is kept")
            return None, info
        m = LogisticRegression(class_weight="balanced", max_iter=1000).fit(Z, y)
        info["used"] = True
        return cls(list(m.coef_[0]), float(m.intercept_[0]), list(mean), list(std), info), info


def examples_from(folders: list[str | Path]) -> list[dict]:
    """The ranking examples logged in the lessons of these result folders (``<results>/lessons/lessons*.json``)."""
    out = []
    for folder in folders:
        folder = Path(folder)
        lessons = folder / "lessons" if (folder / "lessons").is_dir() else folder
        for f in sorted(lessons.glob("lessons*.json")):
            try:
                d = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            out += [{**e, "repository": folder.name} for e in d.get("ranking", [])]
    return out
