# Strategy Card — Kelompok B-5 (Solver v8)

Solver: `final/solver_v8.py` (nilai Graded: **95**, Q 98.5 · S 100.0 · E 96.1 · K 79.7).

## 1. Ide algoritma
Hybrid 4 fase (pengembangan dari v7 kelompok B-5):
- **(A) Jadwal awal hemat biaya.** Panjang task ditebak dalam 3 versi (estimasi asli, hasil koreksi, dan gabungannya). Dibuat jadwal awal dengan EDD-MCT, TOPSIS, Max-Min, Min-Min, ditambah cara isi VM murah dulu agar task besar tidak langsung menumpuk di VM mahal.
- **(B) Mengukur panjang task asli lewat VM paling lambat (2 tahap).** Satu VM sengaja dibuat paling lambat, lalu tiap task dicoba ditempel ke sana agar kenaikan fitness resmi menunjukkan panjang aslinya untuk memperbaiki surrogate. Task super kecil yang efeknya tidak terlihat karena pembulatan dilewati. Bila budget ketat, tahap 1 langsung menjalankan SA singkat sebelum 10% budget, lalu sisanya diukur di tahap 2.
- **(C) Simulated Annealing cepat + merapikan urutan antrean.** Multi-start SA cepat dijalankan di surrogate yang sudah akurat (memindahkan task acak, task besar top 15%, task dari VM paling lambat, dan task dari VM yang telat, serta menukar task), ditambah polesan singkat fokus SLA (1,25×). Setelah itu urutan di tiap VM dirapikan: di VM 1-core, task besar yang sudah pasti telat digeser ke belakang (Moore-Hodgson) agar task kecil di belakangnya tidak ikut telat; di VM 2-core, urutan dipilih agar kedua core seimbang dan keterlambatan berkurang.
- **(D) Polesan akhir VNS.** Sisa budget dipakai mencari perbaikan langsung lewat evaluator (menukar task yang panjangnya mirip, memindahkan task dari VM paling lambat, atau pindah/tukar acak), 32 kandidat terbaik per batch, dengan penggabungan perbaikan di VM berbeda dan langkah plateau.

## 2. Pemakaian evaluation budget & surrogate
- Surrogate (gratis) dipakai untuk seluruh pencarian SA; evaluator dipakai untuk mengukur panjang task dan mengecek kandidat terbaik.
- Fase A: 6 FE (2 jadwal awal terbaik per versi).
- Fase B: maksimal 40% budget (task super kecil dilewati). Bila budget ketat dibagi 2 tahap: tahap 1 + SA singkat selesai sebelum 10% budget, sisanya di tahap 2.
- Fase C: sekitar 4–6 FE, selesai sebelum 25% budget agar nilai Efficiency (E) tinggi.
- Fase D: sisa budget. Cache mencegah jadwal yang sama dievaluasi dua kali, nilai prioritas dikirim sebagai angka kecil agar cepat, dan solver berhenti otomatis di 78% batas CPU atau 85% batas waktu wall.

## 3. Penanganan deadline / cost cap / RAM
- RAM: semua fase hanya memilih VM yang masuk daftar `eligible_vms`.
- Deadline (SLA): urutan antrean per VM dirapikan (Moore-Hodgson 1-core & penyeimbangan 2-core), SA punya langkah khusus memindahkan task dari VM yang telat ditambah polesan fokus SLA 1,25×, dan saat fitness resmi seri dipilih jadwal dengan keterlambatan lebih kecil.
- Cost cap / deadline global: penalti pelanggaran (λ = 3) sudah masuk ke rumus surrogate dan SA sehingga otomatis dihindari bila ada.

## 4. Deklarasi AI
Menulis kode: perbaikan algoritma dan kode di atas basis v7 kelompok B-5 ditulis dengan bantuan AI (Antigravity / Gemini), lalu diuji di benchmark lokal dan dipahami kelompok.
