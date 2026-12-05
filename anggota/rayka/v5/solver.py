"""Hybrid task scheduling - Kelompok B-5.

Alur:
  A. Jadwal awal dari heuristik (EDD-MCT, TOPSIS, Max-Min, Min-Min) + simulated annealing singkat.
  B. Salp Swarm Optimization di surrogate (estimasi gratis).
  C. Local search: coba pindah/tukar task, simpan yang menurunkan fitness resmi.
"""
import bisect
import math
import sys
import time

import numpy as np
from soka_sdk import BudgetExhausted, run

# Rasio estimasi/aktual (median) per kelompok panjang task, dari calibration.json.
# Task pendek cenderung di-overestimate, task panjang di-underestimate.
MED_R = [1.3111, 1.2795, 1.2606, 1.3037, 1.2699, 1.2346, 1.1899, 1.1991, 1.1306, 1.0203,
         0.9967, 0.8918, 0.9969, 0.8758, 0.8384, 0.755, 0.7358, 0.7045, 0.6826, 0.645]
LATE_TOL = 0.05  # toleransi terlambat, sama dengan oracle

# Batas waktu sendiri (porsi dari batas resmi)
CPU_FRAC = 0.80
WALL_FRAC = 0.85

# Strategi per keluarga instance. Dari eksperimen: di GoCJ dan SDSC, jadwal yang dipoles di surrogate justru
# jadi titik awal yang jelek untuk local search; di SYN polesan surrogate (SA + Salp) membantu.
DIRECT_FAMILIES = ("GOCJ", "SDSC", "G", "S")  # langsung local search dari heuristik mentah

# Pembagian waktu (porsi dari batas waktu sendiri)
END_PHASE_A = 0.15
MIN_END_B = 0.20   # Salp minimal berjalan sampai sini
MAX_END_B = 0.50   # dan maksimal sampai sini
PROBE_BATCHES = 3  # batch local search untuk mengukur lama 1 evaluasi
MERGE = True       # gabungkan beberapa perbaikan dalam satu batch

# Parameter Salp Swarm
N_SALP = 16
SA_EVERY = 8   # tiap 8 iterasi, food source diperbaiki dengan SA
STEP = 0.5     # skala langkah leader

# Parameter local search tahap C
N_NEIGHBORS = 300
BATCH = 32
P_SIMILAR = 0.40    # porsi tetangga "tukar task berpanjang mirip" (dipakai saat probe/Salp)
P_CRITICAL = 0.20   # porsi tetangga "pindah task dari VM paling lama selesai"
EXPLORE = 8         # tetangga tukar-mirip yang dievaluasi tanpa saringan surrogate
MIN_SLOTS = 2       # jatah minimum slot evaluasi per jenis langkah
GEN_PER_SLOT = 10   # tetangga yang dibangkitkan per slot, lalu disaring surrogate
DECAY = 0.97        # seberapa cepat statistik keberhasilan lama dilupakan
SIMILAR_RANGE = 3   # tukar dengan task yang peringkat panjangnya selisih 1..3
PLATEAU = True      # terima langkah yang fitness resminya sama


