"""Hybrid task scheduling - Kelompok B-5.

Alur:
  A. Jadwal awal dari heuristik (EDD-MCT, TOPSIS, Max-Min, Min-Min).
  I. Identifikasi panjang task: tiap task ditempel ke VM yang sedang menentukan makespan, sehingga kenaikan
     fitness resmi memperlihatkan panjang aslinya. Hasilnya dipakai sebagai surrogate baru.
  B. SA + Salp Swarm Optimization di surrogate hasil identifikasi.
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

# Identifikasi panjang task (tahap I)
PRIOR_SD = 0.30          # perkiraan galat relatif estimasi panjang task
CRITICAL_MARGIN = 1.3    # VM probe dibuat selesai 1,3x lebih lama dari VM lain (menurut estimasi)
MAX_PROBE_SHARE = 0.4    # porsi budget maksimal untuk probe
SOLVE_PASSES = 3
PROBE_TIME_LIMIT = 0.5   # probe dihentikan bila waktu sudah lewat separuh
EARLY_SHARE = 0.10       # tahap probe pertama harus selesai sebelum 10% budget terpakai
EARLY_RESERVE = 30       # FE yang disisakan untuk heuristik awal, jadwal dasar, dan jadwal hasil SA
EARLY_SA = 0.05          # lama SA singkat setelah tahap probe pertama (porsi waktu)

# Pembagian waktu (porsi dari batas waktu sendiri)
END_PHASE_A = 0.15
MIN_END_B = 0.40   # Salp minimal berjalan sampai sini
MAX_END_B = 0.70   # dan maksimal sampai sini
PROBE_BATCHES = 3  # batch local search untuk mengukur lama 1 evaluasi
MERGE = True       # gabungkan beberapa perbaikan dalam satu batch

# Parameter Salp Swarm
N_SALP = 16
SA_EVERY = 8   # tiap 8 iterasi, food source diperbaiki dengan SA
STEP = 0.5     # skala langkah leader

# Parameter local search tahap C
N_NEIGHBORS = 300
BATCH = 32
P_SIMILAR = 0.40    # porsi tetangga "tukar task berpanjang mirip"
P_CRITICAL = 0.20   # porsi tetangga "pindah task dari VM paling lama selesai"
EXPLORE = 8         # tetangga tukar-mirip yang dievaluasi tanpa saringan surrogate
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

    def set_length(self, i, length):
        self.lengths[i] = length
        self.exec_time[i] = [length / mips for mips in self.mips]

    def vm_finish(self, assign):
        queues = self.vm_queues(assign)
        return [self.vm_stats(j, queues[j])[0] for j in range(self.m)]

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
def initial_schedules(models, evaluator, rng, timer, polish_until=None):
    """Jadwal awal dari semua heuristik untuk tiap versi panjang task, lalu dievaluasi resmi.
    Kembalikan versi terbaik dan jadwal awal terurut dari yang terbaik."""
    pool = []  # (assign, versi, nama heuristik)
    for k, (version, model) in enumerate(models.items()):
        for name, build in HEURISTICS.items():
            pool.append((build(model), version, name))
        if polish_until is not None:
            best_h = min(pool[-len(HEURISTICS):], key=lambda x: model.fitness(x[0]))
            _, sa_assign = anneal(Schedule(model, best_h[0]), rng, timer, polish_until)
            pool.append((sa_assign, version, "sa"))

    fits = evaluator([a for a, _, _ in pool])
    ranked = sorted(zip(fits, range(len(pool))), key=lambda x: x[0])
    best_fit, best_k = ranked[0]
    best_version = pool[best_k][1]
    seeds = [pool[k][0] for _, k in ranked]
    log(f"[A] versi={best_version} best={best_fit} via {pool[best_k][2]}")
    return best_version, seeds


# ---------------------------------------------------------------- tahap I: identifikasi panjang task
# Ide: kalau task i ditaruh paling akhir di VM yang menentukan makespan, makespan naik tepat
# panjang_i / mips. Kenaikan fitness resmi (dikurangi perubahan biaya, SLA, dll. yang dihitung model)
# memberi tahu panjang task i. Satu task = satu FE.

def rounding_step(y):
    """Selisih terkecil yang masih terlihat setelah fitness dibulatkan ke 4 angka penting."""
    return 10 ** (math.floor(math.log10(abs(y))) - 3)


def probe_groups(model):
    """Kelompokkan task menurut tipe VM termurah yang boleh menjalankannya (batasan RAM)."""
    groups = {}
    for i in range(model.n):
        j = min(model.eligible[i], key=lambda j: (model.mips[j] * model.pes[j], j))
        groups.setdefault((model.mips[j], model.pes[j]), []).append(i)
    return groups


def make_base(model, assign, candidates, keep_off):
    """Jadwal dasar: satu VM dari `candidates` dibuat paling lama selesai dengan memindahkan task-task
    terbesar ke sana. Task di `keep_off` tidak dipakai sebagai pemberat karena masih harus di-probe."""
    assign = list(assign)
    finish = model.vm_finish(assign)
    vm = min(candidates, key=lambda j: finish[j])
    for i in sorted(range(model.n), key=lambda i: -model.lengths[i]):
        others = max(f for j, f in enumerate(finish) if j != vm)
        if finish[vm] >= CRITICAL_MARGIN * others:
            break
        if assign[i] != vm and vm in model.eligible[i] and i not in keep_off:
            assign[i] = vm
            finish = model.vm_finish(assign)
    return assign, vm


class Base:
    """Jadwal dasar beserta daftar task yang di-probe di atasnya."""

    def __init__(self, model, assign, vm, tasks):
        self.assign = assign
        self.vm = vm
        self.front = model.pes[vm] > 1  # VM 2 PE: task ditaruh paling depan, bukan paling akhir
        self.tasks = tasks
        self.prio = model.prio(assign)
        on_vm = [self.prio[i] for i in range(model.n) if assign[i] == vm] or [0]
        self.probe_prio = (min(on_vm) - 1) if self.front else (max(on_vm) + 1)
        self.fitness = None

    def request(self, i=None):
        """(assign, prio) untuk jadwal dasar (i=None) atau probe task i."""
        if i is None:
            return list(self.assign), list(self.prio)
        assign, prio = list(self.assign), list(self.prio)
        assign[i] = self.vm
        prio[i] = self.probe_prio
        return assign, prio


def plan_probes(model, assign, allowed):
    """Susun jadwal dasar untuk mem-probe task-task di `allowed`."""
    bases = []
    for (mips, pes), group in sorted(probe_groups(model).items()):
        candidates = [j for j in range(model.m) if model.mips[j] == mips and model.pes[j] == pes]
        todo = [i for i in group if i in allowed]
        # dua jadwal dasar: task yang jadi pemberat di jadwal pertama di-probe di jadwal kedua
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
    """Evaluasi semua jadwal dasar dan probe. Kembalikan daftar (base, task, fitness)."""
    requests, owners = [], []
    for base in bases:
        requests.append(base.request())
        owners.append((base, None))
        for i in base.tasks:
            requests.append(base.request(i))
            owners.append((base, i))
    results = []
    for start in range(0, len(requests), 256):
        size = min(256, evaluate.remaining, len(requests) - start)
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
    return results


def solve_lengths(twin, prior, results):
    """Cari panjang tiap task yang membuat selisih fitness model = selisih fitness resmi.
    Hasil probe digabung dengan estimasi awal, dibobot menurut presisinya: task kecil yang kenaikan
    fitness-nya tertutup pembulatan tetap condong ke estimasi."""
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
                """Selisih fitness probe - dasar menurut model bila panjang task i = x."""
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
            combined = (measured / var_measured + prior[i] / var_prior) / (1 / var_measured + 1 / var_prior)
            new_lengths[i] = max(0.05 * prior[i], combined)
        lengths = new_lengths
    return lengths


def identify(problem, evaluate, evaluator, prior_model, rng, timer):
    """Tahap I lengkap. Kembalikan model baru dengan panjang task hasil identifikasi.
    Bila budget kecil, probe dibagi dua tahap: task terpanjang dulu, lalu jadwal hasil SA singkat
    dievaluasi (supaya sudah ada jadwal bagus sebelum 10% budget), baru sisa task di-probe."""
    prior = list(prior_model.lengths)
    longest = sorted(range(problem.n), key=lambda i: -prior[i])
    limit = int(MAX_PROBE_SHARE * evaluate.remaining)
    early = max(0, int(EARLY_SHARE * problem.budget) - EARLY_RESERVE)
    stages = [longest[:min(early, limit)], longest[min(early, limit):limit]]

    model, results = prior_model, []
    for k, tasks in enumerate(stages):
        if not tasks or not timer.left(PROBE_TIME_LIMIT):
            continue
        bases = plan_probes(model, edd_mct(model), set(tasks))
        results += run_probes(evaluate, bases, timer)
        model = Model(problem, solve_lengths(Model(problem, list(prior)), prior, results))
        log(f"[I] tahap {k + 1}: {len(bases)} jadwal dasar, {len(results)} task di-probe, FE={evaluate.used}")
        if k == 0 and stages[1]:
            evaluator.model = model
            initial_schedules({"id": model}, evaluator, rng, timer, polish_until=timer.frac() + EARLY_SA)
    return model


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


def local_search(model, evaluator, rng, timer, max_batches=None):
    """Variable neighborhood search yang dipandu evaluator:
    1. buat banyak tetangga dari jadwal sekarang (tukar task mirip, pindah dari VM kritis, pindah acak),
    2. ambil yang terbaik menurut surrogate + beberapa tukar-mirip acak (eksplorasi),
    3. evaluasi resmi; terima yang lebih baik atau sama (plateau), gabungkan perbaikan di VM berbeda."""
    S = Schedule(model, evaluator.best_assign)
    current = evaluator.best_fitness
    improved = merged = plateau = batches = 0
    while timer.left() and evaluator.remaining() > 0:
        if max_batches is not None and batches >= max_batches:
            break
        batches += 1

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
                explore.append((0.0,) + (changes, S.try_move(changes)[1]))

        chosen, seen = [], set()
        limit = BATCH - EXPLORE
        for group in (neighbors, explore):
            for _, changes, move in group:
                a = list(S.assign)
                for i, j in changes:
                    a[i] = j
                key = tuple(a)
                if key in seen or key in evaluator.cache:
                    continue
                seen.add(key)
                chosen.append((a, changes, move))
                if len(chosen) >= limit:
                    break
            limit = BATCH
        if not chosen:
            continue

        fits = evaluator([a for a, _, _ in chosen])
        fits = [f if f is not None else math.inf for f in fits]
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
    log(f"[C] VNS: {improved} perbaikan ({merged} gabungan), {plateau} langkah plateau, "
        f"best={evaluator.best_fitness}")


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
    log(f"n={problem.n} m={problem.m} budget={problem.budget} cpu={problem.cpu_limit_s}s "
        f"keluarga={problem.family}")

    try:
        initial_schedules(models, evaluator, rng, timer)
        model = identify(problem, evaluate, evaluator, models["blend"], rng, timer)
        evaluator.model = model
        _, seeds = initial_schedules({"id": model}, evaluator, rng, timer,
                                     polish_until=timer.frac() + END_PHASE_A)

        # ukur lama satu evaluasi lewat beberapa batch local search
        frac_before, fe_before = timer.frac(), evaluate.used
        local_search(model, evaluator, rng, timer, max_batches=PROBE_BATCHES)
        end_b = choose_end_of_salp(evaluator, timer, frac_before, fe_before)
        log(f"[B] Salp sampai t={end_b:.2f}")

        if timer.left(end_b):
            start = min([evaluator.best_assign] + seeds, key=model.fitness)
            _, sa_assign = anneal(Schedule(model, start), rng, timer, end_b, T0_rel=0.005)
            evaluator([sa_assign])
            log(f"[B] best={evaluator.best_fitness} FE={evaluate.used}")

        if timer.left():
            local_search(model, evaluator, rng, timer)
    except BudgetExhausted:
        pass

    assign, prio = evaluator.final()
    log(f"selesai best={evaluator.best_fitness} FE={evaluate.used}/{problem.budget} t={timer.frac():.2f}")
    return assign, prio


if __name__ == "__main__":
    run(solve)
