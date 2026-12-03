"""Clonal Selection Algorithm (CSA / CLONALG).

Antibodi = schedule, afinitas = kebalikan fitness. Tiap generasi:
  1. seleksi antibodi terbaik,
  2. kloning: makin baik peringkatnya, makin banyak klonnya,
  3. hipermutasi: makin baik afinitasnya, makin SEDIKIT langkah mutasinya (jumlah relocate/swap acak),
  4. seleksi klon terbaik untuk menggantikan induknya,
  5. receptor editing: antibodi terburuk diganti antibodi baru.
Dipakai dua kali:
  fase B — afinitas dari SURROGATE (gratis), populasi besar, mutasi kasar + pematangan hill climbing singkat;
  fase C — afinitas dari EVALUATOR (memakai FE): klon disaring dulu dengan surrogate, hanya klon terbaik tiap
           antibodi yang dikirim ke evaluator.
"""
# Berkas ini DIBANGKITKAN oleh tools/build.py dari shared/core.py + anggota/rayka/csa/algo.py. Jangan edit langsung.
# =====================================================================================================
# CORE BERSAMA kelompok B-5 — kerangka 3 fase untuk Hybrid Task Scheduling 2026
#   Fase A  : koreksi estimasi panjang task + heuristik awal (EDD-MCT, TOPSIS, Max-Min, Min-Min) + SA singkat,
#             evaluasi resmi beberapa kandidat untuk memilih varian surrogate terbaik
#   Fase B  : metaheuristik di SURROGATE (gratis)            -> diisi algoritma tiap anggota
#   Fase C  : pemakaian evaluator (FE) untuk menyaring/memperbaiki -> default local search terarah evaluator,
#             bisa diganti algoritma anggota (mis. CSA, PHS)
# Berkas ini digabung dengan <folder>/algo.py oleh tools/build.py menjadi satu solver.py.
# =====================================================================================================
import bisect
import math
import sys
import time

from soka_sdk import BudgetExhausted, run

# Median rasio r = est/aktual per bin peringkat panjang AKTUAL task dalam instance (20 bin).
# Sumber: kit/calibration.json -> estimate_error.conditional_table (kolom kuantil ke-25 dari 51 = median).
MED_R = [1.3111, 1.2795, 1.2606, 1.3037, 1.2699, 1.2346, 1.1899, 1.1991, 1.1306, 1.0203,
         0.9967, 0.8918, 0.9969, 0.8758, 0.8384, 0.755, 0.7358, 0.7045, 0.6826, 0.645]
LATE_TOL = 0.05  # task dianggap terlambat bila selesai > deadline + 0,05 s (sama dengan oracle)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ----------------------------------------------------------------------------------------------- waktu
class Timer:
    """Dua batas waktu: CPU solver (process_time) dan wall clock (harness memakan wall time tiap FE)."""

    def __init__(self, P, cpu_frac=0.75, wall_frac=0.70):
        self.c0, self.w0 = time.process_time(), time.monotonic()
        self.cpu = max(1e-3, P.cpu_limit_s * cpu_frac)
        self.wall = max(1e-3, P.time_limit_s * wall_frac)

    def frac(self):
        """Porsi waktu terpakai (0..1+), diambil yang paling kritis dari CPU dan wall."""
        return max((time.process_time() - self.c0) / self.cpu, (time.monotonic() - self.w0) / self.wall)

    def left(self, until=1.0):
        return self.frac() < until


