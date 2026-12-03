"""Studi: seberapa baik surrogate memprediksi fitness aktual?

Membandingkan tiga cara menebak panjang aktual dari est_length:
  raw   : pakai est_length apa adanya (surrogate bawaan SDK)
  calib : est / median_r(bin), bin = peringkat task dalam instance (model calibration.json)
  mean  : est * E[1/r | bin] (koreksi berbasis rata-rata, bukan median)

Untuk tiap public instance: bangkitkan schedule acak di sekitar heuristik (perturbasi), hitung
korelasi Spearman antara fitness surrogate dan fitness oracle aktual. Makin tinggi makin bisa dipercaya.

    python tools/surrogate_study.py
"""
import json
import sys
from pathlib import Path

import numpy as np

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
from soka.instance import Instance  # noqa: E402
from soka.oracle import Oracle  # noqa: E402

T = np.array(json.loads((KIT / "calibration.json").read_text())["estimate_error"]["conditional_table"]["values"])


def calib_lengths(est, stat="median"):
    n = len(est)
    if stat == "median":
        f = 1.0 / T[:, 25]
    else:
        f = (1.0 / T).mean(axis=1)
    hat = est.astype(float).copy()
    for _ in range(10):  # fixed point: bin ditentukan peringkat panjang (tebakan) aktual
        rk = np.argsort(np.argsort(hat)) / n
        b = np.minimum((rk * 20).astype(int), 19)
        hat = est * f[b]
    return hat


def bayes_lengths(est, iters=3, bw=0.06, stat="mean"):
    """Posterior E[aktual | est] dengan prior = distribusi empiris tebakan aktual (dekonvolusi iteratif).

    Likelihood: r = est/act ~ distribusi kuantil baris tabel untuk bin peringkat act dalam instance.
    Densitas log r di-smooth Gaussian (bw) dari 51 kuantil.
    """
    n = len(est)
    logT = np.log(T)  # 20 x 51
    prior = est.astype(float).copy()
    for _ in range(iters):
        cand = np.sort(prior)  # kandidat nilai aktual (n)
        cbin = np.minimum((np.arange(n) / n * 20).astype(int), 19)
        # log r untuk tiap (task i, kandidat c): log est_i - log c
        lr = np.log(est)[:, None] - np.log(cand)[None, :]  # n x n
        rows = logT[cbin]  # n x 51
        # densitas: rata-rata kernel di atas 51 kuantil baris bin kandidat
        dens = np.zeros_like(lr)
        for q in range(rows.shape[1]):
            dens += np.exp(-0.5 * ((lr - rows[:, q][None, :]) / bw) ** 2)
        w = dens + 1e-300
        w /= w.sum(axis=1, keepdims=True)
        if stat == "mean":
            post = w @ cand
        else:  # posterior median
            cw = np.cumsum(w, axis=1)
            post = cand[np.argmax(cw >= 0.5, axis=1)]
        prior = post
    return prior


def spearman(x, y):
    rx = np.argsort(np.argsort(x))
    ry = np.argsort(np.argsort(y))
    return float(np.corrcoef(rx, ry)[0, 1])


def edd_mct(inst, L):
    n, m = inst.n, inst.m
    mips, pes = inst.mips_nominal, inst.pes
    elig = inst.eligible()
    free = [[0.0] * int(pes[j]) for j in range(m)]
    order = np.argsort(inst.deadline)
    a = np.zeros(n, dtype=int)
    for i in order:
        best, bt = 0, np.inf
        for j in np.flatnonzero(elig[i]):
            t = min(free[j]) + L[i] / mips[j]
            if t < bt:
                best, bt = j, t
        k = free[best].index(min(free[best]))
        free[best][k] = bt
        a[i] = best
    return a


def main():
    rng = np.random.default_rng(0)
    for pub in sorted((KIT / "instances").glob("P-*.json")):
        if pub.name.endswith(".oracle.json"):
            continue
        inst = Instance.load(pub)
        est = inst.est_length.astype(float)
        act = inst.true_lengths().astype(float)
        variants = {"raw": est, "calib": calib_lengths(est),
                    "bayes1": bayes_lengths(est, iters=1), "bayes3": bayes_lengths(est, iters=3),
                    "bmed": bayes_lengths(est, iters=1, stat="median")}
        true_o = Oracle(inst, use_true=True)
        sur = {}
        for k, L in variants.items():
            o = Oracle(inst, use_true=False)
            o.L = L
            sur[k] = o
        base = edd_mct(inst, est)
        prio = inst.deadline
        elig = inst.eligible()
        F = {k: [] for k in ["true", *variants]}
        for s in range(300):
            a = base.copy()
            nmv = rng.integers(1, max(2, inst.n // 10))
            for i in rng.choice(inst.n, nmv, replace=False):
                a[i] = rng.choice(np.flatnonzero(elig[i]))
            F["true"].append(true_o.fitness(a, prio))
            for k in variants:
                F[k].append(sur[k].fitness(a, prio))
        logerr = {k: float(np.mean(np.abs(np.log(L / act)))) for k, L in variants.items()}
        print(f"{inst.id}:  " + "  ".join(
            f"{k}: rho={spearman(F[k], F['true']):.3f} |log err|={logerr[k]:.3f} bias={np.mean(F[k])-np.mean(F['true']):+.3f}"
            for k in variants))


if __name__ == "__main__":
    main()
