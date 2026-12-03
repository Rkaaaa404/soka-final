"""Analisis public instance: pola galat estimasi (aktual / estimasi), MIPS aktual, deadline, cost cap.

    python tools/analyze_instances.py

Hanya untuk riset kelompok (data .oracle.json TIDAK ada saat run di server).
"""
import json
import sys
from pathlib import Path

import numpy as np

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
from soka.instance import Instance  # noqa: E402
from soka.oracle import Oracle  # noqa: E402


def main():
    for pub in sorted((KIT / "instances").glob("P-*.json")):
        if pub.name.endswith(".oracle.json"):
            continue
        inst = Instance.load(pub)
        est = inst.est_length.astype(float)
        act = inst.true_lengths().astype(float)
        r = act / est
        print(f"\n=== {inst.id}  family={inst.family}  n={inst.n} m={inst.m}  limits={inst.limits.get('budget_fe')}FE "
              f"cpu={inst.limits.get('cpu_time_limit_s')}s")
        print(f"  constraints={inst.constraints}  bounds={inst.bounds}")
        types = {}
        for v in inst.vms:
            types[v['type']] = types.get(v['type'], 0) + 1
        print(f"  VM types={types}")
        if inst.mips_actual is not None:
            dm = inst.mips_actual / inst.mips_nominal - 1
            print(f"  MIPS aktual vs nominal: min={dm.min():+.3f} max={dm.max():+.3f}")
        else:
            print("  MIPS aktual = nominal")
        print(f"  ratio aktual/est: mean={r.mean():.3f} median={np.median(r):.3f} "
              f"p10={np.percentile(r,10):.3f} p90={np.percentile(r,90):.3f}  sum(act)/sum(est)={act.sum()/est.sum():.3f}")
        q = np.quantile(est, [0, .25, .5, .75, 1])
        for lo, hi in zip(q[:-1], q[1:]):
            mk = (est >= lo) & (est <= hi)
            print(f"    est in [{lo:9.0f},{hi:9.0f}]  median ratio={np.median(r[mk]):.3f}  mean={r[mk].mean():.3f}")
        rr = np.array([t.get('ram_req_mb', 0) for t in json.loads(pub.read_text())['tasks']])
        print(f"  RAM req unik={sorted(set(rr.tolist()))}  VM RAM={sorted(set(int(v['ram_mb']) for v in inst.vms))}")
        if inst.deadline is not None:
            slack = inst.deadline - est / inst.mips_nominal.mean()
            print(f"  deadline: min={inst.deadline.min():.1f} median={np.median(inst.deadline):.1f} "
                  f"max={inst.deadline.max():.1f}  slack/Mn median={np.median(slack)/inst.bounds['makespan_norm']:.2f}")
        pub_d = json.loads(pub.read_text())
        print(f"  anchors={ {k: round(v,4) for k,v in pub_d['anchors'].items()} }  refs={pub_d['compliance_refs']}")
        print(f"  meta={pub_d.get('meta')}")


if __name__ == "__main__":
    main()
