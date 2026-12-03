"""BASELINE REFERENSI (ditulis AI / Claude) — bukan submission kelompok.

Dipakai sebagai patokan internal dan bahan diskusi. Kalau ide di sini dipakai, tulis ulang dengan pemahaman
sendiri dan nyatakan di Strategy card (deklarasi AI: menulis kode / konsep).

Ide: "Calibrated-surrogate SA + evaluator selection"
1. Tebak panjang aktual dari est_length dengan beberapa varian koreksi (raw, kalibrasi peringkat dari
   calibration.json kit, dan campuran keduanya).
2. Untuk tiap varian: heuristik awal (EDD-MCT) lalu Simulated Annealing di surrogate cepat (evaluasi
   inkremental per-VM, urutan dalam VM = EDD).
3. Evaluator (FE) dipakai untuk MEMILIH varian/kandidat terbaik berdasarkan fitness aktual, lalu
   refinement singkat: kandidat dari SA bersuhu rendah dikirim per batch, diterima bila fitness aktual membaik.
"""
import bisect
import math
import sys
import time

from soka_sdk import BudgetExhausted, run

# median r = est/aktual per bin peringkat panjang aktual (20 bin), dari kit/calibration.json
MED_R = [1.3111, 1.2795, 1.2606, 1.3037, 1.2699, 1.2346, 1.1899, 1.1991, 1.1306, 1.0203,
         0.9967, 0.8918, 0.9969, 0.8758, 0.8384, 0.755, 0.7358, 0.7045, 0.6826, 0.645]
LATE_TOL = 0.05


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- tebakan panjang aktual
def calib_lengths(est):
    n = len(est)
    hat = list(est)
    for _ in range(8):
        order = sorted(range(n), key=lambda i: hat[i])
        new = [0.0] * n
        for r, i in enumerate(order):
            b = min(19, int(r * 20 / n))
            new[i] = est[i] / MED_R[b]
        hat = new
    return hat


def length_variants(P):
    est = [float(x) for x in P.est_length]
    cal = calib_lengths(est)
    blend = [math.sqrt(a * b) for a, b in zip(est, cal)]
    return {"raw": est, "calib": cal, "blend": blend}


# --------------------------------------------------------------------------- model jadwal inkremental
class Sched:
    """Jadwal dengan urutan dalam VM = EDD (deadline, id). Statistik per VM di-cache."""

    def __init__(self, P, L, assign):
        self.P = P
        self.n, self.m = P.n, P.m
        self.dl = P.deadline if P.deadline is not None else [float("inf")] * P.n
        self.key = [(self.dl[i], i) for i in range(self.n)]
        self.et = [[L[i] / P.mips[j] for j in range(self.m)] for i in range(self.n)]
        self.elig = [P.eligible_vms(i) for i in range(self.n)]
        w = P.weights
        self.wM, self.wC, self.wI = w["makespan"], w["cost"], w["imbalance"]
        self.wS = w.get("sla", 0.0) if P.deadline is not None else 0.0
        self.wR = w.get("response", 0.0)
        self.lam = w.get("lambda", 3.0)
        self.Mn, self.Cn = P.bounds["makespan_norm"], P.bounds["cost_norm"]
        self.D = P.constraints.get("deadline_s")
        self.Cmax = P.constraints.get("cost_max")
        self.assign = list(assign)
        self.vm = [[] for _ in range(self.m)]
        for i in sorted(range(self.n), key=lambda i: self.key[i]):
            self.vm[assign[i]].append(i)
        self.C = [0.0] * self.m
        self.busy = [0.0] * self.m
        self.tard = [0.0] * self.m
        self.late = [0] * self.m
        self.cost = [0.0] * self.m
        self.fsum = [0.0] * self.m
        for j in range(self.m):
            self._stats(j)

    def _calc(self, j, tasks):
        et, dl, pes = self.et, self.dl, self.P.pes[j]
        C = busy = tard = fs = 0.0
        late = 0
        if pes == 1:
            t = 0.0
            for i in tasks:
                e = et[i][j]
                t += e
                busy += e
                fs += t
                x = t - dl[i]
                if x > 0:
                    tard += x
                    if x > LATE_TOL:
                        late += 1
            C = t
        else:
            f = [0.0] * pes
            for i in tasks:
                e = et[i][j]
                k = f.index(min(f))
                f[k] += e
                t = f[k]
                busy += e
                fs += t
                x = t - dl[i]
                if x > 0:
                    tard += x
                    if x > LATE_TOL:
                        late += 1
            C = max(f)
        return C, busy, tard, late, busy * self.P.rate[j], fs

    def _stats(self, j):
        (self.C[j], self.busy[j], self.tard[j], self.late[j], self.cost[j], self.fsum[j]) = self._calc(j, self.vm[j])

    def fitness(self, C=None, busy=None, tard=None, late=None, cost=None, fsum=None):
        C = C or self.C
        busy = busy or self.busy
        tard = tard or self.tard
        late = late or self.late
        cost = cost or self.cost
        fsum = fsum or self.fsum
        n, pes = self.n, self.P.pes
        M = max(C)
        tc = sum(cost)
        B = [busy[j] / pes[j] for j in range(self.m)]
        mb = sum(B) / self.m
        di = (max(B) - min(B)) / mb if mb > 0 else 0.0
        F = self.wM * M / self.Mn + self.wC * tc / self.Cn + self.wI * di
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

    # ---- move: pindahkan himpunan perubahan {task: vm_baru}; kembalikan (F_baru, patch) tanpa commit
    def try_move(self, changes):
        touched = {}
        for i, j_new in changes:
            j_old = self.assign[i]
            for j in (j_old, j_new):
                if j not in touched:
                    touched[j] = list(self.vm[j])
            touched[j_old].remove(i)
            lst = touched[j_new]
            bisect.insort(lst, i, key=lambda t: self.key[t])
        C, busy, tard, late, cost, fsum = (list(self.C), list(self.busy), list(self.tard), list(self.late),
                                           list(self.cost), list(self.fsum))
        for j, lst in touched.items():
            C[j], busy[j], tard[j], late[j], cost[j], fsum[j] = self._calc(j, lst)
        F = self.fitness(C, busy, tard, late, cost, fsum)
        return F, (changes, touched, C, busy, tard, late, cost, fsum)

    def commit(self, patch):
        changes, touched, self.C, self.busy, self.tard, self.late, self.cost, self.fsum = patch
        for i, j_new in changes:
            self.assign[i] = j_new
        for j, lst in touched.items():
            self.vm[j] = lst

    def prio(self):
        # prio = posisi task dalam antrean VM-nya (0,1,2,...). Urutannya sama dengan EDD, tetapi angkanya kecil:
        # harness membaca pipe byte per byte, jadi JSON lebih pendek = FE per detik lebih banyak.
        p = [0] * self.n
        for lst in self.vm:
            for k, i in enumerate(lst):
                p[i] = k
        return p

    @staticmethod
    def prio_after(base, patch):
        p = list(base)
        for lst in patch[1].values():
            for k, i in enumerate(lst):
                p[i] = k
        return p


