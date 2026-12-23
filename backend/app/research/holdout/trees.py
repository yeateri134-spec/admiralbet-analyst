"""Tree models as plain arrays.

A locked model has to give the same number in two years. XGBoost, LightGBM, CatBoost and scikit-learn change between versions and
two of them are not part of the app, so the fitted trees are stored as arrays and evaluated here with numpy only. One node format
for all four libraries: go left when x[feature] <= threshold. `export` checks the arrays against the library's own prediction."""
from __future__ import annotations

import json

import numpy as np

F32 = {"xgb", "catboost", "forest"}                  # these libraries compare 32-bit features


def _pack(trees: list[dict], K: int) -> dict:
    """trees: feature, thr, left, right (node numbers inside the tree, -1 at a leaf), value (nodes, K)."""
    start = np.cumsum([0] + [len(t["feature"]) for t in trees])
    shift = lambda key: np.concatenate([np.where(t["left"] < 0, -1, t[key] + s) for t, s in zip(trees, start)])
    return {"root": start[:-1].astype(np.int32), "feature": np.concatenate([t["feature"] for t in trees]).astype(np.int16),
            "thr": np.concatenate([t["thr"] for t in trees]).astype(np.float64), "left": shift("left").astype(np.int32),
            "right": shift("right").astype(np.int32),
            "value": np.concatenate([t["value"].reshape(-1, K) for t in trees]).astype(np.float64)}


def _xgb(m, K: int) -> dict:
    model = json.loads(bytes(m.save_raw("json")))["learner"]["gradient_booster"]["model"]
    out = []
    for t, k in zip(model["trees"], model["tree_info"]):
        left, right = np.array(t["left_children"]), np.array(t["right_children"])
        cond = np.array(t["split_conditions"], dtype=np.float32)
        value = np.zeros((len(left), K))
        value[left < 0, k] = cond[left < 0]
        out.append({"feature": np.array(t["split_indices"]), "left": left, "right": right, "value": value,
                    "thr": np.nextafter(cond, np.float32(-np.inf)).astype(float)})      # x < c  is  x <= next smaller number
    return _pack(out, K)


def _lgbm(m, K: int) -> dict:
    out = []
    for i, t in enumerate(m.dump_model()["tree_info"]):
        f, thr, left, right, val = [], [], [], [], []

        def walk(q) -> int:
            j = len(f)
            for a, v in ((f, 0), (thr, 0.0), (left, -1), (right, -1), (val, np.zeros(K))):
                a.append(v)
            if "leaf_value" in q:
                val[j][i % K] = q["leaf_value"]
            else:
                if q["decision_type"] != "<=":
                    raise ValueError(q["decision_type"])
                f[j], thr[j] = q["split_feature"], q["threshold"]
                left[j] = walk(q["left_child"])
                right[j] = walk(q["right_child"])
            return j
        walk(t["tree_structure"])
        out.append({"feature": np.array(f), "thr": np.array(thr), "left": np.array(left), "right": np.array(right), "value": np.array(val)})
    return _pack(out, K)


def _catboost(m, K: int) -> dict:
    import os
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        m.save_model(os.path.join(d, "m.json"), format="json")
        with open(os.path.join(d, "m.json"), encoding="utf-8") as fh:
            j = json.load(fh)
    scale, bias = m.get_scale_and_bias()
    out = []
    for t in j["oblivious_trees"]:
        sp = t.get("splits") or []
        D, leaves = len(sp), np.array(t["leaf_values"], dtype=float).reshape(-1, K) * scale
        n = 2 ** (D + 1) - 1                          # a full binary tree: node i has the children 2i+1 and 2i+2
        f, thr, left, right, val = np.zeros(n, int), np.zeros(n), np.full(n, -1), np.full(n, -1), np.zeros((n, K))
        for i in range(n):
            depth = int(np.log2(i + 1))
            if depth < D:
                f[i], thr[i], left[i], right[i] = sp[depth]["float_feature_index"], sp[depth]["border"], 2 * i + 1, 2 * i + 2
            else:                                     # bit k of the leaf number: x > border at split k
                path = i + 1 - 2 ** D
                val[i] = leaves[sum(((path >> (D - 1 - k)) & 1) << k for k in range(D))]
        out.append({"feature": f, "thr": thr, "left": left, "right": right, "value": val})
    b = np.zeros(K) + np.asarray(bias, dtype=float)
    if np.any(b):
        out.append({"feature": np.zeros(1, int), "thr": np.zeros(1), "left": np.array([-1]), "right": np.array([-1]), "value": b[None]})
    return _pack(out, K)


def _forest(m, K: int) -> dict:
    out = []
    for e in m.estimators_:
        t = e.tree_
        v = t.value[:, 0, :]
        out.append({"feature": np.maximum(t.feature, 0), "thr": t.threshold, "left": t.children_left, "right": t.children_right,
                    "value": np.where((t.children_left < 0)[:, None], v / v.sum(1, keepdims=True), 0.0)})
    return _pack(out, K)


CONVERT = {"xgb": _xgb, "lgbm": _lgbm, "catboost": _catboost, "forest": _forest}


def raw(A: dict, X: np.ndarray, kind: str) -> np.ndarray:
    """Sum of the leaf values of all trees, one row per match."""
    if not np.isfinite(X).all():
        raise ValueError("the locked tree models need complete features")
    X = np.asarray(X, dtype=float)
    if kind in F32:
        X = X.astype(np.float32).astype(float)
    out, rows = np.zeros((len(X), A["value"].shape[1])), np.arange(len(X))
    for r in A["root"]:
        node = np.full(len(X), r)
        while True:
            inner = A["left"][node] >= 0
            if not inner.any():
                break
            go = X[rows, A["feature"][node]] <= A["thr"][node]
            node = np.where(inner, np.where(go, A["left"][node], A["right"][node]), node)
        out += A["value"][node]
    return out


def predict(A: dict, X: np.ndarray, kind: str) -> np.ndarray:
    s = raw(A, X, kind)
    if kind == "forest":
        return s / len(A["root"])
    p = np.exp(s - s.max(1, keepdims=True))
    return p / p.sum(1, keepdims=True)


def export(kind: str, m, X_check: np.ndarray, native: np.ndarray, tol: float = 1e-5) -> dict:
    """The arrays, or an error when they do not reproduce the library's own probabilities on X_check."""
    A = CONVERT[kind](m, native.shape[1])
    gap = float(np.abs(predict(A, X_check, kind) - native).max())
    if gap > tol:
        raise ValueError(f"{kind}: arrays differ from the library by {gap:.2e}")
    return A
