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
from core import *  # BUILD:STRIP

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