def pos_prio(P, assign):
    dl = P.deadline if P.deadline is not None else list(range(P.n))
    p = [0] * P.n
    cnt = [0] * P.m
    for i in sorted(range(P.n), key=lambda i: (dl[i], i)):
        p[i] = cnt[assign[i]]
        cnt[assign[i]] += 1
    return p


# --------------------------------------------------------------------------- heuristik awal
def edd_mct(P, L):
    dl = P.deadline if P.deadline is not None else list(range(P.n))
    free = [[0.0] * P.pes[j] for j in range(P.m)]
    a = [0] * P.n
    for i in sorted(range(P.n), key=lambda i: (dl[i], i)):
        best, bt = None, math.inf
        for j in P.eligible_vms(i):
            t = min(free[j]) + L[i] / P.mips[j]
            if t < bt:
                best, bt = j, t
        k = free[best].index(min(free[best]))
        free[best][k] = bt
        a[i] = best
    return a


# --------------------------------------------------------------------------- simulated annealing (surrogate)
def anneal(S, rng, t_end, T0_rel=0.02, T1_rel=2e-5):
    F = S.fitness()
    best_F, best_a = F, list(S.assign)
    T0, T1 = T0_rel * F, T1_rel * F
    t_start = time.process_time()
    dur = max(1e-3, t_end - t_start)
    it = 0
    T = T0
    n, m = S.n, S.m
    while True:
        if it & 127 == 0:
            frac = (time.process_time() - t_start) / dur
            if frac >= 1:
                break
            T = T0 * (T1 / T0) ** frac
        it += 1
        r = rng.random()
        if r < 0.45:
            i = rng.randrange(n)
            el = S.elig[i]
            j = el[rng.randrange(len(el))]
            if j == S.assign[i]:
                continue
            ch = [(i, j)]
        elif r < 0.65:  # keluarkan task dari VM paling lama selesai
            jc = max(range(m), key=S.C.__getitem__)
            if not S.vm[jc]:
                continue
            i = S.vm[jc][rng.randrange(len(S.vm[jc]))]
            el = S.elig[i]
            j = el[rng.randrange(len(el))]
            if j == jc:
                continue
            ch = [(i, j)]
        else:  # tukar dua task beda VM
            i, k = rng.randrange(n), rng.randrange(n)
            ai, ak = S.assign[i], S.assign[k]
            if ai == ak or ak not in S.elig[i] or ai not in S.elig[k]:
                continue
            ch = [(i, ak), (k, ai)]
        F2, patch = S.try_move(ch)
        d = F2 - F
        if d <= 0 or rng.random() < math.exp(-d / T):
            S.commit(patch)
            F = F2
            if F < best_F:
                best_F, best_a = F, list(S.assign)
    return best_F, best_a, it


