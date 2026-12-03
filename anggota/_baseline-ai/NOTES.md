# Baseline AI (Claude) — patokan internal, bukan submission

Algoritma: kalibrasi panjang (raw / calib / blend) → EDD-MCT → SA di surrogate inkremental (urutan dalam VM = EDD)
→ evaluasi 6 kandidat, pilih varian terbaik → local search terarah evaluator (300 tetangga disaring surrogate,
32 teratas dievaluasi per batch, terima perbaikan terbaik). Guard CPU (75%) + wall (70%), prio = posisi dalam VM.

| versi | nilai public | catatan |
|---|---|---|
| v1 | 77 | batch 8, tanpa guard wall |
| v2 | 76 (Q 77.6, S 79) | guard wall, prio ringkas, batch 32; Q sama, S turun karena hasil bergantung waktu |

Kelemahan: P-R-T (heavy-tail, tight) dan P-G-N (normal, FE dibatasi waktu). Gap ke BKS = informasi (lihat SSOT.md §6).
