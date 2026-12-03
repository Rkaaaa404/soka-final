"""Template solver mandiri (tanpa core). Salin ke anggota/<nama>/<ide>/ lalu kembangkan.

Aturan penting (lihat SSOT.md):
- SATU berkas .py. Library: stdlib + numpy + scipy. Log ke stderr, JANGAN print ke stdout.
- Jaga DUA batas waktu: CPU (time.process_time vs problem.cpu_limit_s) dan wall clock
  (time.monotonic vs problem.time_limit_s). Harness menghabiskan wall time untuk tiap FE.
- Schedule final dinilai langsung oleh oracle; evaluate() hanya untuk informasi (memakai FE).

Uji:  python tools/bench.py anggota/<nama>/<ide>/solver.py
"""
import sys
import time

from soka_sdk import BudgetExhausted, run


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def solve(problem, evaluate, rng):
    P = problem
    t0, w0 = time.process_time(), time.monotonic()

    def time_left():
        return (time.process_time() - t0 < 0.75 * P.cpu_limit_s
                and time.monotonic() - w0 < 0.70 * P.time_limit_s)

    # --- 1. heuristik awal: EDD + minimum completion time (berdasarkan estimasi)
    dl = P.deadline if P.deadline is not None else list(range(P.n))
    free = [[0.0] * P.pes[j] for j in range(P.m)]
    assign = [0] * P.n
    for i in sorted(range(P.n), key=lambda i: dl[i]):
        best_j = min(P.eligible_vms(i), key=lambda j: min(free[j]) + P.est_length[i] / P.mips[j])
        k = free[best_j].index(min(free[best_j]))
        free[best_j][k] += P.est_length[i] / P.mips[best_j]
        assign[i] = best_j
    prio = list(dl)  # urutan dalam VM = EDD

    best_f = evaluate([(assign, prio)])[0].fitness
    log(f"awal: fitness={best_f}")

    # --- 2. TODO: algoritmamu di sini (heuristik / metaheuristik / hybrid)
    try:
        while time_left() and evaluate.remaining > 0:
            break
    except BudgetExhausted:
        pass

    log(f"selesai: fitness={best_f} FE={evaluate.used}/{P.budget}")
    return assign, prio


if __name__ == "__main__":
    run(solve)