def log(*args):
    print(*args, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- waktu
class Timer:
    """Batas waktu sendiri: CPU time dan wall time, mana yang lebih dulu habis."""

    def __init__(self, P, cpu_frac=CPU_FRAC, wall_frac=WALL_FRAC):
        self.cpu_start = time.process_time()
        self.wall_start = time.monotonic()
        self.cpu_limit = max(1e-3, P.cpu_limit_s * cpu_frac)
        self.wall_limit = max(1e-3, P.time_limit_s * wall_frac)

    def frac(self):
        cpu_used = (time.process_time() - self.cpu_start) / self.cpu_limit
        wall_used = (time.monotonic() - self.wall_start) / self.wall_limit
        return max(cpu_used, wall_used)

    def left(self, until=1.0):
        return self.frac() < until


# ---------------------------------------------------------------- koreksi estimasi panjang task
def calibrated_lengths(est):
    n = len(est)
    guess = list(est)
    for _ in range(8):  # diulang karena peringkat bisa berubah setelah dikoreksi
        order = sorted(range(n), key=lambda i: guess[i])
        new_guess = [0.0] * n
        for rank, i in enumerate(order):
            group = min(19, rank * 20 // n)
            new_guess[i] = est[i] / MED_R[group]
        guess = new_guess
    return guess


def length_variants(P):
    """Tiga versi panjang task: estimasi asli, terkoreksi, dan campuran keduanya."""
    raw = [float(x) for x in P.est_length]
    calib = calibrated_lengths(raw)
    blend = [math.sqrt(a * b) for a, b in zip(raw, calib)]
    return {"raw": raw, "calib": calib, "blend": blend}


# ---------------------------------------------------------------- surrogate
class Model:
    """Hitung fitness dari panjang task tebakan (rumus sama dengan oracle). Urutan dalam VM = EDD."""

    def __init__(self, P, lengths):
        n, m = P.n, P.m
        self.n = n
        self.m = m
        self.lengths = lengths
        self.pes = list(P.pes)
        self.rate = list(P.rate)
        self.mips = list(P.mips)
        self.eligible = [P.eligible_vms(i) for i in range(n)]

        # task diurutkan dari yang terpendek, untuk mencari pasangan berpanjang mirip
        self.by_length = sorted(range(n), key=lambda i: lengths[i])
        self.length_rank = [0] * n
        for rank, i in enumerate(self.by_length):
            self.length_rank[i] = rank

        # waktu eksekusi task i di VM j
        self.exec_time = [[lengths[i] / self.mips[j] for j in range(m)] for i in range(n)]

        # urutan EDD: deadline terdekat dulu, seri dipecah dengan id task
        if P.deadline is not None:
            self.deadline = list(P.deadline)
        else:
            self.deadline = [math.inf] * n
        self.edd_key = [(self.deadline[i], i) for i in range(n)]
        self.edd_order = sorted(range(n), key=lambda i: self.edd_key[i])

        w = P.weights
        self.w_makespan = w["makespan"]
        self.w_cost = w["cost"]
        self.w_imbalance = w["imbalance"]
        self.w_sla = w.get("sla", 0.0) if P.deadline is not None else 0.0
        self.w_response = w.get("response", 0.0)
        self.penalty_weight = w.get("lambda", 3.0)
        self.makespan_norm = P.bounds["makespan_norm"]
        self.cost_norm = P.bounds["cost_norm"]
        self.deadline_global = P.constraints.get("deadline_s")
        self.cost_max = P.constraints.get("cost_max")

    def combine(self, finish, busy, tardiness, late, cost, finish_sum):
        """Gabungkan statistik per VM menjadi satu nilai fitness."""
        n, m = self.n, self.m
        makespan = max(finish)
        total_cost = sum(cost)
        load = [busy[j] / self.pes[j] for j in range(m)]
        mean_load = sum(load) / m
        imbalance = (max(load) - min(load)) / mean_load if mean_load > 0 else 0.0

        fitness = self.w_makespan * makespan / self.makespan_norm
        fitness += self.w_cost * total_cost / self.cost_norm
        fitness += self.w_imbalance * imbalance
        if self.w_response:
            fitness += self.w_response * (sum(finish_sum) / n) / self.makespan_norm
        if self.w_sla:
            fitness += self.w_sla * (sum(tardiness) / n / self.makespan_norm + sum(late) / n)

        penalty = 0.0
        if self.deadline_global:
            penalty += max(0.0, makespan - self.deadline_global) / self.deadline_global
        if self.cost_max:
            penalty += max(0.0, total_cost - self.cost_max) / self.cost_max
        return fitness + self.penalty_weight * penalty

    def vm_stats(self, j, tasks):
        """Statistik satu VM bila menjalankan `tasks` sesuai urutan."""
        pe_free = [0.0] * self.pes[j]
        busy = tardiness = finish_sum = 0.0
        late = 0
        for i in tasks:
            e = self.exec_time[i][j]
            k = 0 if len(pe_free) == 1 else pe_free.index(min(pe_free))  # PE yang paling cepat kosong
            pe_free[k] += e
            done = pe_free[k]
            busy += e
            finish_sum += done
            over = done - self.deadline[i]
            if over > 0:
                tardiness += over
                if over > LATE_TOL:
                    late += 1
        return max(pe_free), busy, tardiness, late, busy * self.rate[j], finish_sum

    def vm_queues(self, assign):
        queues = [[] for _ in range(self.m)]
        for i in self.edd_order:
            queues[assign[i]].append(i)
        return queues

    def fitness(self, assign):
        queues = self.vm_queues(assign)
        stats = [self.vm_stats(j, queues[j]) for j in range(self.m)]
        return self.combine(*zip(*stats))

    def prio(self, assign):
        # prio dibuat sekecil mungkin (kebanyakan 1 digit) supaya data yang dikirim ringkas dan evaluasi
        # lebih cepat. Oracle mengurutkan task per VM berdasarkan (prio, id), jadi prio cukup naik
        # ketika urutan EDD "melompat mundur" dalam id.
        prio = [0] * self.n
        level = [0] * self.m
        last_id = [-1] * self.m
        for i in self.edd_order:
            j = assign[i]
            if i < last_id[j]:
                level[j] += 1
            prio[i] = level[j]
            last_id[j] = i
        return prio


class Schedule:
    """Jadwal yang bisa diubah per langkah (pindah/tukar task). Hanya VM yang berubah yang dihitung ulang."""

    def __init__(self, model, assign):
        self.model = model
        self.assign = list(assign)
        self.queues = model.vm_queues(self.assign)
        self.stats = [model.vm_stats(j, self.queues[j]) for j in range(model.m)]
        self.fitness = model.combine(*zip(*self.stats))

    def try_move(self, changes):
        """changes = [(task, vm_baru), ...]. Hitung fitness barunya tanpa mengubah jadwal."""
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
        """Tukar dua task berpanjang mirip yang ada di VM berbeda. Surrogate hampir tidak bisa
        membedakan langkah ini, tapi evaluator resmi bisa (panjang aktualnya berbeda)."""
        model = self.model
        i = rng.randrange(model.n)
        offset = rng.randint(1, SIMILAR_RANGE) * (1 if rng.random() < 0.5 else -1)
        rank = model.length_rank[i] + offset
        if not 0 <= rank < model.n:
            return None
        k = model.by_length[rank]
        vm_i, vm_k = self.assign[i], self.assign[k]
        if vm_i == vm_k or vm_k not in model.eligible[i] or vm_i not in model.eligible[k]:
            return None
        return [(i, vm_k), (k, vm_i)]

    def neighbor(self, rng):
        """Pilih salah satu jenis tetangga (variable neighborhood)."""
        r = rng.random()
        if r < P_SIMILAR:
            return self.similar_swap(rng)
        if r < P_SIMILAR + P_CRITICAL:
            return self.random_move(rng, 0.0, 1.0)
        return self.random_move(rng, 0.6, 0.0)

    def random_move(self, rng, p_relocate=0.45, p_critical=0.20):
        """Langkah acak: pindah task acak, pindah task dari VM paling lama selesai, atau tukar dua task."""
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
        if vm_i == vm_k or vm_k not in model.eligible[i] or vm_i not in model.eligible[k]:
            return None
        return [(i, vm_k), (k, vm_i)]


def anneal(S, rng, timer, until, T0_rel=0.02, T1_rel=2e-5, max_iter=None):
    """Simulated annealing di surrogate. Mengembalikan (fitness terbaik, assign terbaik)."""
    best_fitness, best_assign = S.fitness, list(S.assign)
    T_start = T0_rel * S.fitness
    T_end = T1_rel * S.fitness
    start = timer.frac()
    span = max(1e-6, until - start)
    T = T_start
    it = 0
    while True:
        if it % 128 == 0:  # cek waktu & turunkan suhu tiap 128 langkah
            now = timer.frac()
            if now >= until or (max_iter and it >= max_iter):
                break
            progress = it / max_iter if max_iter else (now - start) / span
            T = T_start * (T_end / T_start) ** min(1.0, progress)
        it += 1

        changes = S.random_move(rng)
        if changes is None:
            continue
        new_fitness, move = S.try_move(changes)
        delta = new_fitness - S.fitness
        if delta <= 0 or rng.random() < math.exp(-delta / T):
            S.apply(move)
            if S.fitness < best_fitness:
                best_fitness, best_assign = S.fitness, list(S.assign)
    return best_fitness, best_assign


# ---------------------------------------------------------------- heuristik awal
def list_schedule(model, order):
    """Taruh task sesuai urutan ke VM yang paling cepat menyelesaikannya (MCT)."""
    pe_free = [[0.0] * model.pes[j] for j in range(model.m)]
    assign = [0] * model.n
    for i in order:
        best_vm, best_finish = model.eligible[i][0], math.inf
        for j in model.eligible[i]:
            finish = min(pe_free[j]) + model.exec_time[i][j]
            if finish < best_finish:
                best_vm, best_finish = j, finish
        pes = pe_free[best_vm]
        pes[pes.index(min(pes))] = best_finish
        assign[i] = best_vm
    return assign


def edd_mct(model):
    return list_schedule(model, model.edd_order)


def max_min(model):
    # versi cepat: task terpanjang didahulukan (Max-Min asli terlalu lambat untuk n=1000)
    return list_schedule(model, sorted(range(model.n), key=lambda i: -model.lengths[i]))


def min_min(model):
    return list_schedule(model, sorted(range(model.n), key=lambda i: model.lengths[i]))


def topsis(model, weights=(0.35, 0.25, 0.30, 0.10)):
    """Untuk tiap task (urut deadline), pilih VM terbaik dari 4 kriteria yang semuanya diminimalkan:
    waktu selesai, biaya, keterlambatan, dan beban VM."""
    pe_free = [[0.0] * model.pes[j] for j in range(model.m)]
    load = [0.0] * model.m
    assign = [0] * model.n

    for i in model.edd_order:
        candidates = model.eligible[i]
        if len(candidates) == 1:
            chosen = candidates[0]
        else:
            # 1. matriks keputusan
            rows = []
            for j in candidates:
                e = model.exec_time[i][j]
                finish = min(pe_free[j]) + e
                cost = e * model.rate[j]
                lateness = max(0.0, finish - model.deadline[i])
                vm_load = (load[j] + e) / model.pes[j]
                rows.append((finish, cost, lateness, vm_load))

            # 2. normalisasi + bobot
            norms = [math.sqrt(sum(row[c] ** 2 for row in rows)) or 1.0 for c in range(4)]
            V = [[weights[c] * row[c] / norms[c] for c in range(4)] for row in rows]

            # 3. solusi ideal (+) dan anti-ideal (-)
            ideal = [min(v[c] for v in V) for c in range(4)]
            anti = [max(v[c] for v in V) for c in range(4)]

            # 4. pilih closeness terbesar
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


HEURISTICS = {"edd": edd_mct, "topsis": topsis, "maxmin": max_min, "minmin": min_min}


class KeyCodec:
    """Ubah posisi salp (angka 0..1 per task) jadi pilihan VM, dan sebaliknya."""

    def __init__(self, model):
        self.n = model.n
        self.eligible = model.eligible
        self.n_options = np.array([len(e) for e in model.eligible])
        width = int(self.n_options.max())
        self.table = np.array([e + [e[-1]] * (width - len(e)) for e in model.eligible])
        self.rows = np.arange(model.n)

    def decode(self, x):
        idx = np.minimum((x * self.n_options).astype(int), self.n_options - 1)
        idx = np.maximum(idx, 0)
        return self.table[self.rows, idx].tolist()

    def encode(self, assign, nrng, jitter=0.0):
        pos = np.array([self.eligible[i].index(assign[i]) for i in range(self.n)], dtype=float)
        noise = nrng.random(self.n) - 0.5 if jitter else 0.0
        return np.clip((pos + 0.5 + jitter * noise) / self.n_options, 0.0, 0.999999)


# ---------------------------------------------------------------- evaluator resmi
class Evaluator:
    """Pembungkus evaluate(): jadwal yang sama tidak dievaluasi dua kali, dan jadwal terbaik dicatat."""

    def __init__(self, evaluate, model):
        self.evaluate = evaluate
        self.model = model
        self.cache = {}
        self.best_fitness = math.inf
        self.best_assign = None
        self.exhausted = False

    def remaining(self):
        return 0 if self.exhausted else self.evaluate.remaining

    def __call__(self, assigns):
        result = [None] * len(assigns)
        pending = []     # jadwal unik yang belum pernah dievaluasi
        positions = {}   # jadwal -> indeks di `assigns`
        for k, a in enumerate(assigns):
            key = tuple(a)
            if key in self.cache:
                result[k] = self.cache[key]
            elif key in positions:
                positions[key].append(k)
            else:
                positions[key] = [k]
                pending.append(key)

        while pending and self.remaining() > 0:
            size = min(256, self.remaining())
            batch, pending = pending[:size], pending[size:]
            try:
                responses = self.evaluate([(list(a), self.model.prio(a)) for a in batch])
            except BudgetExhausted:
                self.exhausted = True
                responses = []
            for key, r in zip(batch, responses):
                fitness = r.fitness if r.feasible and r.fitness is not None else math.inf
                self.cache[key] = fitness
                for k in positions[key]:
                    result[k] = fitness
                if fitness < self.best_fitness:
                    self.best_fitness, self.best_assign = fitness, list(key)
        return result

    def final(self):
        sdk_best = getattr(self.evaluate, "best", None)
        if sdk_best is not None and self.evaluate.best_fitness < self.best_fitness:
            assign, prio = sdk_best
            return list(assign), prio
        return self.best_assign, self.model.prio(self.best_assign)


# ---------------------------------------------------------------- tahap A: jadwal awal
def initial_schedules(models, evaluator, rng, timer, polish):
    """Jadwal awal dari semua heuristik untuk tiap versi panjang task, lalu dievaluasi resmi.
    Kembalikan versi terbaik dan jadwal awal terurut dari yang terbaik."""
    pool = []  # (assign, versi, nama heuristik)
    for k, (version, model) in enumerate(models.items()):
        for name, build in HEURISTICS.items():
            pool.append((build(model), version, name))
        if polish:
            best_h = min(pool[-len(HEURISTICS):], key=lambda x: model.fitness(x[0]))
            _, sa_assign = anneal(Schedule(model, best_h[0]), rng, timer,
                                  END_PHASE_A * (k + 1) / len(models))
            pool.append((sa_assign, version, "sa"))

    fits = evaluator([a for a, _, _ in pool])
    ranked = sorted(zip(fits, range(len(pool))), key=lambda x: x[0])
    best_fit, best_k = ranked[0]
    best_version = pool[best_k][1]
    seeds = [pool[k][0] for _, k in ranked]
    log(f"[A] versi={best_version} best={best_fit} via {pool[best_k][2]}")
    return best_version, seeds


# ---------------------------------------------------------------- tahap B: Salp Swarm Optimization
def salp_swarm(model, seeds, rng, timer, end):
    nrng = np.random.default_rng(rng.randrange(2**31))
    codec = KeyCodec(model)
    n = model.n

    # populasi awal = jadwal dari tahap A (sisanya diberi sedikit acak)
    X = []
    for k in range(N_SALP):
        jitter = 0.0 if k < len(seeds) else 0.8
        X.append(codec.encode(seeds[k % len(seeds)], nrng, jitter))
    X = np.array(X)
    fit = [model.fitness(codec.decode(x)) for x in X]
    b = int(np.argmin(fit))
    food, food_fit = X[b].copy(), fit[b]

    start = timer.frac()
    it = 0
    while timer.left(end):
        it += 1
        progress = (timer.frac() - start) / max(1e-6, end - start)
        c1 = 2.0 * math.exp(-((4.0 * progress) ** 2))
        for k in range(N_SALP):
            if k < N_SALP // 2:
                # leader: bergerak di sekitar food source
                c2 = nrng.random(n)
                c3 = nrng.random(n)
                step = STEP * c1 * c2
                X[k] = np.where(c3 >= 0.5, food + step, food - step)
            else:
                # follower: mengikuti salp di depannya
                X[k] = (X[k] + X[k - 1]) / 2.0
            X[k] = np.mod(X[k], 1.0)
            fit[k] = model.fitness(codec.decode(X[k]))
            if fit[k] < food_fit:
                food, food_fit = X[k].copy(), fit[k]

        if it % SA_EVERY == 0:
            S = Schedule(model, codec.decode(food))
            sa_fit, sa_assign = anneal(S, rng, timer, end, T0_rel=0.003, T1_rel=1e-5, max_iter=2500)
            if sa_fit < food_fit:
                food, food_fit = codec.encode(sa_assign, nrng), sa_fit

    log(f"[B] Salp Swarm {it} iterasi, food source surrogate={food_fit:.4f}")
    order = np.argsort(fit)
    return [codec.decode(food)] + [codec.decode(X[k]) for k in order]


def evaluate_best_candidates(model, evaluator, candidates, k=16):
    """Pilih k kandidat terbaik menurut surrogate, lalu evaluasi resmi."""
    scores = {}
    for a in candidates:
        key = tuple(a)
        if key not in scores and key not in evaluator.cache:
            scores[key] = model.fitness(a)
    best = sorted(scores, key=lambda key: scores[key])[:k]
    if best:
        evaluator([list(key) for key in best])


# ---------------------------------------------------------------- tahap C: local search
def touched_vms(S, changes):
    vms = set()
    for i, new_vm in changes:
        vms.add(S.assign[i])
        vms.add(new_vm)
    return vms


class Operators:
    """Adaptive operator selection: jenis langkah yang sering berhasil mendapat slot evaluasi lebih banyak."""

    KINDS = {
        "crit": lambda S, rng: S.random_move(rng, 0.0, 1.0),   # pindah task dari VM paling lama selesai
        "sim": lambda S, rng: S.similar_swap(rng),             # tukar task berpanjang mirip
        "explore": lambda S, rng: S.similar_swap(rng),         # sama, tapi tanpa saringan surrogate
        "swap": lambda S, rng: S.random_move(rng, 0.0, 0.0),   # tukar dua task acak
        "rel": lambda S, rng: S.random_move(rng, 1.0, 0.0),    # pindah task acak
    }

    def __init__(self):
        self.tries = {k: 0.0 for k in self.KINDS}
        self.wins = {k: 0.0 for k in self.KINDS}

    def score(self, kind):
        return (self.wins[kind] + 0.5) / (self.tries[kind] + 5.0)

    def slots(self, batch):
        kinds = list(self.KINDS)
        free = batch - MIN_SLOTS * len(kinds)
        total = sum(self.score(k) for k in kinds)
        alloc = {k: MIN_SLOTS + int(free * self.score(k) / total) for k in kinds}
        best = max(kinds, key=self.score)
        alloc[best] += batch - sum(alloc.values())  # sisa pembulatan
        return alloc

    def update(self, kind, improved):
        self.tries[kind] += 1
        if improved:
            self.wins[kind] += 1

    def forget(self):
        for k in self.KINDS:
            self.tries[k] *= DECAY
            self.wins[k] *= DECAY


def local_search(model, evaluator, rng, timer, max_batches=None, ops=None):
    """Variable neighborhood search yang dipandu evaluator:
    1. bagi slot evaluasi ke tiap jenis langkah sesuai tingkat keberhasilannya (adaptif),
    2. tiap jenis membangkitkan banyak tetangga, ambil yang terbaik menurut surrogate,
    3. evaluasi resmi; terima yang lebih baik atau sama (plateau), gabungkan perbaikan di VM berbeda."""
    ops = ops or Operators()
    S = Schedule(model, evaluator.best_assign)
    current = evaluator.best_fitness
    improved = merged = plateau = batches = 0
    while timer.left() and evaluator.remaining() > 0:
        if max_batches is not None and batches >= max_batches:
            break
        batches += 1

        chosen, seen = [], set()
        for kind, n_slots in ops.slots(BATCH).items():
            make = Operators.KINDS[kind]
            candidates = []
            for _ in range(n_slots * (1 if kind == "explore" else GEN_PER_SLOT) * 2):
                changes = make(S, rng)
                if changes is None:
                    continue
                new_fitness, move = S.try_move(changes)
                candidates.append((new_fitness, changes, move))
                if kind == "explore" and len(candidates) >= n_slots * 2:
                    break
            if kind != "explore":
                candidates.sort(key=lambda x: x[0])
            taken = 0
            for _, changes, move in candidates:
                a = list(S.assign)
                for i, j in changes:
                    a[i] = j
                key = tuple(a)
                if key in seen or key in evaluator.cache:
                    continue
                seen.add(key)
                chosen.append((a, changes, move, kind))
                taken += 1
                if taken >= n_slots:
                    break
        if not chosen:
            continue

        fits = evaluator([a for a, _, _, _ in chosen])
        fits = [f if f is not None else math.inf for f in fits]
        ops.forget()
        for (_, _, _, kind), f in zip(chosen, fits):
            ops.update(kind, f < current)
        ranked = sorted(range(len(chosen)), key=lambda idx: fits[idx])
        best_k = ranked[0]

        if fits[best_k] < current:
            # gabungkan perbaikan lain yang menyentuh VM berbeda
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
                    fit = evaluator([a])[0]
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
    share = {k: round(ops.score(k), 3) for k in Operators.KINDS}
    log(f"[C] VNS: {improved} perbaikan ({merged} gabungan), {plateau} langkah plateau, "
        f"best={evaluator.best_fitness}, skor langkah={share}")


# ---------------------------------------------------------------- utama
def choose_end_of_salp(evaluator, timer, frac_before, fe_before):
    """Sisakan waktu yang cukup untuk menghabiskan budget di local search; sisanya untuk Salp."""
    fe_used = evaluator.evaluate.used - fe_before
    if fe_used <= 0:
        return MAX_END_B
    frac_per_fe = (timer.frac() - frac_before) / fe_used
    needed = evaluator.remaining() * frac_per_fe * 1.1
    end = 1.0 - needed
    return min(MAX_END_B, max(MIN_END_B, end))


def solve(problem, evaluate, rng):
    timer = Timer(problem)
    models = {version: Model(problem, L) for version, L in length_variants(problem).items()}
    evaluator = Evaluator(evaluate, models["raw"])
    log(f"n={problem.n} m={problem.m} budget={problem.budget} cpu={problem.cpu_limit_s}s")

    direct = str(problem.family).upper() in DIRECT_FAMILIES
    log(f"keluarga={problem.family} strategi={'langsung' if direct else 'surrogate + Salp'}")

    try:
        version, seeds = initial_schedules(models, evaluator, rng, timer, polish=not direct)
        model = models[version]
        evaluator.model = model

        # ukur lama satu evaluasi lewat beberapa batch local search
        frac_before, fe_before = timer.frac(), evaluate.used
        ops = Operators()
        local_search(model, evaluator, rng, timer, max_batches=PROBE_BATCHES, ops=ops)
        end_b = choose_end_of_salp(evaluator, timer, frac_before, fe_before)
        log(f"[B] Salp sampai t={end_b:.2f}")

        if not direct and timer.left(end_b):
            seeds = [evaluator.best_assign] + seeds
            candidates = salp_swarm(model, seeds, rng, timer, end_b)
            evaluate_best_candidates(model, evaluator, candidates)
            log(f"[B] best={evaluator.best_fitness} FE={evaluate.used}")

        if timer.left():
            local_search(model, evaluator, rng, timer, ops=ops)
    except BudgetExhausted:
        pass

    assign, prio = evaluator.final()
    log(f"selesai best={evaluator.best_fitness} FE={evaluate.used}/{problem.budget} t={timer.frac():.2f}")
    return assign, prio


if __name__ == "__main__":
    run(solve)
