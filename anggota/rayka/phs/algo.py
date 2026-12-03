"""Polyrhythmic Harmony Search (PHS).

Harmony memory (HM) berisi beberapa schedule. Tiga "ritme" berjalan dengan periode berbeda:
  ritme cepat  (tiap iterasi)  : improvisasi harmoni baru dari HM (memory consideration + pitch adjustment),
                                 dimatangkan dengan hill climbing singkat, dinilai SURROGATE (gratis)
  ritme sedang (tiap R2 iter)  : intensifikasi harmoni terbaik dengan SA bersuhu rendah (surrogate)
  ritme lambat (tiap R3 iter)  : sinkronisasi ke EVALUATOR: harmoni yang belum dinilai resmi dievaluasi,
                                 lalu peringkat HM memakai fitness resmi (surrogate dikoreksi offset rata-rata)
Setelah fase PHS, sisa waktu dipakai local search terarah evaluator (fase C default core).
"""
from core import *  # BUILD:STRIP

HMS = 10      # ukuran harmony memory
HMCR = 0.95   # peluang mengambil nilai dari memori
PAR = 0.25    # peluang pitch adjustment
R2, R3 = 6, 20


def phs(ctx, until=0.55):
    md, rng = ctx.md, ctx.rng
    n = md.n
    # --- inisialisasi HM dari seed fase A (terbaik dulu), sisanya variasi lewat SA singkat
    hm = []
    for f, a in ctx.seeds[:HMS]:
        hm.append({"a": list(a), "sur": md.fitness(a), "true": f})
    while len(hm) < HMS:
        S = Sched(md, hm[rng.randrange(len(hm))]["a"])
        for _ in range(n // 10):
            ch = S.random_move(rng)
            if ch:
                S.commit(S.try_move(ch)[1])
        local_search(S, rng, 300)
        hm.append({"a": list(S.assign), "sur": S.F, "true": None})

    def score(h, off):
        return h["true"] if h["true"] is not None else h["sur"] + off

    def offset():
        d = [h["true"] - h["sur"] for h in hm if h["true"] is not None and math.isfinite(h["true"])]
        return sum(d) / len(d) if d else 0.0

    off = offset()
    it = 0
    while ctx.timer.left(until):
        it += 1
        # ---- ritme cepat: improvisasi
        new = [0] * n
        for i in range(n):
            if rng.random() < HMCR:
                j = hm[rng.randrange(HMS)]["a"][i]
                if rng.random() < PAR:  # pitch adjustment: VM lain dengan kecepatan sama (tipe sama)
                    same = [k for k in md.elig[i] if md.mips[k] == md.mips[j] and md.pes[k] == md.pes[j]]
                    j = same[rng.randrange(len(same))]
            else:
                el = md.elig[i]
                j = el[rng.randrange(len(el))]
            new[i] = j
        S = local_search(Sched(md, new), rng, 150)
        worst = max(range(HMS), key=lambda k: score(hm[k], off))
        if S.F + off < score(hm[worst], off) and all(S.assign != h["a"] for h in hm):
            hm[worst] = {"a": list(S.assign), "sur": S.F, "true": None}
        # ---- ritme sedang: intensifikasi harmoni terbaik (surrogate)
        if it % R2 == 0:
            b = min(range(HMS), key=lambda k: score(hm[k], off))
            S = Sched(md, hm[b]["a"])
            Fb, ab = anneal(S, rng, ctx.timer, until, T0_rel=0.003, T1_rel=1e-5, max_iter=3000)
            if ab != hm[b]["a"]:
                worst = max(range(HMS), key=lambda k: score(hm[k], off))
                hm[worst] = {"a": ab, "sur": Fb, "true": None}
        # ---- ritme lambat: sinkronisasi evaluator
        if it % R3 == 0:
            pending = [k for k in range(HMS) if hm[k]["true"] is None]
            fits = ctx.ev([hm[k]["a"] for k in pending])
            for k, f in zip(pending, fits):
                hm[k]["true"] = f
            off = offset()
    pending = [k for k in range(HMS) if hm[k]["true"] is None]
    ctx.ev([hm[k]["a"] for k in pending])
    log(f"[PHS] {it} improvisasi, offset surrogate->resmi={off:+.4f}, best={ctx.ev.best_f}")


def phase_c(ctx):
    phs(ctx)
    phase_c_default(ctx)


SOLVE = make_solve(phase_b=None, phase_c=phase_c, name="PHS")
