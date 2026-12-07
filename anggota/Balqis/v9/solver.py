"""Hybrid Task Scheduling v9 - Kelompok B-5 (folder: anggota/Balqis/v9).

Satu berkas mandiri: hanya stdlib + soka_sdk, tidak bergantung pada berkas lain.

Pengembangan dari solver v8 (v7 -> v8 -> v9):
  A. Jadwal awal dari heuristik (EDD-MCT, TOPSIS, Max-Min, Min-Min) + konstruksi
     cost-first berbasis target makespan (sweep alpha) pada 3 varian panjang.
  I. Identifikasi panjang task 2 tahap via VM kritis, dengan penyaringan task mikro
     yang sinyalnya di bawah resolusi pembulatan evaluator + SA cepat sebelum
     checkpoint 10% budget.
  B. Multi-start Fast Incremental Simulated Annealing (relocate, critical-VM, late-VM,
     swap) + optimasi urutan antrean per-VM sadar-makespan global (Moore-Hodgson 1-PE
     + penyeimbangan 2-PE), selesai sebelum checkpoint 25% budget.
  B2 (baru di v9). Perbaikan SLA sadar-urutan: descent tanpa FE yang memindah/menukar task
     di VM terlambat dengan objektif surrogate penuh memakai urutan Moore-Hodgson per VM
     (SA di tahap B memakai urutan EDD, sehingga proksi SLA-nya meleset dari jadwal yang
     benar-benar dikirim).
  C. Variable Neighborhood Search terarah evaluator dalam ruang urutan antrean optimal.
     Di evaluasi final (baru di v9): antrean VM 1-PE dipoles dengan adjacent swap terhadap
     tardiness/M + jumlah task terlambat (makespan VM 1-PE tidak berubah oleh urutan).
"""
import bisect
import math
import sys
import time

from soka_sdk import BudgetExhausted, run

# Rasio estimasi/aktual (median) per kelompok peringkat panjang task (calibration.json).
MED_R = [1.3111, 1.2795, 1.2606, 1.3037, 1.2699, 1.2346, 1.1899, 1.1991, 1.1306, 1.0203,
         0.9967, 0.8918, 0.9969, 0.8758, 0.8384, 0.755, 0.7358, 0.7045, 0.6826, 0.645]
LATE_TOL = 0.05  # toleransi keterlambatan (detik), identik dengan oracle

# Batas waktu internal (porsi dari batas resmi)
CPU_FRAC = 0.78
WALL_FRAC = 0.85

# Identifikasi panjang task (tahap I)
PRIOR_SD = 0.30
CRITICAL_MARGIN = 1.4    # VM probe dibuat selesai >= 1.4x VM lain agar pasti kritis
MAX_PROBE_SHARE = 0.40   # porsi budget maksimal untuk probe
SOLVE_PASSES = 3
PROBE_TIME_LIMIT = 0.42  # batas waktu tahap probe
MIN_SIGNAL_ULP = 1.2     # lewati task mikro yang delta makespan-nya < 1.2 * ulp (~0.0012)
EARLY_SHARE = 0.10       # tahap 1 selesai sebelum 10% budget
EARLY_RESERVE = 15       # FE cadangan untuk heuristik awal (6), jadwal dasar, dan SA tahap 1
EARLY_SA_TIME = 0.08     # porsi waktu SA cepat sebelum checkpoint 10%

# Pembagian waktu SA tahap B vs VNS tahap C
MIN_END_B = 0.64         # SA tahap B minimal berjalan sampai sini
MAX_END_B = 0.80         # dan maksimal sampai sini
COST_CAP_ALPHAS = (1.05, 1.15, 1.25, 1.40, 1.60, 1.85, 2.20)

# v9: tahap B2 (perbaikan SLA sadar-urutan) dan bobot SLA SA lanjutan
REPAIR_TIME = 0.05       # porsi waktu di akhir tahap B untuk sla_repair
# sla_mult SA lanjutan (1.25 = perilaku v8). Ubah angka kedua langsung untuk sweep lokal.
SLA_BOOSTS = (1.0, 1.25)

# Parameter local search tahap C
N_NEIGHBORS = 300
BATCH = 32
P_SIMILAR = 0.40
P_CRITICAL = 0.20
EXPLORE = 8
SIMILAR_RANGE = 3
MERGE = True
PLATEAU = True