# --------------------------------------------------------------------------- solver
def solve(problem, evaluate, rng):
    P = problem
    t0 = time.process_time()
    w0 = time.monotonic()
    limit = P.cpu_limit_s * 0.75  # CPU solver sendiri (process_time)
    # Wall clock juga dibatasi: harness menghitung oracle tiap FE (~ms) dan itu TIDAK masuk process_time
    # solver, tetapi masuk wall limit (time_limit_s = 2 x cpu limit). Lewat wall limit = TLE.
    wall_end = w0 + P.time_limit_s * 0.70

    def time_left():
        return time.process_time() < t0 + limit and time.monotonic() < wall_end
    variants = length_variants(P)
    names = list(variants)
    pool = []  # (assign, prio, label)

    # Fase 1: per varian panjang -> MCT + SA di surrogate
    t_phase1 = t0 + limit * 0.45
    per = (t_phase1 - time.process_time()) / len(names)
    sols = {}
    for v in names:
        L = variants[v]
        a0 = edd_mct(P, L)
        S = Sched(P, L, a0)
        F0 = S.fitness()
        Fb, ab, it = anneal(S, rng, time.process_time() + per)
        log(f"[{v}] MCT sur={F0:.4f} -> SA sur={Fb:.4f} ({it} iter)")
        sols[v] = ab
        pool.append((a0, pos_prio(P, a0), f"mct-{v}"))
        pool.append((ab, pos_prio(P, ab), f"sa-{v}"))

    # Fase 2: evaluasi resmi kandidat -> pilih varian terbaik
    res = evaluate([(a, p) for a, p, _ in pool])
    scored = sorted(zip([r.fitness for r in res], range(len(pool))), key=lambda x: x[0])
    for f, k in scored:
        log(f"  eval {pool[k][2]:12s} = {f}")
    best_f, kbest = scored[0]
    best_a, best_p = pool[kbest][0], pool[kbest][1]
    v_best = pool[kbest][2].split("-", 1)[1]
    L = variants[v_best]
    log(f"varian terpilih: {v_best}  fitness={best_f}")

    # Fase 3: local search terarah evaluator. Bangkitkan banyak tetangga (relocate/swap) dari incumbent,
    # saring dengan delta surrogate (gratis), kirim yang paling menjanjikan per batch, terima perbaikan terbaik.
    S = Sched(P, L, best_a)
    prio = S.prio()
    seen = {tuple(best_a)}
    batch, n_gen = 32, 300
    acc = 0
    t_eval = 0.0
    t_p3 = time.process_time()
    try:
        while time_left() and evaluate.remaining > 0:
            gen = []
            for _ in range(n_gen):
                if rng.random() < 0.6:
                    i = rng.randrange(P.n)
                    el = S.elig[i]
                    j = el[rng.randrange(len(el))]
                    if j == S.assign[i]:
                        continue
                    ch = [(i, j)]
                else:
                    i, k = rng.randrange(P.n), rng.randrange(P.n)
                    ai, ak = S.assign[i], S.assign[k]
                    if ai == ak or ak not in S.elig[i] or ai not in S.elig[k]:
                        continue
                    ch = [(i, ak), (k, ai)]
                F2, patch = S.try_move(ch)
                gen.append((F2, ch, patch))
            gen.sort(key=lambda x: x[0])
            top = []
            for F2, ch, patch in gen:
                a = list(S.assign)
                for i, j in ch:
                    a[i] = j
                t = tuple(a)
                if t in seen:
                    continue
                seen.add(t)
                top.append((a, patch, Sched.prio_after(prio, patch)))
                if len(top) >= min(batch, evaluate.remaining):
                    break
            if not top:
                continue
            _te=time.process_time()
            rs = evaluate([(a, pp) for a, _, pp in top])
            t_eval += time.process_time()-_te
            k_best = None
            for k, r in enumerate(rs):
                if r.feasible and r.fitness < best_f:
                    best_f, k_best = r.fitness, k
            if k_best is not None:
                best_a, best_p = top[k_best][0], top[k_best][2]
                S.commit(top[k_best][1])
                prio = best_p
                acc += 1
    except BudgetExhausted:
        pass
    log(f"fase 3: {acc} perbaikan diterima, cpu fase3={time.process_time()-t_p3:.1f}s, di evaluate={t_eval:.1f}s")
    log(f"selesai: fitness={best_f}  FE={evaluate.used}/{P.budget}  cpu={time.process_time() - t0:.1f}s")
    return best_a, best_p


if __name__ == "__main__":
    run(solve)
