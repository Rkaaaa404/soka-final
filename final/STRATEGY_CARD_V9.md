# Strategy card — Probe-Identified SA + Evaluator VNS (v9)

Solver: `final/solver_v9.py` (nilai public lokal: **95**, Q 98.4 · S 100.0 · E 96.1 · K 80.9).

## 1. Ide algoritma
Hybrid empat tahap. Dari eksperimen, selisih ke BKS ternyata bukan karena optimizer lemah, tapi karena kita hanya tahu est_length yang berisik. Kalau SA diberi panjang task asli, hasilnya sudah dekat BKS. Jadi solver kami:

Membuat jadwal awal dari heuristik konstruktif (EDD-MCT, TOPSIS, Max-Min, Min-Min, dan konstruksi cost-first).
Mengidentifikasi panjang task asli lewat evaluator (digital twin): satu VM dibuat sengaja menjadi paling lama selesai, satu task ditempel di akhir antreannya, lalu kenaikan fitness resmi dipakai untuk menghitung panjang task itu.
Menjalankan Simulated Annealing multi-start pada model yang sudah terkalibrasi, dengan optimasi urutan antrean per VM, lalu perbaikan SLA sadar-urutan (B2).
Menyempurnakan dengan VNS yang dipandu evaluator.

## 2. Pemakaian evaluation budget & surrogate
- Tahap A: 6 FE untuk membandingkan konstruksi awal pada 3 varian panjang (raw, calib, blend).
Tahap I (identifikasi): sekitar 1 FE per task informatif, maksimal 40% budget. Task mikro yang sinyalnya di bawah resolusi pembulatan evaluator dilewati. Pada budget kecil, probe dibagi dua tahap supaya hasil yang bagus sudah ada sebelum checkpoint 10% FE.
- Tahap B (SA): hampir tanpa FE karena berjalan di surrogate. FE hanya untuk mengevaluasi beberapa kandidat akhir.
- Tahap B2: tanpa FE selama proses, paling banyak 1 FE untuk mengevaluasi hasilnya.
- Tahap C (VNS): tiap iterasi membangkitkan 300 tetangga di surrogate, lalu mengevaluasi satu batch 32 FE (24 terbaik menurut delta surrogate dan 8 tetangga eksplorasi), ditambah 1 FE untuk menggabungkan perbaikan yang tidak bertabrakan. Hasil yang sudah pernah dievaluasi di-cache sehingga tidak memakai FE dua kali.
Penjaga waktu: CPU 78% dan wall clock 85% dari batas. Di tier normal FE sebenarnya dibatasi waktu, bukan budget, karena harness membaca pipe satu byte per satu byte.

## 3. Penanganan deadline / cost cap / RAM
- SLA: surrogate memakai rumus yang sama dengan oracle (tardiness dibagi M_LB ditambah porsi task terlambat, toleransi 0,05 s). Urutan dasar antrean adalah EDD. Untuk VM 1-PE dipakai Moore-Hodgson (waktu selesai VM tidak bergantung urutan, jadi urutan murni untuk SLA). Untuk VM 2-PE dipilih dari beberapa kandidat urutan ditambah adjacent swap. Bila fitness resmi seri, kami pilih jadwal dengan SLA surrogate lebih kecil agar compliance (K) terjaga.
- Cost cap dan deadline global: bila ada, ditangani sebagai penalti 3·penalty di surrogate (Model.combine dan fungsi evaluasi SA), sama dengan rumus fitness resmi. Di public instance tidak ada, tapi kode tetap aman bila hidden instance memilikinya. Nama "cost_cap_build" di kode hanya konstruksi awal yang mengutamakan VM murah dengan target makespan, bukan penanganan cost cap resmi.
- RAM: setiap langkah (relocate, swap, heuristik konstruktif, probe) hanya memakai eligible_vms(i), sehingga tidak pernah menghasilkan assignment ilegal.

## 4. Deklarasi AI
Memakai AI untuk menghasilkan sebagian kode: claude, masih bagian awal kode saja