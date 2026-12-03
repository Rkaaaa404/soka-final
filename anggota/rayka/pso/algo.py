"""Particle Swarm Optimization (PSO).

Partikel di ruang kontinu [0,1)^n (encoding random-key: kunci task -> VM eligible, lihat KeyCodec di core).
  v = w*v + c1*r1*(pbest - x) + c2*r2*(gbest - x),  |v| <= VMAX
  x = (x + v) mod 1
  w turun linear W_MAX -> W_MIN sepanjang fase B
  memetik: tiap G_LS iterasi, gbest dipoles SA singkat lalu di-encode balik (hybrid PSO + local search).
Fitness partikel dari SURROGATE. Kandidat terbaik dikirim ke evaluator; sisa waktu = local search terarah
evaluator (fase C default core).
"""
from core import *  # BUILD:STRIP

N_PART = 16
W_MAX, W_MIN = 0.9, 0.4
C1 = C2 = 1.5
VMAX = 0.2
G_LS = 8


def pso(ctx, until):
    import numpy as np
    md, rng = ctx.md, ctx.rng
    nrng = np.random.default_rng(rng.randrange(2**31))
    codec = KeyCodec(md)
    n = md.n
    seeds = [a for _, a in ctx.seeds]
    X = np.array([codec.encode(seeds[k % len(seeds)], nrng, jitter=0.0 if k < len(seeds) else 0.8)
                  for k in range(N_PART)])
    V = (nrng.random((N_PART, n)) - 0.5) * VMAX
    fit = np.array([md.fitness(codec.decode(x)) for x in X])
    P, pf = X.copy(), fit.copy()
    g = int(np.argmin(pf))
    G, gf = P[g].copy(), pf[g]
    f0 = ctx.timer.frac()
    it = 0
    while ctx.timer.left(until):
        it += 1
        prog = (ctx.timer.frac() - f0) / max(1e-6, until - f0)
        w = W_MAX - (W_MAX - W_MIN) * min(1.0, prog)
        r1, r2 = nrng.random((N_PART, n)), nrng.random((N_PART, n))
        V = np.clip(w * V + C1 * r1 * (P - X) + C2 * r2 * (G - X), -VMAX, VMAX)
        X = np.mod(X + V, 1.0)
        for k in range(N_PART):
            f = md.fitness(codec.decode(X[k]))
            if f < pf[k]:
                P[k], pf[k] = X[k].copy(), f
                if f < gf:
                    G, gf = X[k].copy(), f
        if it % G_LS == 0:
            S = Sched(md, codec.decode(G))
            Fb, ab = anneal(S, rng, ctx.timer, until, T0_rel=0.003, T1_rel=1e-5, max_iter=2500)
            if Fb < gf:
                G, gf = codec.encode(ab, nrng), Fb
    log(f"[PSO] {it} iterasi, gbest surrogate={gf:.4f}")
    order = np.argsort(pf)
    return [codec.decode(G)] + [codec.decode(P[k]) for k in order]


SOLVE = make_solve(phase_b=pso, phase_c=None, name="PSO")
