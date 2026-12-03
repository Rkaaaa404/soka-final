"""PROBE untuk Test run (bukan solver kompetisi): ukur kecepatan server lewat log stderr.

Yang diukur:
- kecepatan CPU (loop Python standar) → bandingkan dengan laptop untuk menskalakan batas waktu;
- FE per detik (wall) untuk payload kecil vs besar → seberapa banyak FE yang realistis di server;
- cpu_limit_s / time_limit_s yang benar-benar diberikan server.
Hasil akhir = EDD-MCT (aman, tidak memalukan di log).
"""
import sys
import time

from soka_sdk import BudgetExhausted, run


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def cpu_bench():
    t = time.process_time()
    s = 0
    for i in range(2_000_000):
        s += i * i % 7
    return time.process_time() - t


def solve(P, evaluate, rng):
    w0 = time.monotonic()
    log(f"instance={P.id} n={P.n} m={P.m} budget={P.budget} cpu_limit={P.cpu_limit_s} wall_limit={P.time_limit_s}")
    log(f"cpu_bench_2M_loop={cpu_bench():.3f}s")
    dl = P.deadline if P.deadline is not None else list(range(P.n))
    free = [[0.0] * P.pes[j] for j in range(P.m)]
    a = [0] * P.n
    for i in sorted(range(P.n), key=lambda i: dl[i]):
        j = min(P.eligible_vms(i), key=lambda j: min(free[j]) + P.est_length[i] / P.mips[j])
        k = free[j].index(min(free[j]))
        free[j][k] += P.est_length[i] / P.mips[j]
        a[i] = j
    cnt = [0] * P.m
    pos = [0] * P.n
    for i in sorted(range(P.n), key=lambda i: dl[i]):
        pos[i] = cnt[a[i]]
        cnt[a[i]] += 1
    big = [float(x) for x in dl]
    try:
        for name, prio in (("prio=posisi", pos), ("prio=deadline", big)):
            for bs in (8, 64):
                if evaluate.remaining < bs or time.monotonic() - w0 > 0.5 * P.time_limit_s:
                    break
                t = time.monotonic()
                c = time.process_time()
                k = 0
                while k < 4 * bs and evaluate.remaining >= bs:
                    evaluate([(a, prio)] * bs)
                    k += bs
                dt = time.monotonic() - t
                log(f"{name:14s} batch={bs:3d}: {k / dt:7.1f} FE/s wall, solver cpu {time.process_time() - c:.2f}s")
    except BudgetExhausted:
        pass
    log(f"FE terpakai={evaluate.used}, wall={time.monotonic() - w0:.1f}s")
    return a, pos


if __name__ == "__main__":
    run(solve)
