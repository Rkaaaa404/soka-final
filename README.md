# EAS SOKA — Hybrid Task Scheduling 2026

Workspace kelompok untuk contest SOKA Judge (https://soka.it-its.id/c/hybrid-2026).
**Semua konteks ada di [`SSOT.md`](SSOT.md).** Berikan berkas itu ke AI agent-mu sebagai konteks.

## Mulai eksplorasi
1. Baca `SSOT.md` (atau minta agent-mu membacanya).
2. Buat folder sendiri, mis. `anggota/<nama>/<ide>/`. Mulai dari `anggota/_template/solver.py` (mandiri), atau
   tulis `algo.py` di atas `shared/core.py` lalu jalankan `python tools/build.py <nama>/<ide>`.
3. Ukur: `python tools/bench.py anggota/<nama>/<ide>/solver.py --label <nama>-<ide>-v1`
4. Bandingkan: `python tools/leaderboard.py --detail`
5. Solver terbaik kelompok disalin ke `final/` lalu di-upload ke SOKA Judge.

## Struktur
```
SSOT.md        konteks lengkap (soal, rumus nilai, API, temuan, hasil, arah eksplorasi)
kit/           SOKA Kit resmi (jangan diubah)
shared/core.py kerangka 3 fase bersama
tools/         bench.py, leaderboard.py, build.py, analyze_instances.py, surrogate_study.py
anggota/       _template, _baseline-ai, _probe, rayka/{phs,csa,minmaxga,salp,pso}, dan folder tiap anggota
results/       hasil bench (JSON)
final/         submission terpilih + STRATEGY-CARD.md
```
Butuh Python 3.12+ dengan numpy. `kit/judge.py` tidak jalan di Windows; pakai `tools/bench.py`.
