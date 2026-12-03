"""Salp Swarm Optimization (SSA/SSO) — varian w85: batas waktu dilonggarkan (wall 85%, CPU 80%).

Test run #56 di server: berhenti di 35 s dari wall limit 50 s (batas 70%) dengan 3.658 FE. Server cukup cepat,
jadi sisa waktu dipakai untuk FE tambahan di fase C.

Rantai salp di ruang kontinu [0,1)^n (encoding random-key: kunci task -> VM eligible, lihat KeyCodec di core).
  food source F : posisi terbaik sejauh ini (menurut SURROGATE)
  leader (setengah populasi pertama):
      x_j = F_j + c1 * (c2*(ub-lb) + lb)   bila c3 >= 0.5
      x_j = F_j - c1 * (c2*(ub-lb) + lb)   bila c3 <  0.5
      c1 = 2 * exp(-(4 l / L)^2)  (l/L = progres waktu fase B) ; c2, c3 ~ U(0,1)
  follower: x_i = (x_i + x_{i-1}) / 2   (mengikuti salp di depannya)
  memetik : tiap G_LS iterasi, food source dipoles SA singkat lalu di-encode balik ke kunci.
Kandidat terbaik dikirim ke evaluator; sisa waktu = local search terarah evaluator (fase C default core).
"""
from core import *  # BUILD:STRIP

N_SALP = 16
G_LS = 8
STEP = 0.5  # skala langkah leader (ub-lb = 1 terlalu kasar untuk kunci diskrit)


def salp(ctx, until):
    import numpy as np
    md, rng = ctx.md, ctx.rng
    nrng = np.random.default_rng(rng.randrange(2**31))
    codec = KeyCodec(md)
    n = md.n
    seeds = [a for _, a in ctx.seeds]
    X = np.array([codec.encode(seeds[k % len(seeds)], nrng, jitter=0.0 if k < len(seeds) else 0.8)
                  for k in range(N_SALP)])
    fit = [md.fitness(codec.decode(x)) for x in X]
    b = int(np.argmin(fit))
    food, food_f = X[b].copy(), fit[b]
    f0 = ctx.timer.frac()
    it = 0
    while ctx.timer.left(until):
        it += 1
        prog = (ctx.timer.frac() - f0) / max(1e-6, until - f0)
        c1 = 2.0 * math.exp(-((4.0 * prog) ** 2))
        half = N_SALP // 2
        for k in range(N_SALP):
            if k < half:
                c2 = nrng.random(n)
                c3 = nrng.random(n)
                step = STEP * c1 * c2
                X[k] = np.where(c3 >= 0.5, food + step, food - step)
            else:
                X[k] = (X[k] + X[k - 1]) / 2.0
            X[k] = np.mod(X[k], 1.0)  # bungkus ke [0,1)
            a = codec.decode(X[k])
            fit[k] = md.fitness(a)
            if fit[k] < food_f:
                food, food_f = X[k].copy(), fit[k]
        if it % G_LS == 0:
            S = Sched(md, codec.decode(food))
            Fb, ab = anneal(S, rng, ctx.timer, until, T0_rel=0.003, T1_rel=1e-5, max_iter=2500)
            if Fb < food_f:
                food, food_f = codec.encode(ab, nrng), Fb
    log(f"[SSA] {it} iterasi, food source surrogate={food_f:.4f}")
    order = np.argsort(fit)
    return [codec.decode(food)] + [codec.decode(X[k]) for k in order]


SOLVE = make_solve(phase_b=salp, phase_c=None, name="SalpSwarm-w85", cpu_frac=0.80, wall_frac=0.85)
