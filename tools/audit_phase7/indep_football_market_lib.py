import numpy as np
from scipy.optimize import brentq
def power(o):
    q = 1 / np.asarray(o, float); k = brentq(lambda k: (q ** k).sum() - 1, 1e-6, 50); return q ** k
def ll(P, y):
    return -np.log(np.clip(P[np.arange(len(y)), y], 1e-15, 1))
def book(d, cols, fn):
    P = np.full((len(d), 3), np.nan)
    if not all(c in d for c in cols):
        return P
    for i, v in enumerate(d[cols].to_numpy(float)):
        if np.all(np.isfinite(v)) and np.all(v > 1):
            P[i] = fn(v)
    return P
