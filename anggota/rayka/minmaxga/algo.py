"""MinMaxGA.

Genetic Algorithm yang populasi awalnya di-seed heuristik Max-Min / Min-Min (+ EDD-MCT, TOPSIS, dan hasil
fase A), lalu dievolusikan di SURROGATE:
  kromosom   : vektor assign (VM untuk tiap task); urutan dalam VM = EDD
  seleksi    : turnamen (k=3)
  crossover  : two-point pada urutan task (id), peluang PC
  mutasi     : relocate acak ke VM eligible (RAM aman), 1..3 gen
  elitisme   : 2 individu terbaik selalu lolos
  memetik    : tiap G_LS generasi, individu terbaik dipoles SA singkat (hybrid GA + local search)
Kandidat terbaik dikirim ke evaluator; sisa waktu = local search terarah evaluator (fase C default core).
"""
from core import *  # BUILD:STRIP

POP = 20
PC = 0.9
ELITE = 2
TOUR = 3
G_LS = 5


def ga(ctx, until):
    md, rng = ctx.md, ctx.rng
    n = md.n
    pop = [list(a) for _, a in ctx.seeds]
    pop += [max_min(md), min_min(md), edd_mct(md), topsis_build(md)]
    while len(pop) < POP:  # sisanya: mutasi berat dari seed Max-Min / Min-Min
        a = list(pop[rng.randrange(4)])
        for _ in range(n // 10):
            i = rng.randrange(n)
            a[i] = md.elig[i][rng.randrange(len(md.elig[i]))]
        pop.append(a)
    fit = [md.fitness(a) for a in pop]

    def tournament():
        return min(rng.sample(range(len(pop)), TOUR), key=fit.__getitem__)

    gen = 0
    while ctx.timer.left(until):
        gen += 1
        order = sorted(range(len(pop)), key=fit.__getitem__)
        new = [pop[k] for k in order[:ELITE]]
        newf = [fit[k] for k in order[:ELITE]]
        while len(new) < POP:
            p1, p2 = pop[tournament()], pop[tournament()]
            if rng.random() < PC:
                x, y = sorted(rng.sample(range(n), 2))
                child = p1[:x] + p2[x:y] + p1[y:]
            else:
                child = list(p1)
            for _ in range(rng.randint(1, 3)):
                i = rng.randrange(n)
                child[i] = md.elig[i][rng.randrange(len(md.elig[i]))]
            new.append(child)
            newf.append(md.fitness(child))
        pop, fit = new, newf
        if gen % G_LS == 0:  # langkah memetik pada individu terbaik
            b = min(range(POP), key=fit.__getitem__)
            S = Sched(md, pop[b])
            Fb, ab = anneal(S, rng, ctx.timer, until, T0_rel=0.003, T1_rel=1e-5, max_iter=2500)
            pop[b], fit[b] = ab, Fb
    order = sorted(range(POP), key=fit.__getitem__)
    log(f"[GA] {gen} generasi, surrogate terbaik={fit[order[0]]:.4f}")
    return [pop[k] for k in order]


SOLVE = make_solve(phase_b=ga, phase_c=None, name="MinMaxGA")