# ------------------------------------------------------------------------------- tebakan panjang aktual
def calib_lengths(est):
    """est / median_r[bin], bin = peringkat (tebakan) panjang aktual; diulang sampai peringkat stabil."""
    n = len(est)
    hat = list(est)
    for _ in range(8):
        order = sorted(range(n), key=hat.__getitem__)
        new = [0.0] * n
        for r, i in enumerate(order):
            new[i] = est[i] / MED_R[min(19, r * 20 // n)]
        hat = new
    return hat


def length_variants(P):
    """Tiga tebakan panjang aktual: raw (estimasi apa adanya), calib, dan blend (rata-rata geometris)."""
    est = [float(x) for x in P.est_length]
    cal = calib_lengths(est)
    return {"raw": est, "calib": cal, "blend": [math.sqrt(a * b) for a, b in zip(est, cal)]}


# ------------------------------------------------------------------------------------ model surrogate
class Model:
    """Surrogate cepat dengan rumus fitness resmi. Urutan dalam VM selalu EDD (deadline, id)."""

    def __init__(self, P, L):
        self.P, self.L = P, L
        self.n, self.m = n, m = P.n, P.m
        self.dl = list(P.deadline) if P.deadline is not None else [math.inf] * n
        self.key = [(self.dl[i], i) for i in range(n)]
        self.order = sorted(range(n), key=self.key.__getitem__)
        self.pes, self.rate, self.mips = list(P.pes), list(P.rate), list(P.mips)
        self.et = [[L[i] / self.mips[j] for j in range(m)] for i in range(n)]
        self.elig = [P.eligible_vms(i) for i in range(n)]
        w = P.weights
        self.wM, self.wC, self.wI = w["makespan"], w["cost"], w["imbalance"]
        self.wS = w.get("sla", 0.0) if P.deadline is not None else 0.0
        self.wR, self.lam = w.get("response", 0.0), w.get("lambda", 3.0)
        self.Mn, self.Cn = P.bounds["makespan_norm"], P.bounds["cost_norm"]
        self.D, self.Cmax = P.constraints.get("deadline_s"), P.constraints.get("cost_max")

    def compose(self, C, busy, tard, late, cost, fsum):
        """Gabungkan besaran per VM menjadi fitness (rumus identik dengan oracle)."""
        n, m, pes = self.n, self.m, self.pes
        M = max(C)
        tc = sum(cost)
        B = [busy[j] / pes[j] for j in range(m)]
        mb = sum(B) / m
        F = self.wM * M / self.Mn + self.wC * tc / self.Cn
        F += self.wI * ((max(B) - min(B)) / mb if mb > 0 else 0.0)
        if self.wR:
            F += self.wR * (sum(fsum) / n) / self.Mn
        if self.wS:
            F += self.wS * (sum(tard) / n / self.Mn + sum(late) / n)
        pen = 0.0
        if self.D:
            pen += max(0.0, M - self.D) / self.D
        if self.Cmax:
            pen += max(0.0, tc - self.Cmax) / self.Cmax
        return F + self.lam * pen

    def fitness(self, a):
        """Evaluasi penuh satu assignment dalam satu lintasan O(n)."""
        m, pes, et, dl, rate = self.m, self.pes, self.et, self.dl, self.rate
        t = [0.0] * m
        free = {j: [0.0] * pes[j] for j in range(m) if pes[j] > 1}
        busy = [0.0] * m
        tard = [0.0] * m
        late = [0] * m
        cost = [0.0] * m
        fsum = [0.0] * m
        for i in self.order:
            j = a[i]
            e = et[i][j]
            if pes[j] == 1:
                t[j] += e
                fin = t[j]
            else:
                f = free[j]
                k = f.index(min(f))
                f[k] += e
                fin = f[k]
            busy[j] += e
            cost[j] += e * rate[j]
            fsum[j] += fin
            x = fin - dl[i]
            if x > 0:
                tard[j] += x
                if x > LATE_TOL:
                    late[j] += 1
        for j, f in free.items():
            t[j] = max(f)
        return self.compose(t, busy, tard, late, cost, fsum)

    def prio(self, a):
        """prio = posisi task dalam antrean VM-nya (0,1,2,..) -> urutan EDD dengan JSON paling ringkas
        (harness membaca pipe byte per byte, jadi payload kecil = lebih banyak FE per detik)."""
        p = [0] * self.n
        cnt = [0] * self.m
        for i in self.order:
            p[i] = cnt[a[i]]
            cnt[a[i]] += 1
        return p


class Sched:
    """Jadwal yang bisa diubah per langkah (relocate/swap) dengan evaluasi inkremental: hanya VM yang
    tersentuh yang dihitung ulang. Dipakai SA dan local search."""

    def __init__(self, model, assign):
        self.md = md = model
        self.assign = list(assign)
        self.vm = [[] for _ in range(md.m)]
        for i in md.order:
            self.vm[assign[i]].append(i)
        stats = [self._calc(j, self.vm[j]) for j in range(md.m)]
        self.C, self.busy, self.tard, self.late, self.cost, self.fsum = (list(x) for x in zip(*stats))
        self.F = md.compose(self.C, self.busy, self.tard, self.late, self.cost, self.fsum)

    def copy(self):
        s = Sched.__new__(Sched)
        s.md, s.assign, s.vm, s.F = self.md, list(self.assign), [list(v) for v in self.vm], self.F
        s.C, s.busy, s.tard, s.late, s.cost, s.fsum = (list(self.C), list(self.busy), list(self.tard),
                                                       list(self.late), list(self.cost), list(self.fsum))
        return s

    def _calc(self, j, tasks):
        md = self.md
        et, dl, pes = md.et, md.dl, md.pes[j]
        busy = tard = fs = 0.0
        late = 0
        f = [0.0] * pes
        for i in tasks:
            e = et[i][j]
            k = 0 if pes == 1 else f.index(min(f))
            f[k] += e
            t = f[k]
            busy += e
            fs += t
            x = t - dl[i]
            if x > 0:
                tard += x
                if x > LATE_TOL:
                    late += 1
        return max(f), busy, tard, late, busy * md.rate[j], fs

    def try_move(self, changes):
        """changes = [(task, vm_baru), ...]. Kembalikan (F_baru, patch) tanpa mengubah jadwal."""
        key = self.md.key
        touched = {}
        for i, j_new in changes:
            j_old = self.assign[i]
            for j in (j_old, j_new):
                if j not in touched:
                    touched[j] = list(self.vm[j])
            touched[j_old].remove(i)
            bisect.insort(touched[j_new], i, key=key.__getitem__)
        C, busy, tard, late, cost, fsum = (list(self.C), list(self.busy), list(self.tard), list(self.late),
                                           list(self.cost), list(self.fsum))
        for j, lst in touched.items():
            C[j], busy[j], tard[j], late[j], cost[j], fsum[j] = self._calc(j, lst)
        F = self.md.compose(C, busy, tard, late, cost, fsum)
        return F, (changes, touched, C, busy, tard, late, cost, fsum, F)

    def commit(self, patch):
        changes, touched, self.C, self.busy, self.tard, self.late, self.cost, self.fsum, self.F = patch
        for i, j_new in changes:
            self.assign[i] = j_new
        for j, lst in touched.items():
            self.vm[j] = lst

    def random_move(self, rng, p_relocate=0.45, p_critical=0.20):
        """Tetangga acak: relocate acak, relocate dari VM paling lama selesai, atau swap dua task beda VM."""
        md = self.md
        r = rng.random()
        if r < p_relocate + p_critical:
            if r < p_relocate:
                i = rng.randrange(md.n)
            else:
                jc = max(range(md.m), key=self.C.__getitem__)
                if not self.vm[jc]:
                    return None
                i = self.vm[jc][rng.randrange(len(self.vm[jc]))]
            el = md.elig[i]
            j = el[rng.randrange(len(el))]
            return None if j == self.assign[i] else [(i, j)]
        i, k = rng.randrange(md.n), rng.randrange(md.n)
        ai, ak = self.assign[i], self.assign[k]
        if ai == ak or ak not in md.elig[i] or ai not in md.elig[k]:
            return None
        return [(i, ak), (k, ai)]


def anneal(S, rng, timer, until, T0_rel=0.02, T1_rel=2e-5, max_iter=None):
    """Simulated Annealing di surrogate sampai timer.frac() >= until (atau max_iter langkah).
    Mengubah S menjadi jadwal terakhir; mengembalikan (F_terbaik, assign_terbaik)."""
    best_F, best_a = S.F, list(S.assign)
    T0, T1 = T0_rel * S.F, T1_rel * S.F
    f0 = timer.frac()
    span = max(1e-6, until - f0)
    it, T = 0, T0
    while True:
        if it & 127 == 0:
            fr = timer.frac()
            if fr >= until or (max_iter and it >= max_iter):
                break
            prog = (it / max_iter) if max_iter else (fr - f0) / span
            T = T0 * (T1 / T0) ** min(1.0, prog)
        it += 1
        ch = S.random_move(rng)
        if ch is None:
            continue
        F2, patch = S.try_move(ch)
        d = F2 - S.F
        if d <= 0 or rng.random() < math.exp(-d / T):
            S.commit(patch)
            if S.F < best_F:
                best_F, best_a = S.F, list(S.assign)
    return best_F, best_a


def local_search(S, rng, n_moves):
    """Hill climbing singkat (hanya terima perbaikan surrogate). Dipakai sebagai langkah memetik."""
    for _ in range(n_moves):
        ch = S.random_move(rng)
        if ch is None:
            continue
        F2, patch = S.try_move(ch)
        if F2 < S.F:
            S.commit(patch)
    return S


# ------------------------------------------------------------------------------------- heuristik awal
def list_schedule(md, order):
    """Tempatkan task sesuai urutan `order` ke VM dengan completion time terkecil (MCT)."""
    free = [[0.0] * md.pes[j] for j in range(md.m)]
    a = [0] * md.n
    for i in order:
        best, bt = md.elig[i][0], math.inf
        for j in md.elig[i]:
            t = min(free[j]) + md.et[i][j]
            if t < bt:
                best, bt = j, t
        f = free[best]
        f[f.index(min(f))] = bt
        a[i] = best
    return a


def edd_mct(md):
    return list_schedule(md, md.order)


def max_min(md):
    """Max-Min (aproksimasi LPT): task terpanjang dulu ke VM MCT. Max-Min klasik O(n^2 m) terlalu lambat
    untuk n=1000 di Python; mendahulukan task terbesar adalah inti perilaku Max-Min."""
    return list_schedule(md, sorted(range(md.n), key=lambda i: -md.L[i]))


def min_min(md):
    """Min-Min (aproksimasi SPT): task terpendek dulu ke VM MCT."""
    return list_schedule(md, sorted(range(md.n), key=lambda i: md.L[i]))


def topsis_build(md, weights=(0.35, 0.25, 0.30, 0.10)):
    """Konstruksi TOPSIS: task diproses urut EDD; tiap VM eligible dinilai dengan 4 kriteria (semua
    diminimalkan): waktu selesai task, biaya task, keterlambatan task, dan beban VM setelah ditempati.
    Normalisasi vektor -> bobot -> jarak ke solusi ideal (+) dan anti-ideal (-) -> pilih closeness terbesar.
    Bobot meniru bobot fitness (makespan, cost, SLA, imbalance)."""
    free = [[0.0] * md.pes[j] for j in range(md.m)]
    load = [0.0] * md.m
    a = [0] * md.n
    for i in md.order:
        cands = md.elig[i]
        if len(cands) == 1:
            j = cands[0]
        else:
            rows = []
            for j in cands:
                e = md.et[i][j]
                fin = min(free[j]) + e
                rows.append((fin, e * md.rate[j], max(0.0, fin - md.dl[i]), (load[j] + e) / md.pes[j]))
            norms = [math.sqrt(sum(r[c] ** 2 for r in rows)) or 1.0 for c in range(4)]
            V = [[weights[c] * r[c] / norms[c] for c in range(4)] for r in rows]
            ideal = [min(v[c] for v in V) for c in range(4)]
            anti = [max(v[c] for v in V) for c in range(4)]
            best, bs = 0, -1.0
            for k, v in enumerate(V):
                dp = math.sqrt(sum((v[c] - ideal[c]) ** 2 for c in range(4)))
                dn = math.sqrt(sum((v[c] - anti[c]) ** 2 for c in range(4)))
                s = dn / (dp + dn) if dp + dn > 0 else 1.0
                if s > bs:
                    best, bs = k, s
            j = cands[best]
        e = md.et[i][j]
        f = free[j]
        f[f.index(min(f))] += e
        load[j] += e
        a[i] = j
    return a


HEURISTICS = {"edd": edd_mct, "topsis": topsis_build, "maxmin": max_min, "minmin": min_min}


class KeyCodec:
    """Encoding random-key untuk algoritma kontinu (PSO, Salp Swarm): tiap task punya kunci x_i di [0,1).
    VM task i = elig[i][floor(x_i * |elig[i]|)]. Urutan dalam VM tetap EDD (diatur Model)."""

    def __init__(self, md):
        import numpy as np
        self.np, self.n = np, md.n
        self.elig = md.elig
        self.len = np.array([len(e) for e in md.elig])
        w = int(self.len.max())
        self.E = np.array([e + [e[-1]] * (w - len(e)) for e in md.elig])
        self.rows = np.arange(md.n)

    def decode(self, x):
        idx = self.np.minimum((x * self.len).astype(int), self.len - 1)
        return self.E[self.rows, self.np.maximum(idx, 0)].tolist()

    def encode(self, a, nrng, jitter=0.0):
        pos = self.np.array([self.elig[i].index(a[i]) for i in range(self.n)], dtype=float)
        u = nrng.random(self.n) - 0.5 if jitter else 0.0
        return self.np.clip((pos + 0.5 + jitter * u) / self.len, 0.0, 0.999999)


# ------------------------------------------------------------------------------------ evaluator resmi
class Evaluator:
    """Pembungkus evaluate(): cache (schedule sama tidak dikirim dua kali), prio ringkas, batch <= 256,
    pencatat schedule terbaik, dan aman terhadap budget habis."""

    def __init__(self, P, evaluate, model):
        self.P, self.ev, self.md = P, evaluate, model
        self.cache = {}
        self.best_f, self.best_a = math.inf, None
        self.exhausted = False

    @property
    def remaining(self):
        return 0 if self.exhausted else self.ev.remaining

    def __call__(self, assigns):
        """Kembalikan fitness resmi per assignment (None bila tidak sempat dievaluasi)."""
        out = [None] * len(assigns)
        todo, idx = [], {}
        for k, a in enumerate(assigns):
            t = tuple(a)
            if t in self.cache:
                out[k] = self.cache[t]
            elif t in idx:
                idx[t].append(k)
            else:
                idx[t] = [k]
                todo.append(t)
        while todo and self.remaining > 0:
            take, todo = todo[:min(256, self.remaining)], todo[min(256, self.remaining):]
            try:
                res = self.ev([(list(t), self.md.prio(t)) for t in take])
            except BudgetExhausted:
                self.exhausted = True
                res = []
            for t, r in zip(take, res):
                f = r.fitness if r.feasible and r.fitness is not None else math.inf
                self.cache[t] = f
                for k in idx[t]:
                    out[k] = f
                if f < self.best_f:
                    self.best_f, self.best_a = f, list(t)
        return out

    def final(self):
        # SDK juga mencatat best; pakai yang lebih baik (mis. bila hasil batch terakhir hilang karena budget habis)
        if getattr(self.ev, "best", None) is not None and self.ev.best_fitness < self.best_f:
            a, p = self.ev.best
            return list(a), p
        return self.best_a, self.md.prio(self.best_a)


# ----------------------------------------------------------------------------- konteks & fase default
class Ctx:
    """Semua yang dibutuhkan algoritma: problem, rng, timer, model surrogate terpilih, evaluator, seeds."""

    def __init__(self, P, evaluate, rng, cpu_frac=0.75, wall_frac=0.70):
        self.P, self.rng = P, rng
        self.timer = Timer(P, cpu_frac, wall_frac)
        self.variants = length_variants(P)
        self.models = {v: Model(P, L) for v, L in self.variants.items()}
        self.md = self.models["raw"]
        self.ev = Evaluator(P, evaluate, self.md)
        self.seeds = []  # list (fitness_resmi, assign), terurut naik

    def sur(self, a):
        return self.md.fitness(a)

    def incumbent(self):
        return self.ev.best_f, self.ev.best_a


def phase_a(ctx, until=0.15):
    """Heuristik awal untuk tiap varian panjang + SA singkat; evaluasi resmi; pilih varian terbaik."""
    pool = []  # (assign, varian, label)
    names = list(ctx.models)
    for k, v in enumerate(names):
        md = ctx.models[v]
        hs = [(h, fn(md)) for h, fn in HEURISTICS.items()]
        hs.sort(key=lambda x: md.fitness(x[1]))
        S = Sched(md, hs[0][1])
        Fb, ab = anneal(S, ctx.rng, ctx.timer, until * (k + 1) / len(names))
        pool += [(a, v, h) for h, a in hs[:2]] + [(ab, v, "sa")]
    fits = ctx.ev([a for a, _, _ in pool])
    ranked = sorted(zip(fits, range(len(pool))), key=lambda x: x[0])
    f_best, k_best = ranked[0]
    v_best = pool[k_best][1]
    ctx.md = ctx.models[v_best]
    ctx.ev.md = ctx.md
    ctx.seeds = [(f, pool[k][0]) for f, k in ranked]
    log(f"[A] varian={v_best} best={f_best} via {pool[k_best][2]}  FE={ctx.ev.ev.used}")


def submit_candidates(ctx, cands, k=16):
    """Saring kandidat dengan surrogate, kirim k terbaik yang unik ke evaluator."""
    uniq = {}
    for a in cands:
        t = tuple(a)
        if t not in uniq and t not in ctx.ev.cache:
            uniq[t] = ctx.sur(a)
    top = sorted(uniq, key=uniq.get)[:k]
    if top:
        ctx.ev([list(t) for t in top])


def phase_c_default(ctx, batch=32, n_gen=300):
    """Local search terarah evaluator: dari incumbent, bangkitkan banyak tetangga, saring dengan delta
    surrogate, evaluasi `batch` terbaik, terima perbaikan resmi terbaik. Berulang sampai waktu/FE habis."""
    S = Sched(ctx.md, ctx.ev.best_a)
    acc = 0
    while ctx.timer.left() and ctx.ev.remaining > 0:
        gen, seen = [], set()
        for _ in range(n_gen):
            ch = S.random_move(ctx.rng, 0.6, 0.0)
            if ch is None:
                continue
            F2, patch = S.try_move(ch)
            gen.append((F2, ch, patch))
        gen.sort(key=lambda x: x[0])
        top = []
        for F2, ch, patch in gen:
            a = list(S.assign)
            for i, j in ch:
                a[i] = j
            t = tuple(a)
            if t in seen or t in ctx.ev.cache:
                continue
            seen.add(t)
            top.append((a, patch))
            if len(top) >= batch:
                break
        if not top:
            continue
        before = ctx.ev.best_f
        fits = ctx.ev([a for a, _ in top])
        kb = min(range(len(top)), key=lambda k: fits[k] if fits[k] is not None else math.inf)
        if fits[kb] is not None and fits[kb] < before:
            S.commit(top[kb][1])
            acc += 1
    log(f"[C] local search evaluator: {acc} perbaikan, best={ctx.ev.best_f}")


def make_solve(phase_b=None, phase_c=None, name="?", a_until=0.15, b_until=0.50, cpu_frac=0.75, wall_frac=0.70):
    """Rakit solver: fase A (bersama) -> fase B (algoritma) -> fase C (algoritma atau default).
    cpu_frac / wall_frac = porsi CPU limit / wall limit yang boleh dipakai sebelum berhenti."""

    def solve(problem, evaluate, rng):
        ctx = Ctx(problem, evaluate, rng, cpu_frac, wall_frac)
        log(f"[{name}] n={problem.n} m={problem.m} budget={problem.budget} "
            f"cpu={problem.cpu_limit_s}s wall={problem.time_limit_s}s")
        try:
            phase_a(ctx, a_until)
            if phase_b is not None and ctx.timer.left(b_until):
                cands = phase_b(ctx, b_until)
                submit_candidates(ctx, cands)
                log(f"[B] best={ctx.ev.best_f}  FE={ctx.ev.ev.used}")
            if ctx.timer.left():
                (phase_c or phase_c_default)(ctx)
        except BudgetExhausted:
            pass
        a, p = ctx.ev.final()
        log(f"[{name}] selesai best={ctx.ev.best_f} FE={evaluate.used}/{problem.budget} "
            f"t={ctx.timer.frac():.2f}")
        return a, p

    return solve
# ===================================================== akhir CORE ====================================


# ===== ALGORITMA =====
N_AB = 8       # jumlah antibodi
N_SEL = 4      # antibodi yang dikloning
BETA = 1.0     # faktor jumlah klon
RHO = 2.5      # laju penurunan hipermutasi terhadap afinitas
M_MAX = 12     # langkah mutasi maksimum (afinitas terendah)


def n_clones(rank):
    return max(1, round(BETA * N_AB / (rank + 1)))


def n_mut(aff, m_max):
    """aff di [0,1] (1 = terbaik). Hipermutasi CLONALG: exp(-rho * aff)."""
    return max(1, round(m_max * math.exp(-RHO * aff)))


def mutate(S, rng, k):
    S = S.copy()
    for _ in range(k):
        ch = S.random_move(rng)
        if ch:
            S.commit(S.try_move(ch)[1])
    return S


def affinities(values):
    lo, hi = min(values), max(values)
    return [1.0 if hi == lo else (hi - v) / (hi - lo) for v in values]


def clonalg_surrogate(ctx, until):
    md, rng = ctx.md, ctx.rng
    pop = [Sched(md, a) for _, a in ctx.seeds[:N_AB]]
    while len(pop) < N_AB:
        pop.append(local_search(mutate(pop[0], rng, md.n // 8), rng, 300))
    gen = 0
    while ctx.timer.left(until):
        gen += 1
        pop.sort(key=lambda s: s.F)
        aff = affinities([s.F for s in pop])
        for r in range(N_SEL):
            best_clone = None
            for _ in range(n_clones(r)):
                c = local_search(mutate(pop[r], rng, n_mut(aff[r], M_MAX)), rng, 60)  # pematangan singkat
                if best_clone is None or c.F < best_clone.F:
                    best_clone = c
            if best_clone.F < pop[r].F:
                pop[r] = best_clone
        # receptor editing: ganti 2 antibodi terburuk dengan antibodi baru dari seed acak yang diacak kuat
        pop.sort(key=lambda s: s.F)
        for k in (N_AB - 1, N_AB - 2):
            base = ctx.seeds[rng.randrange(len(ctx.seeds))][1]
            pop[k] = local_search(mutate(Sched(md, base), rng, md.n // 6), rng, 200)
    pop.sort(key=lambda s: s.F)
    log(f"[CSA-B] {gen} generasi, surrogate terbaik={pop[0].F:.4f}")
    return [s.assign for s in pop]


def clonalg_evaluator(ctx, screen=8):
    """Fase C: memori = antibodi terbaik yang SUDAH dievaluasi resmi."""
    md, rng = ctx.md, ctx.rng
    memory = sorted(((f, a) for a, f in ((list(t), f) for t, f in ctx.ev.cache.items())), key=lambda x: x[0])
    memory = [(f, Sched(md, a)) for f, a in memory[:N_SEL]]
    rounds = acc = 0
    while ctx.timer.left() and ctx.ev.remaining > 0:
        rounds += 1
        aff = affinities([f for f, _ in memory])
        batch, owner = [], []
        for r, (f, S) in enumerate(memory):
            cands = [mutate(S, rng, n_mut(aff[r], 3)) for _ in range(n_clones(r) * screen)]
            cands.sort(key=lambda c: c.F)  # saring dengan surrogate
            for c in cands[:n_clones(r)]:
                if tuple(c.assign) not in ctx.ev.cache:
                    batch.append(c)
                    owner.append(r)
        if not batch:
            continue
        fits = ctx.ev([c.assign for c in batch])
        for c, r, f in zip(batch, owner, fits):
            if f is not None and f < memory[r][0]:
                memory[r] = (f, c)
                acc += 1
        memory.sort(key=lambda x: x[0])
    log(f"[CSA-C] {rounds} ronde, {acc} klon menggantikan induk, best={ctx.ev.best_f}")


SOLVE = make_solve(phase_b=clonalg_surrogate, phase_c=clonalg_evaluator, name="CSA")


if __name__ == "__main__":
    run(SOLVE)
