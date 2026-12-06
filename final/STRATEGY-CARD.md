# Strategy card — Simulated Annealing + VNS dengan pengukuran panjang task via VM kritis (v8)

Solver: `final/solver_v8.py` (nilai public lokal: **95**, Q 98.5 · S 100.0 · E 96.1 · K 79.7).

## 1. Ide algoritma
Hybrid 4 fase (pengembangan dari v7 kelompok B-5):
- **(A) Heuristik awal + cost-first.** Panjang task ditebak dalam 3 varian (mentah, kalibrasi `calibration.json`, campuran). Dibangun jadwal awal dengan EDD-MCT, TOPSIS, Max-Min, Min-Min, dan konstruksi cost-first (`cost_cap_build`, mengisi VM murah dulu sampai batas makespan).
- **(B) Identifikasi panjang task via VM kritis (2 tahap).** Satu VM dibuat paling lambat (≥ 1,4× VM lain), lalu tiap task ditempel ke sana agar selisih fitness resmi menunjukkan panjang aktualnya untuk memperbaiki surrogate. Task mikro di bawah resolusi pembulatan dilewati.
- **(C) Fast Incremental SA + optimasi antrean per VM.** Multi-start SA cepat di surrogate akurat (pindah acak, task berat top 15%, VM kritis, VM telat, dan tukar), lalu urutan dalam VM dirapikan dengan Moore-Hodgson (1-PE) dan penyeimbangan core (2-PE).
- **(D) VNS terarah evaluator.** Sisa budget dipakai untuk mencari perbaikan langsung (tukar task berpanjang mirip, pindah dari VM kritis, pindah/tukar acak), 32 terbaik per batch, dengan penggabungan perbaikan di VM berbeda dan langkah plateau.

## 2. Pemakaian evaluation budget & surrogate
- Surrogate dipakai untuk seluruh pencarian SA; evaluator dipakai untuk mengukur panjang task dan memverifikasi kandidat.
- Fase A: 6 FE (2 jadwal terbaik beda kategori per varian).
- Fase B: ≤ 40% budget (task mikro dilewati). Pada budget ketat dibagi 2 tahap: tahap 1 + SA singkat selesai sebelum 10% budget, sisanya di tahap 2.
- Fase C: ~4–6 FE, selesai sebelum 25% budget (menjaga Efficiency/E).
- Fase D: sisa budget. Cache mencegah FE ganda, `prio` dikompresi ke angka kecil, dan solver berhenti di 78% CPU limit atau 85% wall limit.

## 3. Penanganan deadline / cost cap / RAM
- RAM: semua fase hanya memakai `eligible_vms`.
- Deadline (SLA): urutan antrean per VM dioptimasi (Moore-Hodgson 1-PE & penyeimbangan 2-PE), SA punya langkah khusus dari VM telat + polesan bobot SLA 1,25×, dan saat fitness seri dipilih SLA terkecil.
- Cost cap / deadline global: penalti (λ = 3) dihitung di surrogate dan SA, jadi otomatis dihindari bila ada.

## 4. Deklarasi AI
Menulis kode: perbaikan algoritma dan kode di atas basis v7 kelompok B-5 ditulis dengan bantuan AI (Antigravity / Gemini), lalu diuji dan dipahami kelompok.
