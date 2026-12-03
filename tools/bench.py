"""Bench kelompok: jalankan satu solver di semua public instance x beberapa seed, hitung nilai seperti server.

Pengganti `kit/judge.py` yang bisa jalan di Windows (judge bawaan memakai preexec_fn/resource yang hanya ada
di Linux/macOS). Memakai harness, oracle, dan rumus nilai resmi dari kit/soka, jadi fitness & nilai identik.

Contoh:
    python tools/bench.py anggota/rayka/solver.py                      # 6 instance x 3 seed
    python tools/bench.py anggota/rayka/solver.py -i P-G-T P-S-T -s 1    # sebagian saja
    python tools/bench.py anggota/rayka/solver.py --label rayka-v2       # simpan ke results/rayka-v2.json

Catatan:
- CPU time limit TIDAK ditegakkan oleh OS di Windows. Bench melaporkan wall time; harness tetap memotong pada
  wall limit (= 2 x CPU limit). Solver wajib membatasi diri sendiri dengan time.process_time().
- Server mungkin lebih lambat dari laptopmu. Sisakan margin (mis. berhenti di 60-70% cpu_limit_s).
- --jobs > 1 menjalankan run paralel; wall time per run bisa membengkak bila core kurang.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "kit"
sys.path.insert(0, str(KIT))

from soka.harness import run_solver  # noqa: E402
from soka.instance import Instance  # noqa: E402
from soka.scoring import compliance, final_score, letter, quality, score_instance, violation_measure  # noqa: E402

ALL = ["P-G-N", "P-G-T", "P-R-N", "P-R-T", "P-S-N", "P-S-T"]


def run_one(solver: str, inst_id: str, seed: int, inst_dir: str = "") -> dict:
    pub = (Path(inst_dir) if inst_dir else KIT / "instances") / f"{inst_id}.json"
    inst = Instance.load(pub)
    solver_p = Path(solver).resolve()
    with tempfile.TemporaryDirectory() as td:
        wd = Path(td)
        shutil.copy(solver_p, wd / "solver.py")  # server: satu berkas saja
        shutil.copy(KIT / "soka_sdk.py", wd / "soka_sdk.py")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "PATH", "TEMP", "TMP") if k in os.environ}
        env.update({"PYTHONHASHSEED": "0", "PYTHONPATH": str(wd), "PYTHONIOENCODING": "utf-8"})
        res = run_solver([sys.executable, "-u", "solver.py"], inst, seed, cwd=wd, env=env)
    d = json.loads(pub.read_text())
    lam = inst.weights.get("lambda", 3.0)
    meas = violation_measure(res.metrics, lam) if res.feasible else None
    return {
        "instance": inst_id, "seed": seed, "status": res.status, "fe": res.fe_used,
        "budget": inst.limits.get("budget_fe"), "wall_s": res.wall_s,
        "cpu_limit_s": inst.limits.get("cpu_time_limit_s"),
        "fitness": res.fitness if math.isfinite(res.fitness) else None,
        "checkpoints": res.checkpoints, "measure": meas,
        "Q_run": quality(res.fitness, d["anchors"]),
        "K_run": compliance(meas, d["compliance_refs"]),
        "metrics": {k: v for k, v in res.metrics.items() if isinstance(v, (int, float))},
        "final_source": res.final_source, "message": res.message,
        "stderr_tail": res.stderr_tail[-1500:],
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("solver")
    ap.add_argument("-i", "--instances", nargs="*", default=ALL)
    ap.add_argument("-s", "--seeds", nargs="*", type=int, default=[1, 2, 3])
    ap.add_argument("-j", "--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--label", default=None, help="nama hasil (default: <folder anggota>-<nama berkas>)")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--inst-dir", default="", help="folder instance lain (default kit/instances)")
    ap.add_argument("-v", "--verbose", action="store_true", help="tampilkan stderr solver tiap run")
    a = ap.parse_args(argv)

    sp = Path(a.solver).resolve()
    label = a.label or f"{sp.parent.name}-{sp.stem}"
    jobs = [(i, s) for i in a.instances for s in a.seeds]
    t0 = time.time()
    runs = []
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        futs = {ex.submit(run_one, str(sp), i, s, a.inst_dir): (i, s) for i, s in jobs}
        for f in as_completed(futs):
            r = f.result()
            runs.append(r)
            # wall limit harness = 2 x cpu limit; CPU solver sendiri lihat log solver (time.process_time)
            warn = " !mendekati wall limit" if r["wall_s"] > 1.6 * r["cpu_limit_s"] else ""
            print(f"  {r['instance']} seed={r['seed']}  {r['status']}  fitness={r['fitness']}  "
                  f"Q={r['Q_run']:.1f} K={r['K_run']:.1f}  FE={r['fe']}/{r['budget']}  wall={r['wall_s']}s{warn}",
                  flush=True)
            if a.verbose or r["status"] != "OK":
                print("    " + r["stderr_tail"].strip().replace("\n", "\n    "))
    runs.sort(key=lambda r: (r["instance"], r["seed"]))

    per = []
    print(f"\n{'instance':8} {'fit(med)':>9} {'Q':>6} {'S':>6} {'E':>6} {'K':>6} {'total':>6}   anchors H/GA/BKS")
    for inst_id in a.instances:
        rs = [r for r in runs if r["instance"] == inst_id]
        d = json.loads(((Path(a.inst_dir) if a.inst_dir else KIT / "instances") / f"{inst_id}.json").read_text())
        fits = [r["fitness"] if r["fitness"] is not None else math.inf for r in rs]
        sc = score_instance(fits, [r["checkpoints"] for r in rs], d["anchors"],
                            [r["measure"] for r in rs], d["compliance_refs"])
        sc["instance"] = inst_id
        sc["fit_median"] = statistics.median(fits)
        per.append(sc)
        A = d["anchors"]
        print(f"{inst_id:8} {sc['fit_median']:9.4f} {sc['Q']:6.1f} {sc['S']:6.1f} {sc['E']:6.1f} {sc['K']:6.1f} "
              f"{sc['total']:6.1f}   {A['A1']:.3f}/{A['A2']:.3f}/{A['A3']:.3f}")
    fin = final_score(per)
    print(f"\nNILAI (public, estimasi) = {fin['nilai']} ({letter(fin['nilai'])})   "
          f"Q={fin['Q']:.1f} S={fin['S']:.1f} E={fin['E']:.1f} K={fin['K']:.1f}   [{time.time() - t0:.0f}s]")

    if not a.no_save:
        out = ROOT / "results" / f"{label}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({
            "label": label, "solver": str(sp.relative_to(ROOT)) if sp.is_relative_to(ROOT) else str(sp),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"), "seeds": a.seeds,
            "final": fin, "per_instance": per, "runs": runs,
        }, indent=1, default=str))
        print(f"tersimpan: {out.relative_to(ROOT)}  (lihat semua: python tools/leaderboard.py)")


if __name__ == "__main__":
    main()