def log(*args):
    print(*args, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- waktu
class Timer:
    """Pantau batas CPU time dan wall time secara bersamaan."""

    def __init__(self, P, cpu_frac=CPU_FRAC, wall_frac=WALL_FRAC):
        self.cpu_start = time.process_time()
        self.wall_start = time.monotonic()
        self.cpu_limit = max(1e-3, P.cpu_limit_s * cpu_frac)
        self.wall_limit = max(1e-3, P.time_limit_s * wall_frac)

    def frac(self):
        cpu_used = (time.process_time() - self.cpu_start) / self.cpu_limit
        wall_used = (time.monotonic() - self.wall_start) / self.wall_limit
        return cpu_used if cpu_used >= wall_used else wall_used

    def left(self, until=1.0):
        return self.frac() < until


# ---------------------------------------------------------------- koreksi estimasi panjang
def calibrated_lengths(est):
    n = len(est)
    guess = list(est)
    for _ in range(8):
        order = sorted(range(n), key=lambda i: guess[i])
        new_guess = [0.0] * n
        for rank, i in enumerate(order):
            group = min(19, rank * 20 // n)
            new_guess[i] = est[i] / MED_R[group]
        guess = new_guess
    return guess


def length_variants(P):
    raw = [float(x) for x in P.est_length]
    calib = calibrated_lengths(raw)
    blend = [math.sqrt(a * b) for a, b in zip(raw, calib)]
    return {"raw": raw, "calib": calib, "blend": blend}


# ---------------------------------------------------------------- surrogate & optimasi antrean
class Model:
    """Model surrogate identik dengan rumus oracle, mendukung optimasi urutan antrean per-VM."""

    def __init__(self, P, lengths):
        n, m = P.n, P.m
        self.n = n
        self.m = m
        self.lengths = list(lengths)
        self.pes = list(P.pes)
        self.rate = list(P.rate)
        self.mips = list(P.mips)
        self.eligible = [P.eligible_vms(i) for i in range(n)]
        self.elig_set = [set(e) for e in self.eligible]
        self.cost_per_mi = [self.rate[j] / self.mips[j] for j in range(m)]

        self.by_length = sorted(range(n), key=lambda i: self.lengths[i])
        self.length_rank = [0] * n
        for rank, i in enumerate(self.by_length):
            self.length_rank[i] = rank

        self.exec_time = [[self.lengths[i] / self.mips[j] for j in range(m)] for i in range(n)]
        self.et_by_vm = [[self.lengths[i] / self.mips[j] for i in range(n)] for j in range(m)]

        if P.deadline is not None:
            self.deadline = list(P.deadline)
            self.has_deadline = True
        else:
            self.deadline = [math.inf] * n
            self.has_deadline = False
        self.edd_key = [(self.deadline[i], i) for i in range(n)]
        self.edd_order = sorted(range(n), key=lambda i: self.edd_key[i])
        self.edd_rank = [0] * n
        for r, i in enumerate(self.edd_order):
            self.edd_rank[i] = r

        w = P.weights
        self.w_makespan = w["makespan"]
        self.w_cost = w["cost"]
        self.w_imbalance = w["imbalance"]
        self.w_sla = w.get("sla", 0.0) if self.has_deadline else 0.0
        self.w_response = w.get("response", 0.0)
        self.penalty_weight = w.get("lambda", 3.0)
        self.makespan_norm = P.bounds["makespan_norm"]
        self.cost_norm = P.bounds["cost_norm"]
        self.deadline_global = P.constraints.get("deadline_s")
        self.cost_max = P.constraints.get("cost_max")

    def set_length(self, i, length):
        self.lengths[i] = length
        mips = self.mips
        row = self.exec_time[i]
        et_vm = self.et_by_vm
        for j in range(self.m):
            e = length / mips[j]
            row[j] = e
            et_vm[j][i] = e

    def vm_stats(self, j, tasks):
        """Statistik VM j (finish, busy, tardiness, late, cost, finish_sum) untuk urutan `tasks`."""
        et_j = self.et_by_vm[j]
        dl = self.deadline
        if self.pes[j] == 1:
            t = tard = fsum = 0.0
            late = 0
            for i in tasks:
                t += et_j[i]
                fsum += t
                over = t - dl[i]
                if over > 0.0:
                    tard += over
                    if over > LATE_TOL:
                        late += 1
            return t, t, tard, late, t * self.rate[j], fsum
        else:
            f0 = f1 = busy = tard = fsum = 0.0
            late = 0
            for i in tasks:
                e = et_j[i]
                busy += e
                if f0 <= f1:
                    f0 += e
                    done = f0
                else:
                    f1 += e
                    done = f1
                fsum += done
                over = done - dl[i]
                if over > 0.0:
                    tard += over
                    if over > LATE_TOL:
                        late += 1
            return (f0 if f0 >= f1 else f1), busy, tard, late, busy * self.rate[j], fsum

    def combine(self, finish, busy, tardiness, late, cost, finish_sum):
        n, m = self.n, self.m
        makespan = max(finish)
        total_cost = sum(cost)
        load = [busy[j] / self.pes[j] for j in range(m)]
        mean_load = sum(load) / m
        imbalance = (max(load) - min(load)) / mean_load if mean_load > 0.0 else 0.0

        fitness = self.w_makespan * makespan / self.makespan_norm
        fitness += self.w_cost * total_cost / self.cost_norm
        fitness += self.w_imbalance * imbalance
        if self.w_response:
            fitness += self.w_response * (sum(finish_sum) / n) / self.makespan_norm
        if self.w_sla:
            fitness += self.w_sla * (sum(tardiness) / n / self.makespan_norm + sum(late) / n)

        penalty = 0.0
        if self.deadline_global and makespan > self.deadline_global:
            penalty += (makespan - self.deadline_global) / self.deadline_global
        if self.cost_max and total_cost > self.cost_max:
            penalty += (total_cost - self.cost_max) / self.cost_max
        return fitness + self.penalty_weight * penalty

    def vm_queues(self, assign):
        queues = [[] for _ in range(self.m)]
        for i in self.edd_order:
            queues[assign[i]].append(i)
        return queues

    def vm_finish(self, assign):
        queues = self.vm_queues(assign)
        return [self.vm_stats(j, queues[j])[0] for j in range(self.m)]

    def fitness(self, assign):
        queues = self.vm_queues(assign)
        stats = [self.vm_stats(j, queues[j]) for j in range(self.m)]
        return self.combine(*zip(*stats))

    def prio_from_queues(self, queues):
        """Konversi daftar antrean per-VM menjadi prio ringkas (kebanyakan 1 digit)."""
        prio = [0] * self.n
        for j in range(self.m):
            level = 0
            last_id = -1
            for i in queues[j]:
                if i < last_id:
                    level += 1
                prio[i] = level
                last_id = i
        return prio

    def prio(self, assign):
        return self.prio_from_queues(self.vm_queues(assign))

    def moore_hodgson_1pe(self, j, edd_queue):
        """Algoritma Moore-Hodgson pada VM 1-PE: menunda task terpanjang saat deadline terlewati,
        lalu mengurutkan task yang tertunda berdasarkan SPT agar total tardiness minimal."""
        et_j = self.et_by_vm[j]
        dl = self.deadline
        kept = []
        deferred = []
        t = 0.0
        for i in edd_queue:
            e = et_j[i]
            kept.append(i)
            t += e
            if t > dl[i] + LATE_TOL:
                max_idx = 0
                max_e = et_j[kept[0]]
                for k in range(1, len(kept)):
                    ek = et_j[kept[k]]
                    if ek > max_e:
                        max_e = ek
                        max_idx = k
                dropped = kept.pop(max_idx)
                t -= max_e
                deferred.append(dropped)
        if not deferred:
            return kept
        deferred.sort(key=lambda i: et_j[i])
        return kept + deferred

    def polish_1pe(self, j, q):
        """v9: adjacent-swap antrean VM 1-PE terhadap tardiness/M + jumlah late.
        Waktu selesai VM 1-PE tidak bergantung urutan, jadi makespan dan cost tidak berubah."""
        Mn = self.makespan_norm

        def obj(c):
            s = self.vm_stats(j, c)
            return s[2] / Mn + s[3]

        best = list(q)
        bv = obj(best)
        for _ in range(3):
            improved = False
            for idx in range(len(best) - 1):
                best[idx], best[idx + 1] = best[idx + 1], best[idx]
                v = obj(best)
                if v < bv - 1e-12:
                    bv = v
                    improved = True
                else:
                    best[idx], best[idx + 1] = best[idx + 1], best[idx]
            if not improved:
                break
        return best

    def optimize_prio(self, assign, sla_mult=1.0, polish_2pe=True, polish_1pe=False):
        """Optimasi urutan antrean per-VM sadar-makespan global.
        - VM 1-PE: waktu selesai invarian terhadap urutan -> optimasi murni SLA via Moore-Hodgson
          (+ adjacent swap bila polish_1pe).
        - VM 2-PE: optimasi gabungan makespan global + SLA (EDD, LPT, longest-first, 2-PE MH + swap)."""
        queues = self.vm_queues(assign)
        opt_q = [None] * self.m
        fin = [0.0] * self.m
        n, Mn = self.n, self.makespan_norm
        wM, wS = self.w_makespan, self.w_sla * sla_mult

        # 1) Optimasi semua VM 1-PE (waktu selesai invarian terhadap urutan; lewati bila 0 late di EDD)
        for j in range(self.m):
            q = queues[j]
            if not q:
                opt_q[j] = q
                fin[j] = 0.0
                continue
            s_edd = self.vm_stats(j, q)
            if self.pes[j] == 1:
                if len(q) > 1 and self.w_sla > 0.0 and s_edd[3] > 0:
                    mh = self.moore_hodgson_1pe(j, q)
                    s_mh = self.vm_stats(j, mh)
                    if (s_mh[2] / Mn + s_mh[3]) < (s_edd[2] / Mn + s_edd[3]) - 1e-12:
                        opt_q[j] = mh
                        fin[j] = s_mh[0]
                    else:
                        opt_q[j] = q
                        fin[j] = s_edd[0]
                else:
                    opt_q[j] = q
                    fin[j] = s_edd[0]
            else:
                opt_q[j] = q
                fin[j] = s_edd[0]

        # v9: poles antrean 1-PE (hanya di evaluasi final; finish VM 1-PE tidak berubah)
        if polish_1pe and self.w_sla > 0.0:
            for j in range(self.m):
                if self.pes[j] == 1 and len(opt_q[j]) > 1 and self.vm_stats(j, opt_q[j])[3] > 0:
                    opt_q[j] = self.polish_1pe(j, opt_q[j])

        # 2) Optimasi VM 2-PE dengan memperhitungkan makespan VM lain (hanya bila perlu)
        max_fin_all = max(fin) if fin else 0.0
        for _ in range(2 if polish_2pe else 1):
            for j in range(self.m):
                if self.pes[j] == 1 or len(opt_q[j]) <= 1:
                    continue
                q = queues[j]
                # Lewati VM 2-PE yang tidak punya task terlambat dan jauh di bawah makespan
                s_cur = self.vm_stats(j, opt_q[j])
                if not polish_2pe and s_cur[3] == 0 and s_cur[0] < 0.92 * max_fin_all:
                    continue
                other_max = 0.0
                for k in range(self.m):
                    if k != j and fin[k] > other_max:
                        other_max = fin[k]
                et_j = self.et_by_vm[j]
                dl = self.deadline

                def g_obj(cand):
                    s = self.vm_stats(j, cand)
                    mk = s[0] if s[0] >= other_max else other_max
                    return wM * mk / Mn + (wS * (s[2] / n / Mn + s[3] / n) if wS else 0.0)

                best = list(opt_q[j])
                best_v = g_obj(best)

                cands = [q, sorted(q, key=lambda i: -et_j[i])]
                longest_i = max(q, key=lambda i: et_j[i])
                cands.append([longest_i] + [x for x in q if x != longest_i])

                if self.w_sla > 0.0:
                    kept, deferred = [], []
                    f0 = f1 = 0.0
                    for i in q:
                        kept.append(i)
                        if f0 <= f1:
                            f0 += et_j[i]
                            done = f0
                        else:
                            f1 += et_j[i]
                            done = f1
                        if done > dl[i] + LATE_TOL:
                            w_i = max(kept, key=lambda x: et_j[x])
                            kept.remove(w_i)
                            deferred.append(w_i)
                            f0 = f1 = 0.0
                            for x in kept:
                                if f0 <= f1:
                                    f0 += et_j[x]
                                else:
                                    f1 += et_j[x]
                    if deferred:
                        deferred.sort(key=lambda i: et_j[i])
                        cands.append(kept + deferred)
                        cands.append(kept + list(reversed(deferred)))

                for c in cands:
                    v = g_obj(c)
                    if v < best_v - 1e-12:
                        best, best_v = list(c), v

                # Poles dengan adjacent swap (maks 2 pass) hanya bila diminta
                if polish_2pe:
                    for _p in range(2):
                        imp = False
                        for idx in range(len(best) - 1):
                            best[idx], best[idx + 1] = best[idx + 1], best[idx]
                            v = g_obj(best)
                            if v < best_v - 1e-12:
                                best_v = v
                                imp = True
                            else:
                                best[idx], best[idx + 1] = best[idx + 1], best[idx]
                        if not imp:
                            break
                opt_q[j] = best
                fin[j] = self.vm_stats(j, best)[0]

        return self.prio_from_queues(opt_q), opt_q

    def fitness_with_queues(self, opt_q):
        stats = [self.vm_stats(j, opt_q[j]) for j in range(self.m)]
        return self.combine(*zip(*stats)), sum(s[2] for s in stats) / self.n / self.makespan_norm + sum(s[3] for s in stats) / self.n


# ---------------------------------------------------------------- Fast Incremental SA
def fast_anneal(model, assign, rng, timer, until, T0_rel=0.015, T1_rel=1e-5, sla_mult=1.0):
    """Simulated Annealing inkremental cepat (~100k langkah/detik):
    hanya menghitung ulang 2 VM yang berubah, tanpa alokasi dict pada langkah ditolak."""
    n, m = model.n, model.m
    et_by_vm = model.et_by_vm
    pes = model.pes
    rate = model.rate
    dl = model.deadline
    elig = model.eligible
    elig_set = model.elig_set
    edd_rank = model.edd_rank

    assign = list(assign)
    queues = model.vm_queues(assign)

    fin = [0.0] * m
    load = [0.0] * m
    tard = [0.0] * m
    late = [0] * m
    cost = [0.0] * m
    fsum = [0.0] * m
    for j in range(m):
        fin[j], b, tard[j], late[j], cost[j], fsum[j] = model.vm_stats(j, queues[j])
        load[j] = b / pes[j]

    tot_cost = sum(cost)
    tot_tard = sum(tard)
    tot_late = sum(late)
    tot_fsum = sum(fsum)
    tot_load = sum(load)

    wM = model.w_makespan
    wC = model.w_cost
    wI = model.w_imbalance
    wS = model.w_sla * sla_mult
    wR = model.w_response
    Mn = model.makespan_norm
    Cn = model.cost_norm
    D_g = model.deadline_global
    C_g = model.cost_max
    lam = model.penalty_weight
    inv_n = 1.0 / n
    inv_n_Mn = 1.0 / (n * Mn)
    inv_m = 1.0 / m

    def eval_fit(mk, tc, max_l, min_l, tl_sum, tt, tl_cnt, tf):
        mean_l = tl_sum * inv_m
        di = (max_l - min_l) / mean_l if mean_l > 0.0 else 0.0
        f = wM * mk / Mn + wC * tc / Cn + wI * di
        if wS:
            f += wS * (tt * inv_n_Mn + tl_cnt * inv_n)
        if wR:
            f += wR * (tf * inv_n_Mn)
        if D_g and mk > D_g:
            f += lam * (mk - D_g) / D_g
        if C_g and tc > C_g:
            f += lam * (tc - C_g) / C_g
        return f

    cur_fit = eval_fit(max(fin), tot_cost, max(load), min(load), tot_load, tot_tard, tot_late, tot_fsum)
    best_fit = cur_fit
    best_assign = list(assign)

    T_start = T0_rel * cur_fit
    T_end = T1_rel * cur_fit
    T = T_start
    start_f = timer.frac()
    span = max(1e-6, until - start_f)
    vm_stats = model.vm_stats
    exp = math.exp
    randrange = rng.randrange
    random_f = rng.random
    heavy = model.by_length[-max(16, n // 7):]
    n_heavy = len(heavy)
    it = 0

    while True:
        if (it & 255) == 0:
            now = timer.frac()
            if now >= until:
                break
            prog = (now - start_f) / span
            T = T_start * (T_end / T_start) ** (prog if prog < 1.0 else 1.0)
        it += 1
        r = random_f()
        if r < 0.65:
            # Relocate: 30% acak, 15% task berat (top 15%), 10% VM kritis, 10% VM terlambat
            if r < 0.30:
                i = randrange(n)
            elif r < 0.45:
                i = heavy[randrange(n_heavy)]
            elif r < 0.55:
                slowest = fin.index(max(fin))
                qs = queues[slowest]
                if not qs:
                    continue
                i = qs[randrange(len(qs))]
            else:
                if tot_late > 0:
                    late_vms = [j for j in range(m) if late[j] > 0]
                    lv = late_vms[randrange(len(late_vms))]
                    qs = queues[lv]
                    i = qs[randrange(len(qs))]
                else:
                    i = randrange(n)

            opts = elig[i]
            j2 = opts[randrange(len(opts))]
            j1 = assign[i]
            if j1 == j2:
                continue

            q1 = [x for x in queues[j1] if x != i]
            q2 = list(queues[j2])
            ri = edd_rank[i]
            pos = len(q2)
            for idx in range(len(q2)):
                if edd_rank[q2[idx]] > ri:
                    pos = idx
                    break
            q2.insert(pos, i)

            s1 = vm_stats(j1, q1)
            s2 = vm_stats(j2, q2)
            l1, l2 = s1[1] / pes[j1], s2[1] / pes[j2]

            of1, of2, ol1, ol2 = fin[j1], fin[j2], load[j1], load[j2]
            fin[j1], fin[j2], load[j1], load[j2] = s1[0], s2[0], l1, l2
            nc = tot_cost - cost[j1] - cost[j2] + s1[4] + s2[4]
            nt = tot_tard - tard[j1] - tard[j2] + s1[2] + s2[2]
            nl = tot_late - late[j1] - late[j2] + s1[3] + s2[3]
            nf = tot_fsum - fsum[j1] - fsum[j2] + s1[5] + s2[5]
            nld = tot_load - ol1 - ol2 + l1 + l2
            new_fit = eval_fit(max(fin), nc, max(load), min(load), nld, nt, nl, nf)
            delta = new_fit - cur_fit
            if delta <= 0.0 or random_f() < exp(-delta / T):
                assign[i] = j2
                queues[j1], queues[j2] = q1, q2
                tard[j1], tard[j2] = s1[2], s2[2]
                late[j1], late[j2] = s1[3], s2[3]
                cost[j1], cost[j2] = s1[4], s2[4]
                fsum[j1], fsum[j2] = s1[5], s2[5]
                tot_cost, tot_tard, tot_late, tot_fsum, tot_load = nc, nt, nl, nf, nld
                cur_fit = new_fit
                if cur_fit < best_fit:
                    best_fit = cur_fit
                    best_assign = list(assign)
            else:
                fin[j1], fin[j2], load[j1], load[j2] = of1, of2, ol1, ol2
        else:
            # Swap 2 task di VM berbeda (30% melibatkan minimal 1 task berat)
            if r < 0.76:
                i = heavy[randrange(n_heavy)]
            else:
                i = randrange(n)
            k = randrange(n)
            j1, j2 = assign[i], assign[k]
            if j1 == j2 or j2 not in elig_set[i] or j1 not in elig_set[k]:
                continue

            q1 = [x for x in queues[j1] if x != i]
            rk = edd_rank[k]
            pos = len(q1)
            for idx in range(len(q1)):
                if edd_rank[q1[idx]] > rk:
                    pos = idx
                    break
            q1.insert(pos, k)

            q2 = [x for x in queues[j2] if x != k]
            ri = edd_rank[i]
            pos = len(q2)
            for idx in range(len(q2)):
                if edd_rank[q2[idx]] > ri:
                    pos = idx
                    break
            q2.insert(pos, i)

            s1 = vm_stats(j1, q1)
            s2 = vm_stats(j2, q2)
            l1, l2 = s1[1] / pes[j1], s2[1] / pes[j2]

            of1, of2, ol1, ol2 = fin[j1], fin[j2], load[j1], load[j2]
            fin[j1], fin[j2], load[j1], load[j2] = s1[0], s2[0], l1, l2
            nc = tot_cost - cost[j1] - cost[j2] + s1[4] + s2[4]
            nt = tot_tard - tard[j1] - tard[j2] + s1[2] + s2[2]
            nl = tot_late - late[j1] - late[j2] + s1[3] + s2[3]
            nf = tot_fsum - fsum[j1] - fsum[j2] + s1[5] + s2[5]
            nld = tot_load - ol1 - ol2 + l1 + l2
            new_fit = eval_fit(max(fin), nc, max(load), min(load), nld, nt, nl, nf)
            delta = new_fit - cur_fit
            if delta <= 0.0 or random_f() < exp(-delta / T):
                assign[i], assign[k] = j2, j1
                queues[j1], queues[j2] = q1, q2
                tard[j1], tard[j2] = s1[2], s2[2]
                late[j1], late[j2] = s1[3], s2[3]
                cost[j1], cost[j2] = s1[4], s2[4]
                fsum[j1], fsum[j2] = s1[5], s2[5]
                tot_cost, tot_tard, tot_late, tot_fsum, tot_load = nc, nt, nl, nf, nld
                cur_fit = new_fit
                if cur_fit < best_fit:
                    best_fit = cur_fit
                    best_assign = list(assign)
            else:
                fin[j1], fin[j2], load[j1], load[j2] = of1, of2, ol1, ol2

    return best_fit, best_assign


# ---------------------------------------------------------------- Schedule untuk VNS tahap C
class Schedule:
    """Representasi jadwal untuk membangkitkan tetangga VNS tahap C."""

    def __init__(self, model, assign):
        self.model = model
        self.assign = list(assign)
        self.queues = model.vm_queues(self.assign)
        self.stats = [model.vm_stats(j, self.queues[j]) for j in range(model.m)]
        self.fitness = model.combine(*zip(*self.stats))

    def try_move(self, changes):
        model = self.model
        by_deadline = model.edd_key.__getitem__
        new_queues = {}
        for i, new_vm in changes:
            old_vm = self.assign[i]
            for j in (old_vm, new_vm):
                if j not in new_queues:
                    new_queues[j] = list(self.queues[j])
            new_queues[old_vm].remove(i)
            bisect.insort(new_queues[new_vm], i, key=by_deadline)

        new_stats = list(self.stats)
        for j, queue in new_queues.items():
            new_stats[j] = model.vm_stats(j, queue)
        new_fitness = model.combine(*zip(*new_stats))
        move = {"changes": changes, "queues": new_queues, "stats": new_stats, "fitness": new_fitness}
        return new_fitness, move

    def apply(self, move):
        for i, new_vm in move["changes"]:
            self.assign[i] = new_vm
        for j, queue in move["queues"].items():
            self.queues[j] = queue
        self.stats = move["stats"]
        self.fitness = move["fitness"]

    def similar_swap(self, rng):
        model = self.model
        i = rng.randrange(model.n)
        offset = rng.randint(1, SIMILAR_RANGE) * (1 if rng.random() < 0.5 else -1)
        rank = model.length_rank[i] + offset
        if not 0 <= rank < model.n:
            return None
        k = model.by_length[rank]
        vm_i, vm_k = self.assign[i], self.assign[k]
        if vm_i == vm_k or vm_k not in model.elig_set[i] or vm_i not in model.elig_set[k]:
            return None
        return [(i, vm_k), (k, vm_i)]

    def neighbor(self, rng):
        r = rng.random()
        if r < P_SIMILAR:
            return self.similar_swap(rng)
        if r < P_SIMILAR + P_CRITICAL:
            return self.random_move(rng, 0.0, 1.0)
        return self.random_move(rng, 0.6, 0.0)

    def random_move(self, rng, p_relocate=0.45, p_critical=0.20):
        model = self.model
        r = rng.random()
        if r < p_relocate + p_critical:
            if r < p_relocate:
                i = rng.randrange(model.n)
            else:
                slowest = max(range(model.m), key=lambda j: self.stats[j][0])
                queue = self.queues[slowest]
                if not queue:
                    return None
                i = queue[rng.randrange(len(queue))]
            options = model.eligible[i]
            j = options[rng.randrange(len(options))]
            if j == self.assign[i]:
                return None
            return [(i, j)]
        i = rng.randrange(model.n)
        k = rng.randrange(model.n)
        vm_i, vm_k = self.assign[i], self.assign[k]
        if vm_i == vm_k or vm_k not in model.elig_set[i] or vm_i not in model.elig_set[k]:
            return None
        return [(i, vm_k), (k, vm_i)]


# ---------------------------------------------------------------- heuristik konstruktif
def list_schedule(model, order):
    pe_free = [[0.0] * model.pes[j] for j in range(model.m)]
    assign = [0] * model.n
    for i in order:
        best_vm, best_finish = model.eligible[i][0], math.inf
        et_i = model.exec_time[i]
        for j in model.eligible[i]:
            finish = min(pe_free[j]) + et_i[j]
            if finish < best_finish:
                best_vm, best_finish = j, finish
        pes = pe_free[best_vm]
        pes[pes.index(min(pes))] = best_finish
        assign[i] = best_vm
    return assign


def edd_mct(model):
    return list_schedule(model, model.edd_order)


def max_min(model):
    return list_schedule(model, sorted(range(model.n), key=lambda i: -model.lengths[i]))


def min_min(model):
    return list_schedule(model, sorted(range(model.n), key=lambda i: model.lengths[i]))


def topsis(model, weights=(0.35, 0.25, 0.30, 0.10)):
    pe_free = [[0.0] * model.pes[j] for j in range(model.m)]
    load = [0.0] * model.m
    assign = [0] * model.n
    for i in model.edd_order:
        candidates = model.eligible[i]
        if len(candidates) == 1:
            chosen = candidates[0]
        else:
            rows = []
            et_i = model.exec_time[i]
            dl_i = model.deadline[i]
            for j in candidates:
                e = et_i[j]
                finish = min(pe_free[j]) + e
                cost = e * model.rate[j]
                lateness = max(0.0, finish - dl_i)
                vm_load = (load[j] + e) / model.pes[j]
                rows.append((finish, cost, lateness, vm_load))
            norms = [math.sqrt(sum(row[c] ** 2 for row in rows)) or 1.0 for c in range(4)]
            V = [[weights[c] * row[c] / norms[c] for c in range(4)] for row in rows]
            ideal = [min(v[c] for v in V) for c in range(4)]
            anti = [max(v[c] for v in V) for c in range(4)]
            best_k, best_score = 0, -1.0
            for k, v in enumerate(V):
                d_plus = math.sqrt(sum((v[c] - ideal[c]) ** 2 for c in range(4)))
                d_minus = math.sqrt(sum((v[c] - anti[c]) ** 2 for c in range(4)))
                score = d_minus / (d_plus + d_minus) if d_plus + d_minus > 0 else 1.0
                if score > best_score:
                    best_k, best_score = k, score
            chosen = candidates[best_k]
        e = model.exec_time[i][chosen]
        pes = pe_free[chosen]
        pes[pes.index(min(pes))] += e
        load[chosen] += e
        assign[i] = chosen
    return assign


def cost_cap_build(model, cap_mult):
    """Konstruksi sadar-biaya: tempatkan task (terbesar dulu) ke VM termurah (biaya/MI terkecil)
    yang masih selesai <= cap_mult * makespan_norm; fallback ke VM tercepat."""
    cap = cap_mult * model.makespan_norm
    pe_free = [[0.0] * model.pes[j] for j in range(model.m)]
    cpm = model.cost_per_mi
    assign = [0] * model.n
    order = sorted(range(model.n), key=lambda i: (-model.lengths[i], model.deadline[i], i))
    for i in order:
        best_j = None
        best_key = None
        et_i = model.exec_time[i]
        for j in model.eligible[i]:
            f = min(pe_free[j]) + et_i[j]
            if f <= cap:
                key = (0, cpm[j], f)
            else:
                key = (1, f, cpm[j])
            if best_key is None or key < best_key:
                best_key = key
                best_j = j
        pf = pe_free[best_j]
        pf[pf.index(min(pf))] += et_i[best_j]
        assign[i] = best_j
    return assign


HEURISTICS = {"edd": edd_mct, "topsis": topsis, "maxmin": max_min, "minmin": min_min}


def build_diverse_starts(model):
    """Bangun pool jadwal awal beragam (4 heuristik + sweep cost-cap) dan urutkan menurut surrogate."""
    pool = []
    seen = set()
    for name, fn in HEURISTICS.items():
        a = fn(model)
        key = tuple(a)
        if key not in seen:
            seen.add(key)
            pool.append((model.fitness(a), a, name))
    for alpha in COST_CAP_ALPHAS:
        a = cost_cap_build(model, alpha)
        key = tuple(a)
        if key not in seen:
            seen.add(key)
            pool.append((model.fitness(a), a, f"cc_{alpha}"))
    pool.sort(key=lambda x: x[0])
    return pool


# ---------------------------------------------------------------- evaluator resmi
class Evaluator:
    """Pembungkus evaluate() dengan cache (assign, prio), mendukung optimasi prio per-VM."""

    def __init__(self, evaluate, model):
        self.evaluate = evaluate
        self.model = model
        self.cache = {}
        self.best_fitness = math.inf
        self.best_assign = None
        self.best_prio = None
        self.best_surr_sla = math.inf
        self.exhausted = False

    def remaining(self):
        return 0 if self.exhausted else self.evaluate.remaining

    def eval_pairs(self, pairs, surr_slas=None):
        """Evaluasi daftar (assign, prio). Bila fitness resmi seri (4 angka penting),
        pilih yang SLA surrogate-nya lebih kecil untuk menjaga Compliance (K)."""
        result = [None] * len(pairs)
        pending = []
        positions = {}
        for k, (a, p) in enumerate(pairs):
            key = (tuple(a), tuple(p))
            if key in self.cache:
                result[k] = self.cache[key]
            elif key in positions:
                positions[key].append(k)
            else:
                positions[key] = [k]
                pending.append((key, a, p))

        while pending and self.remaining() > 0:
            size = min(256, self.remaining())
            batch, pending = pending[:size], pending[size:]
            try:
                responses = self.evaluate([(list(a), list(p)) for _, a, p in batch])
            except BudgetExhausted:
                self.exhausted = True
                responses = []
            for (key, a, p), r in zip(batch, responses):
                fitness = r.fitness if r.feasible and r.fitness is not None else math.inf
                self.cache[key] = fitness
                for idx in positions[key]:
                    result[idx] = fitness
                sla_k = surr_slas[positions[key][0]] if surr_slas is not None else math.inf
                if fitness < self.best_fitness or (fitness == self.best_fitness and sla_k < self.best_surr_sla):
                    self.best_fitness = fitness
                    self.best_assign = list(a)
                    self.best_prio = list(p)
                    self.best_surr_sla = sla_k
        return result

    def __call__(self, assigns, optimize_prio=False, polish_2pe=False, polish_1pe=False):
        if optimize_prio:
            pairs = []
            slas = []
            for a in assigns:
                p, oq = self.model.optimize_prio(a, polish_2pe=polish_2pe, polish_1pe=polish_1pe)
                _, sla = self.model.fitness_with_queues(oq)
                pairs.append((a, p))
                slas.append(sla)
            return self.eval_pairs(pairs, slas)
        pairs = [(a, self.model.prio(a)) for a in assigns]
        return self.eval_pairs(pairs)

    def final(self):
        sdk_best = getattr(self.evaluate, "best", None)
        if sdk_best is not None and self.evaluate.best_fitness < self.best_fitness:
            assign, prio = sdk_best
            return list(assign), list(prio)
        return self.best_assign, self.best_prio


# ---------------------------------------------------------------- tahap A: jadwal awal
def initial_schedules(models, evaluator):
    """Evaluasi 2 konstruksi terbaik per varian panjang (6 FE total) agar hemat budget < 10%."""
    pool = []
    for version, model in models.items():
        starts = build_diverse_starts(model)
        # ambil terbaik keseluruhan + terbaik dari kategori berbeda (heuristik vs cost-cap)
        first = starts[0]
        pool.append((first[1], version, first[2]))
        first_is_cc = first[2].startswith("cc_")
        for _, a, nm in starts[1:]:
            if nm.startswith("cc_") != first_is_cc:
                pool.append((a, version, nm))
                break

    fits = evaluator([a for a, _, _ in pool], optimize_prio=False)
    ranked = sorted(zip(fits, range(len(pool))), key=lambda x: x[0])
    best_fit, best_k = ranked[0]
    best_version = pool[best_k][1]
    log(f"[A] versi={best_version} best={best_fit} via {pool[best_k][2]} FE={evaluator.evaluate.used}")
    return best_version


# ---------------------------------------------------------------- tahap I: identifikasi panjang task
def rounding_step(y):
    return 10 ** (math.floor(math.log10(abs(y))) - 3)


def probe_groups(model):
    groups = {}
    for i in range(model.n):
        j = min(model.eligible[i], key=lambda j: (model.mips[j] * model.pes[j], j))
        groups.setdefault((model.mips[j], model.pes[j]), []).append(i)
    return groups


def make_base(model, assign, candidates, keep_off):
    assign = list(assign)
    finish = model.vm_finish(assign)
    vm = min(candidates, key=lambda j: finish[j])
    for i in sorted(range(model.n), key=lambda i: -model.lengths[i]):
        others = max(f for j, f in enumerate(finish) if j != vm)
        if finish[vm] >= CRITICAL_MARGIN * others:
            break
        if assign[i] != vm and vm in model.elig_set[i] and i not in keep_off:
            assign[i] = vm
            finish = model.vm_finish(assign)
    return assign, vm


class Base:
    def __init__(self, model, assign, vm, tasks):
        self.assign = assign
        self.vm = vm
        self.front = model.pes[vm] > 1
        self.tasks = tasks
        self.prio = model.prio(assign)
        on_vm = [self.prio[i] for i in range(model.n) if assign[i] == vm] or [0]
        self.probe_prio = (min(on_vm) - 1) if self.front else (max(on_vm) + 1)
        self.fitness = None

    def request(self, i=None):
        if i is None:
            return list(self.assign), list(self.prio)
        assign, prio = list(self.assign), list(self.prio)
        assign[i] = self.vm
        prio[i] = self.probe_prio
        return assign, prio


def plan_probes(model, assign, allowed):
    bases = []
    for (mips, pes), group in sorted(probe_groups(model).items()):
        candidates = [j for j in range(model.m) if model.mips[j] == mips and model.pes[j] == pes]
        todo = [i for i in group if i in allowed]
        for keep_off in (set(), None):
            if not todo:
                break
            if keep_off is None:
                keep_off = set(todo)
                candidates = [j for j in candidates if j != bases[-1].vm] or candidates
            base_assign, vm = make_base(model, assign, candidates, keep_off)
            tasks = [i for i in todo if base_assign[i] != vm]
            bases.append(Base(model, base_assign, vm, tasks))
            todo = [i for i in todo if base_assign[i] == vm]
    return bases


def run_probes(evaluate, bases, timer):
    """Jalankan probe dan ukur rata-rata waktu per FE untuk penjadwalan tahap B/C."""
    requests, owners = [], []
    for base in bases:
        requests.append(base.request())
        owners.append((base, None))
        for i in base.tasks:
            requests.append(base.request(i))
            owners.append((base, i))
    results = []
    f0 = timer.frac()
    fe0 = evaluate.used
    step = 64 if (bases and len(bases[0].assign) >= 600) else 256
    for start in range(0, len(requests), step):
        size = min(step, evaluate.remaining, len(requests) - start)
        if size <= 0 or not timer.left(PROBE_TIME_LIMIT):
            break
        try:
            responses = evaluate(requests[start:start + size])
        except BudgetExhausted:
            break
        for (base, i), r in zip(owners[start:start + size], responses):
            fitness = r.fitness if r.feasible else None
            if i is None:
                base.fitness = fitness
            elif fitness is not None and base.fitness is not None:
                results.append((base, i, fitness))
    fe_done = evaluate.used - fe0
    frac_per_fe = (timer.frac() - f0) / fe_done if fe_done > 0 else 0.0
    return results, frac_per_fe


def solve_lengths(twin, prior, results):
    lengths = list(prior)
    for _ in range(SOLVE_PASSES):
        for i in range(twin.n):
            twin.set_length(i, lengths[i])
        base_stats = {}
        for base, _, _ in results:
            if id(base) not in base_stats:
                queues = twin.vm_queues(base.assign)
                base_stats[id(base)] = (queues, [twin.vm_stats(j, queues[j]) for j in range(twin.m)])

        new_lengths = list(lengths)
        for base, i, fitness in results:
            queues, stats = base_stats[id(base)]
            a, vm = base.assign[i], base.vm
            queue_a = [t for t in queues[a] if t != i]
            queue_vm = [i] + queues[vm] if base.front else queues[vm] + [i]

            def delta(x):
                twin.set_length(i, x)
                before, after = list(stats), list(stats)
                before[a] = twin.vm_stats(a, queues[a])
                before[vm] = twin.vm_stats(vm, queues[vm])
                after[a] = twin.vm_stats(a, queue_a)
                after[vm] = twin.vm_stats(vm, queue_vm)
                return twin.combine(*zip(*after)) - twin.combine(*zip(*before))

            x1, x2 = 0.5 * prior[i], 1.5 * prior[i]
            d1, d2 = delta(x1), delta(x2)
            twin.set_length(i, lengths[i])
            slope = (d2 - d1) / (x2 - x1)
            if slope <= 0:
                continue
            measured = x1 + (fitness - base.fitness - d1) / slope
            var_measured = (0.41 * rounding_step(fitness) / slope) ** 2
            var_prior = (PRIOR_SD * prior[i]) ** 2
            combined = (measured / var_measured + prior[i] / var_prior) / (1.0 / var_measured + 1.0 / var_prior)
            new_lengths[i] = max(0.05 * prior[i], combined)
        lengths = new_lengths
    return lengths


def filter_informative_tasks(model, prior):
    """Urutkan task dari terpanjang dan lewati task mikro yang sinyal makespan-nya
    di bawah resolusi pembulatan evaluator (~1.2 * ulp)."""
    # Perkirakan ulp pada jadwal dasar (~2.0-4.0 -> ulp = 0.001)
    est_ulp = 0.001
    min_sig = MIN_SIGNAL_ULP * est_ulp
    informative = []
    for i in sorted(range(model.n), key=lambda idx: -prior[idx]):
        # VM termurah untuk task i (mips terendah)
        min_mips = min(model.mips[j] for j in model.eligible[i])
        sig = model.w_makespan * (prior[i] / min_mips) / model.makespan_norm
        if sig >= min_sig:
            informative.append(i)
    return informative


def run_stage_sa_and_eval(model, evaluator, rng, timer, until, n_starts=1, sla_boosts=(1.0,)):
    """Jalankan SA cepat dari pool start konstruktif beragam + optimasi prio, lalu evaluasi resmi."""
    starts = build_diverse_starts(model)
    pool = [starts[0][1]]
    if n_starts > 1:
        first_nm = starts[0][2]
        # Tambahkan start dari kategori berbeda (heuristik kecepatan vs cost-cap) dan variasi alpha
        for _, a, nm in starts[1:]:
            if nm.startswith("cc_") != first_nm.startswith("cc_"):
                pool.append(a)
                break
        if len(pool) < n_starts:
            for _, a, nm in starts[1:]:
                if a not in pool and nm in ("cc_1.6", "cc_1.85", "maxmin", "topsis"):
                    pool.append(a)
                    if len(pool) >= n_starts:
                        break
        for _, a, _ in starts[1:]:
            if len(pool) >= n_starts:
                break
            if a not in pool:
                pool.append(a)
    if evaluator.best_assign is not None and n_starts == 1:
        pool.append(evaluator.best_assign)

    start_f = timer.frac()
    rem = max(1e-4, until - start_f)

    if len(pool) > 1 and n_starts > 1 and rem > 0.04:
        # Screening pada start beragam (25% waktu), lalu 1 rantai polish panjang + lanjutan SLA
        screen_span = rem * 0.25
        per_s = screen_span / len(pool)
        screened = []
        for idx, a in enumerate(pool):
            t_end = start_f + (idx + 1) * per_s
            if not timer.left(t_end):
                break
            f, cand = fast_anneal(model, a, rng, timer, t_end, T0_rel=0.018, T1_rel=5e-5, sla_mult=1.0)
            screened.append((f, cand))
        screened.sort(key=lambda x: x[0])
        top1 = screened[0][1] if screened else pool[0]

        candidates = []
        if len(sla_boosts) == 1:
            _, cand = fast_anneal(model, top1, rng, timer, until, T0_rel=0.012, T1_rel=1e-5, sla_mult=sla_boosts[0])
            candidates.append((cand, sla_boosts[0]))
        else:
            polish_rem = max(1e-4, until - timer.frac())
            t_mid = timer.frac() + polish_rem * 0.70
            _, c1 = fast_anneal(model, top1, rng, timer, t_mid, T0_rel=0.012, T1_rel=1e-5, sla_mult=sla_boosts[0])
            candidates.append((c1, sla_boosts[0]))
            _, c2 = fast_anneal(model, c1, rng, timer, until, T0_rel=0.004, T1_rel=1e-5, sla_mult=sla_boosts[1])
            candidates.append((c2, sla_boosts[1]))
    else:
        best_start = min(pool, key=model.fitness)
        _, cand = fast_anneal(model, best_start, rng, timer, until, T0_rel=0.015, T1_rel=1e-5, sla_mult=sla_boosts[0])
        candidates = [(cand, sla_boosts[0])]

    # Evaluasi kandidat hasil SA dengan optimasi prio sadar-makespan global (plus EDD bila early)
    pairs = []
    slas = []
    for cand, sm in candidates:
        p_opt, oq = model.optimize_prio(cand, sla_mult=sm, polish_2pe=True)
        _, sla = model.fitness_with_queues(oq)
        pairs.append((cand, p_opt))
        slas.append(sla)
        # Sertakan versi EDD murni untuk kandidat pertama sebagai pengaman bila masih ada galat panjang
        p_edd = model.prio(cand)
        if p_edd != p_opt:
            pairs.append((cand, p_edd))
            slas.append(sla + 1e-6)
    evaluator.eval_pairs(pairs, slas)


def identify(problem, evaluate, evaluator, prior_model, rng, timer):
    """Tahap I 2-tahap: probe task informatif saja, SA cepat sebelum 10% budget,
    lalu sisa task informatif."""
    prior = list(prior_model.lengths)
    informative = filter_informative_tasks(prior_model, prior)
    limit = int(MAX_PROBE_SHARE * evaluate.remaining)
    target_tasks = informative[:limit]

    early = max(0, int(EARLY_SHARE * problem.budget) - EARLY_RESERVE)
    if len(target_tasks) <= early:
        stages = [target_tasks, []]
    else:
        stages = [target_tasks[:early], target_tasks[early:]]

    model, results = prior_model, []
    frac_per_fe = 0.0
    for k, tasks in enumerate(stages):
        if not tasks or not timer.left(PROBE_TIME_LIMIT):
            continue
        bases = plan_probes(model, edd_mct(model), set(tasks))
        res_k, fpf = run_probes(evaluate, bases, timer)
        results += res_k
        if fpf > 0.0:
            frac_per_fe = fpf
        model = Model(problem, solve_lengths(Model(problem, list(prior)), prior, results))
        log(f"[I] tahap {k + 1}: {len(bases)} dasar, {len(results)}/{len(informative)}/{problem.n} task, FE={evaluate.used}")
        if k == 0 and stages[1]:
            # Sebelum checkpoint 10%: jalankan SA cepat + optimize_prio dan evaluasi!
            evaluator.model = model
            t_early_end = min(PROBE_TIME_LIMIT, timer.frac() + EARLY_SA_TIME)
            # Evaluasi juga konstruksi terbaik di model parsial sebagai pengaman
            starts0 = build_diverse_starts(model)
            evaluator([starts0[0][1]], optimize_prio=False)
            run_stage_sa_and_eval(model, evaluator, rng, timer, t_early_end, n_starts=2, sla_boosts=(1.0,))
            log(f"[I-early] best={evaluator.best_fitness} FE={evaluate.used}")
    return model, frac_per_fe


# ---------------------------------------------------------------- tahap B2: perbaikan SLA sadar-urutan (baru di v9)
def ordered_stats(model, j, q):
    """Statistik VM j dengan urutan terbaik: EDD vs Moore-Hodgson (hanya VM 1-PE yang punya task terlambat).
    Kriteria pemilihan sama persis dengan Model.optimize_prio, jadi konsisten dengan jadwal yang dikirim."""
    s = model.vm_stats(j, q)
    if model.pes[j] == 1 and model.w_sla > 0.0 and s[3] > 0 and len(q) > 1:
        s2 = model.vm_stats(j, model.moore_hodgson_1pe(j, q))
        Mn = model.makespan_norm
        if s2[2] / Mn + s2[3] < s[2] / Mn + s[3] - 1e-12:
            return s2
    return s


def sla_repair(model, evaluator, rng, timer, until):
    """Descent murni (tanpa FE) dari jadwal terbaik: pindah/tukar task di VM yang punya task terlambat,
    objektif = fitness surrogate penuh dengan urutan MH per VM. Evaluasi 1 FE di akhir bila membaik."""
    if not model.has_deadline or model.w_sla <= 0.0 or evaluator.best_assign is None:
        return
    n, m = model.n, model.m
    assign = list(evaluator.best_assign)
    queues = model.vm_queues(assign)
    stats = [ordered_stats(model, j, queues[j]) for j in range(m)]
    cur = model.combine(*zip(*stats))
    start_cur = cur
    rank_key = model.edd_rank.__getitem__
    elig, elig_set = model.eligible, model.elig_set
    moves = accepted = 0
    while True:
        if (moves & 15) == 0 and not timer.left(until):
            break
        moves += 1
        late_vms = [j for j in range(m) if stats[j][3] > 0]
        if not late_vms:
            break
        if rng.random() < 0.6:
            j1 = late_vms[rng.randrange(len(late_vms))]
            q = queues[j1]
            if not q:
                continue
            i = q[rng.randrange(len(q))]
            opts = elig[i]
            j2 = opts[rng.randrange(len(opts))]
            if j2 == j1:
                continue
            q1 = [x for x in queues[j1] if x != i]
            q2 = list(queues[j2])
            bisect.insort(q2, i, key=rank_key)
            changes = ((i, j2),)
        else:
            i = rng.randrange(n)
            k = rng.randrange(n)
            j1, j2 = assign[i], assign[k]
            if j1 == j2 or j2 not in elig_set[i] or j1 not in elig_set[k]:
                continue
            q1 = [x for x in queues[j1] if x != i]
            bisect.insort(q1, k, key=rank_key)
            q2 = [x for x in queues[j2] if x != k]
            bisect.insort(q2, i, key=rank_key)
            changes = ((i, j2), (k, j1))
        s1 = ordered_stats(model, j1, q1)
        s2 = ordered_stats(model, j2, q2)
        new_stats = list(stats)
        new_stats[j1], new_stats[j2] = s1, s2
        new_fit = model.combine(*zip(*new_stats))
        if new_fit < cur - 1e-12:
            for ii, jj in changes:
                assign[ii] = jj
            queues[j1], queues[j2] = q1, q2
            stats = new_stats
            cur = new_fit
            accepted += 1
    log(f"[B2] SLA repair: {accepted}/{moves} langkah diterima, surrogate {start_cur:.5f} -> {cur:.5f}")
    if cur < start_cur - 1e-9:
        evaluator([assign], optimize_prio=True, polish_2pe=True)
        log(f"[B2] best={evaluator.best_fitness} FE={evaluator.evaluate.used}")


# ---------------------------------------------------------------- tahap C: VNS
def touched_vms(S, changes):
    vms = set()
    for i, new_vm in changes:
        vms.add(S.assign[i])
        vms.add(new_vm)
    return vms


def local_search(model, evaluator, rng, timer):
    """Variable Neighborhood Search terarah evaluator dalam ruang prio optimal."""
    S = Schedule(model, evaluator.best_assign)
    current = evaluator.best_fitness
    improved = merged = plateau = 0
    while timer.left() and evaluator.remaining() > 0:
        neighbors = []
        for _ in range(N_NEIGHBORS):
            changes = S.neighbor(rng)
            if changes is None:
                continue
            new_fitness, move = S.try_move(changes)
            neighbors.append((new_fitness, changes, move))
        neighbors.sort(key=lambda x: x[0])

        explore = []
        for _ in range(EXPLORE * 4):
            if len(explore) >= EXPLORE:
                break
            changes = S.similar_swap(rng)
            if changes is not None:
                explore.append((0.0, changes, S.try_move(changes)[1]))

        chosen, seen = [], set()
        limit = BATCH - EXPLORE
        for group in (neighbors, explore):
            for _, changes, move in group:
                a = list(S.assign)
                for i, j in changes:
                    a[i] = j
                key = tuple(a)
                if key in seen:
                    continue
                seen.add(key)
                chosen.append((a, changes, move))
                if len(chosen) >= limit:
                    break
            limit = BATCH
        if not chosen:
            continue

        fits = evaluator([a for a, _, _ in chosen], optimize_prio=True)
        fits = [f if f is not None else math.inf for f in fits]
        ranked = sorted(range(len(chosen)), key=lambda idx: fits[idx])
        best_k = ranked[0]

        if fits[best_k] < current:
            combined, combined_fit = None, fits[best_k]
            if MERGE:
                used = set()
                merged_changes = []
                for k in ranked:
                    if fits[k] >= current:
                        break
                    vms = touched_vms(S, chosen[k][1])
                    if vms & used:
                        continue
                    used |= vms
                    merged_changes += chosen[k][1]
                if len(merged_changes) > len(chosen[best_k][1]):
                    a = list(S.assign)
                    for i, j in merged_changes:
                        a[i] = j
                    fit = evaluator([a], optimize_prio=True)[0]
                    if fit is not None and fit < combined_fit:
                        combined, combined_fit = a, fit
            if combined is not None:
                S = Schedule(model, combined)
                merged += 1
            else:
                S.apply(chosen[best_k][2])
            current = combined_fit
            improved += 1
        elif PLATEAU and fits[best_k] == current:
            S.apply(chosen[best_k][2])
            plateau += 1
    log(f"[C] VNS: {improved} perbaikan ({merged} gabungan), {plateau} plateau, best={evaluator.best_fitness}")


# ---------------------------------------------------------------- utama
def choose_end_of_anneal(evaluator, frac_per_fe):
    """Sisakan waktu cukup untuk VNS tahap C; selebihnya dipakai SA tahap B."""
    if frac_per_fe <= 0.0:
        return MAX_END_B
    needed = evaluator.remaining() * frac_per_fe * 1.05
    end = 1.0 - needed
    return min(MAX_END_B, max(MIN_END_B, end))


def solve(problem, evaluate, rng):
    timer = Timer(problem)
    models = {version: Model(problem, L) for version, L in length_variants(problem).items()}
    evaluator = Evaluator(evaluate, models["raw"])
    log(f"n={problem.n} m={problem.m} budget={problem.budget} cpu={problem.cpu_limit_s}s "
        f"keluarga={problem.family}")

    try:
        best_ver = initial_schedules(models, evaluator)
        prior_md = models["blend"] if problem.family != "SYN" else models[best_ver]
        model, frac_per_fe = identify(problem, evaluate, evaluator, prior_md, rng, timer)
        evaluator.model = model

        # Tahap B: Multi-start Fast SA + optimasi prio (LANGSUNG setelah identifikasi, sebelum 25% FE!)
        end_b = choose_end_of_anneal(evaluator, frac_per_fe)
        if timer.left(end_b):
            log(f"[B] Multi-start SA sampai t={end_b:.2f} (FE={evaluate.used})")
            # v9: sisihkan REPAIR_TIME di ujung tahap B untuk sla_repair (B2)
            end_sa = end_b - REPAIR_TIME
            if end_sa < timer.frac() + 0.05:
                end_sa = end_b
            run_stage_sa_and_eval(model, evaluator, rng, timer, end_sa, n_starts=3, sla_boosts=SLA_BOOSTS)
            log(f"[B] best={evaluator.best_fitness} FE={evaluate.used}")
            if end_sa < end_b:
                sla_repair(model, evaluator, rng, timer, end_b)

        # Tahap C: VNS terarah evaluator
        if timer.left():
            local_search(model, evaluator, rng, timer)
            # Poles final 2-PE (dan 1-PE, baru di v9) pada jadwal terbaik
            if evaluator.remaining() > 0 and evaluator.best_assign is not None:
                evaluator([evaluator.best_assign], optimize_prio=True, polish_2pe=True, polish_1pe=True)
    except BudgetExhausted:
        pass

    assign, prio = evaluator.final()
    log(f"selesai best={evaluator.best_fitness} FE={evaluate.used}/{problem.budget} t={timer.frac():.2f}")
    return assign, prio


if __name__ == "__main__":
    run(solve)