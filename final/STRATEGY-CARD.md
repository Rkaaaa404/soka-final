# Strategy card — Salp Swarm + evaluator-guided local search (hybrid)

Solver: `final/solver.py` (= `anggota/rayka/salp/solver.py`, label `rayka-salp-v1`). Nilai public lokal: 79
(Q 79.2 · S 89.6 · E 75.5 · K 72.5).

## 1. Ide algoritma
Hybrid 3 fase:
- **(A) Heuristik + koreksi estimasi.** Panjang task ditebak dalam 3 varian: estimasi mentah, kalibrasi memakai
  tabel galat dari calibration.json, dan campuran keduanya. Untuk tiap varian dibuat schedule awal dengan EDD-MCT,
  TOPSIS (kriteria waktu selesai, biaya, keterlambatan, beban VM), Max-Min, dan Min-Min, lalu dipoles Simulated
  Annealing singkat di surrogate.
- **(B) Salp Swarm Optimization di surrogate.** Encoding random-key: tiap task punya kunci [0,1) yang dipetakan ke
  VM eligible. Leader bergerak di sekitar food source dengan c1 = 2·exp(-(4l/L)²); follower mengikuti salp di
  depannya. Food source dipoles SA secara berkala (memetik).
- **(C) Local search terarah evaluator.** Dari schedule terbaik yang sudah dinilai resmi, ratusan tetangga
  (pindah/tukar task) disaring dengan surrogate, 32 terbaik dievaluasi per batch, dan perbaikan resmi terbaik
  diterima.

## 2. Pemakaian evaluation budget & surrogate
- Surrogate (gratis) dipakai untuk semua pencarian. Evaluator hanya untuk memilih dan memverifikasi.
- Fase A: 9 FE (3 varian × 3 kandidat), sekaligus memilih varian surrogate yang paling cocok dengan data aktual.
- Fase B: ≤ 16 FE.
- Fase C: sisa budget.
- Cache mencegah FE ganda. `prio` dikirim sebagai posisi dalam antrean VM agar payload kecil. Solver berhenti di
  75% CPU limit atau 70% wall limit.

## 3. Penanganan deadline / cost cap / RAM
- RAM: semua langkah hanya memakai `eligible_vms`.
- Deadline: urutan dalam VM = EDD; SLA ada di fitness surrogate; TOPSIS memakai kriteria keterlambatan.
- Cost cap / deadline global: penalti (λ = 3) dihitung di surrogate, jadi otomatis dihindari bila ada.

## 4. Deklarasi AI
Menulis kode: kerangka dan algoritma ditulis dengan bantuan AI (Claude), lalu dipelajari dan diuji kelompok.
<!-- sesuaikan bila ada bagian yang kalian tulis/ubah sendiri -->
