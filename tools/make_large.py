"""Bangkitkan instance uji n=1000, m=64 (mirip ukuran hidden H-G3/H-R3/H-S3) dari task public instance.

    python tools/make_large.py            # -> instances_large/L-G-N.json, L-S-T.json, L-R-T.json (+ .oracle.json)
    python tools/bench.py <solver> --inst-dir instances_large -i L-G-N L-S-T L-R-T -s 1

Hanya untuk uji WAKTU/STATUS (TLE, RE) dan skala. Anchor di sini perkiraan kasar (A1 = EDD-MCT, dst.),
jadi Q/nilai dari instance ini TIDAK sebanding dengan server.
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "kit"
sys.path.insert(0, str(KIT))
from soka.instance import Instance, make_limits  # noqa: E402
from soka.oracle import Oracle  # noqa: E402
from soka.vmconfig import make_vms  # noqa: E402

SPECS = [("L-G-N", ["P-G-N", "P-G-T"], "normal"), ("L-S-T", ["P-S-N", "P-S-T"], "tight"),
         ("L-R-T", ["P-R-T", "P-R-N"], "tight")]


def edd_mct_fit(inst):
    o = Oracle(inst, use_true=True)
    free = [[0.0] * int(p) for p in inst.pes]
    a = np.zeros(inst.n, dtype=int)
    elig = inst.eligible()
    for i in np.argsort(inst.deadline, kind="stable"):
        best, bt = 0, np.inf
        for j in np.flatnonzero(elig[i]):
            t = min(free[j]) + inst.est_length[i] / inst.mips_nominal[j]
            if t < bt:
                best, bt = j, t
        free[best][free[best].index(min(free[best]))] = bt
        a[i] = best
    r = o.evaluate(a, inst.deadline, detail=False)
    return r.fitness, r.metrics


def main():
    out = ROOT / "instances_large"
    rng = np.random.default_rng(7)
    for iid, srcs, tier in SPECS:
        est, act, ram = [], [], []
        for s in srcs:
            src = Instance.load(KIT / "instances" / f"{s}.json")
            est += src.est_length.tolist()
            act += src.true_lengths().tolist()
            ram += src.ram_req.tolist()
        idx = rng.permutation(len(est))[:1000]
        inst = Instance(id=iid, family=iid.split("-")[1], vms=make_vms(64),
                        est_length=np.array(est)[idx], ram_req=np.array(ram)[idx], length=np.array(act)[idx])
        inst.limits = make_limits(1000, tier)
        inst.compute_bounds()
        mn = inst.bounds["makespan_norm"]
        inst.deadline = inst.est_length / inst.mips_nominal.mean() + rng.uniform(0.15, 1.0, inst.n) * mn
        f1, met = edd_mct_fit(inst)
        sla = met.get("sla", 0.0)
        extra = {"anchors": {"A0": 2.2 * f1, "A1": f1, "A2": 0.92 * f1, "A3": 0.86 * f1},
                 "compliance_refs": {"R0": 6 * sla, "R1": sla, "Rbest": 0.1 * sla}}
        inst.save(out, extra)
        print(iid, f"n={inst.n} m={inst.m} budget={inst.limits['budget_fe']} cpu={inst.limits['cpu_time_limit_s']}s "
              f"EDD-MCT fitness={f1:.4f}")


if __name__ == "__main__":
    main()
