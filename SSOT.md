# SSOT — Final Project SOKA: Hybrid Task Scheduling 2026

> **Single Source of Truth.** Berikan berkas ini sebagai konteks ke AI agent (Claude Code, Cursor, Copilot,
> ChatGPT, dll.) beserta folder `eas/`. Isinya semua yang perlu diketahui untuk mengembangkan solver: soal, aturan,
> rumus nilai, API, temuan teknis, hasil yang sudah ada, dan arah eksplorasi. Kalau ada info baru yang penting,
> perbarui berkas ini (jangan bikin dokumen terpisah).
>
> Sumber: halaman soal https://soka.it-its.id/c/hybrid-2026 (perlu login), `kit/README.md`, kode `kit/soka/*.py`,
> `kit/calibration.json`, dan eksperimen di public instance. Diperbarui: 3 Des 2026.

---

## 0. Instruksi untuk AI agent (baca dulu)

1. **Tujuan:** membuat solver Python (satu berkas) dengan **nilai setinggi mungkin** di SOKA Judge. Ukur setiap
   perubahan dengan `tools/bench.py`. Jangan menebak.
2. **Jangan ubah** `kit/` (kit resmi). Kerja di folder sendiri: `anggota/<nama>/<ide>/`.
3. **Aturan keras solver:**
   - satu berkas `.py`;
   - library hanya stdlib + numpy + scipy, tanpa internet;
   - log ke **stderr**, stdout dipakai protokol;
   - jaga batas **CPU dan wall clock** (§4).
4. **Ukur dengan bench lokal** di 6 public instance × 3 seed. Jangan overfit ke public instance: hidden instance
   lebih besar (sampai n = 1000, m = 64) dan mungkin punya cost cap.
5. **Orisinalitas penting:**
   - kode dibandingkan antar-kelompok dan dengan jawaban chatbot AI;
   - algoritma tim top 10 tidak boleh dipakai tim lain (graded ditolak bila nama algoritma sama atau kode ≥ 60%
     mirip);
   - kembangkan ide sendiri, jangan menyalin jawaban generik "GA/PSO besar".
6. **Manusia harus paham kodenya.** Ada ujian lisan per anggota tentang kode, trace run, dan Strategy card. Tulis
   kode yang jelas, berkomentar, dan jelaskan keputusan desain ke pengguna. Pemakaian AI wajib dideklarasikan.

---

## 1. Soal

**Cerita:** magang di DPTSI ITS (private cloud kampus). Departemen TI mengirim ratusan job (task) sekaligus.
Jadwalkan setiap task ke VM:
- `assign[i]` = indeks VM untuk task i;
- `prio[i]` = prioritas di antrean VM itu (angka kecil jalan duluan; seri dipecah dengan id).

**Model eksekusi** (replika CloudSim Plus `CloudletSchedulerSpaceShared`):
- semua task tiba di t = 0;
- non-preemptive, satu task memakai 1 PE;
- di tiap VM, task dijalankan menurut `prio` naik, dan task berikutnya mengambil PE yang paling awal kosong;
- waktu eksekusi `ET_i = length_i / mips_VM`.

**Tipe VM** (sama untuk semua instance, `kit/soka/vmconfig.py`):

| tipe | PE | MIPS/PE | RAM MB | tarif/s per task | porsi VM | biaya per MI |
|---|---|---|---|---|---|---|
| SMALL | 1 | 500 | 1024 | 0.02 | 40% | 4.0e-5 |
| MEDIUM | 1 | 1000 | 2048 | 0.05 | 30% | 5.0e-5 |
| LARGE | 2 | 1000 | 4096 | 0.12 | 20% | 1.2e-4 |
| XLARGE | 2 | 2000 | 8192 | 0.30 | 10% | 1.5e-4 |

VM di-indeks urut tipe (SMALL dulu). VM besar lebih cepat tapi sekitar 3× lebih mahal per pekerjaan.

**Batasan:**
- RAM: task hanya boleh di `problem.eligible_vms(i)`. Assignment ilegal ditolak.
- Deadline per task: masuk komponen SLA.
- Sebagian instance bisa punya cost cap / deadline global, yang dikenai penalti.

**Inti kesulitan:** solver hanya tahu `est_length` (estimasi). Panjang aktual hanya diketahui evaluator:
- `evaluate()` mengembalikan fitness resmi dan memakan 1 FE per schedule, termasuk duplikat;
- `problem.surrogate()` gratis tetapi memakai estimasi.

### Fitness (minimasi)
```
fitness = 0.35·M/M_LB + 0.25·C/C_LB + 0.1·DI + 0.3·SLA + 3.0·penalty
M       = makespan (selesai task terakhir)          M_LB, C_LB = problem.bounds (makespan_norm, cost_norm)
C       = Σ ET_i × tarif VM_i
DI      = (beban/PE VM terberat − teringan) / rata-rata beban/PE
SLA     = mean(tardiness)/M_LB + porsi task terlambat (finish > deadline + 0,05 s)
penalty = max(0, M − D)/D + max(0, C − Cmax)/Cmax   (hanya bila constraint ada)
```
Fitness dari evaluator dibulatkan ke 4 angka penting. Graded diverifikasi ulang dengan CloudSim Plus.

### Nilai (1–100) — `kit/soka/scoring.py`
`Nilai = 0.60·Q + 0.10·S + 0.15·E + 0.15·K`. Program dijalankan di 9 hidden instance × 3 seed, lalu dirata-rata.

- **Q (Quality):** median fitness antar-seed, diinterpolasi linear antar-anchor: BKS → 100, GA standar → 80,
  heuristik terbaik (Max-Min + EDD) → 50, random → 10, 2× random → 0.
- **S (Consistency):** CV fitness antar-seed. CV ≤ 0,5% → 100, CV ≥ 5% → 0.
- **E (Efficiency):** rata-rata Q dari best-so-far saat FE terpakai 10%, 25%, dan 50%.
- **K (Compliance):** violation = SLA + 3·penalty. Paling patuh yang diketahui → 100, heuristik terbaik → 50,
  random → 0.
- Pemetaan CPMK: K → CPMK-1, E → CPMK-2, Q + S → CPMK-3.

### Jadwal & kuota (WIB)
- Test run sudah dibuka. Graded dibuka **4 Des 2026 00:00**, ditutup otomatis **11 Des 2026 23:59**.
- Test run: 1 public instance, log stderr ditampilkan, tidak dinilai, maksimal 1 per 2 menit.
- Graded: maksimal 10 per hari per kelompok, 1 antre sekaligus. Wajib **Strategy card**: ide algoritma,
  pemakaian FE dan surrogate, penanganan deadline/cost cap/RAM, deklarasi AI.
- Nilai kelompok = submission bertanda final ★. Kalau tidak ada yang ditandai, dipakai yang tertinggi.

### Instance
**Public** (ada di `kit/instances/`, termasuk `.oracle.json` berisi panjang aktual untuk bench lokal):

| kode | dataset | n | m | budget FE | CPU limit | random | heuristic | GA | BKS |
|---|---|---|---|---|---|---|---|---|---|
| P-G-N | GoCJ | 600 | 40 | 12.000 | 25 s | 2.917 | 1.299 | 1.168 | 1.095 |
| P-G-T | GoCJ | 300 | 20 | 1.500 | 15 s | 2.704 | 1.258 | 1.159 | 1.069 |
| P-R-N | Synthetic (RAM) | 800 | 52 | 16.000 | 40 s | 1.741 | 1.087 | 0.962 | 0.881 |
| P-R-T | Synthetic heavy-tail | 500 | 32 | 2.500 | 25 s | 4.212 | 1.471 | 1.443 | 1.403 |
| P-S-N | SDSC | 600 | 40 | 12.000 | 25 s | 4.306 | 1.625 | 1.520 | 1.431 |
| P-S-T | SDSC | 300 | 20 | 1.500 | 15 s | 3.649 | 1.549 | 1.523 | 1.429 |

**Hidden** (penilaian):

| kode | dataset | n | m | budget FE |
|---|---|---|---|---|
| H-G1 / H-G2 / H-G3 | GoCJ | 300 / 600 / 1000 | 20 / 40 / 64 | 1.500 / 12.000 / 20.000 |
| H-R1 / H-R2 / H-R3 | Synthetic | 500 / 800 / 1000 | 32 / 52 / 64 | 2.500 / 16.000 / 5.000 |
| H-S1 / H-S2 / H-S3 | SDSC | 300 / 600 / 1000 | 20 / 40 / 64 | 6.000 / 3.000 / 20.000 |

- Budget = 5·n (tight) atau 20·n (normal).
- CPU limit: 15 s (n ≤ 300), 25 s (n ≤ 700), 40 s (n > 700). Wall limit = 2 × CPU limit.
- Deadline task dibangkitkan dengan `d_i = est_i / mean(MIPS) + U(0.15, 1.0) × makespan_norm`.

---

## 2. API SDK (`kit/soka_sdk.py`)
```python
from soka_sdk import run, BudgetExhausted

def solve(problem, evaluate, rng):        # rng = random.Random(seed judge) -> pakai agar reproducible
    res = evaluate([(assign, prio), ...])  # list Result(fitness, feasible, reason); 1 FE/solusi; <=256/batch
    return assign, prio                    # schedule final

if __name__ == "__main__":
    run(solve)
```

`problem` punya:
- ukuran: `n`, `m`;
- task: `est_length` (MI), `deadline` (list atau None), `ram_req`;
- VM: `mips`, `pes`, `ram`, `rate`, `eligible_vms(i)`;
- limit: `budget`, `cpu_limit_s`, `time_limit_s` (wall);
- fitness: `weights`, `bounds{makespan_norm, cost_norm}`, `constraints{deadline_s, cost_max}`;
- `surrogate(assign, prio)` dan `raw` (JSON instance).

`evaluate` punya `.remaining`, `.used`, `.best`, dan `.best_fitness`. Kalau `solve()` error atau budget habis, SDK
mengirim schedule terbaik yang pernah dievaluasi.

Protokol (JSON Lines lewat stdin/stdout):
- harness → solver: `init`;
- solver → harness: `eval`, dijawab `result`;
- solver → harness: `final`.

---

## 3. Workspace `eas/`
```
SSOT.md            ← berkas ini
README.md          ringkasan struktur & perintah
kit/               SOKA Kit resmi (JANGAN diubah)
shared/core.py     kerangka 3 fase bersama (lihat §7)
tools/
  bench.py         nilai solver seperti server (6 instance x 3 seed), jalan di Windows
  leaderboard.py   ranking semua hasil di results/  (--detail = Q/K per instance)
  build.py         shared/core.py + <folder>/algo.py -> <folder>/solver.py (satu berkas siap upload)
  analyze_instances.py, surrogate_study.py   riset data & akurasi surrogate
  make_large.py    instance uji n=900–1000, m=64 (instances_large/) untuk cek TLE di ukuran hidden terbesar
anggota/
  _template/       titik awal solver mandiri (tanpa core)
  _baseline-ai/    baseline referensi awal
  _probe/          solver khusus Test run untuk mengukur kecepatan server
  rayka/{phs,csa,minmaxga,salp,pso}/   5 solver di atas core (algo.py + solver.py + NOTES.md)
  <nama>/          folder eksplorasi tiap anggota
results/           JSON hasil bench (sumber leaderboard)
final/             submission kelompok terpilih + STRATEGY-CARD.md
```

Perintah (Python 3.12+ dengan numpy):
```bash
python tools/bench.py anggota/<nama>/<ide>/solver.py --label <nama>-<ide>-v1   # 6x3, sekitar 3 menit
python tools/bench.py <solver.py> -i P-G-T P-S-T -s 1 --no-save -v              # uji cepat + stderr solver
python tools/leaderboard.py --detail
python tools/build.py <nama>/<ide>        # bila memakai core: edit algo.py, JANGAN edit solver.py
```

- `kit/judge.py` bawaan **tidak jalan di Windows** karena memakai `preexec_fn`/`resource`. `tools/bench.py`
  memakai harness, oracle, dan rumus nilai resmi yang sama, jadi angkanya identik.
- Di Linux/macOS, `python kit/judge.py run <solver> --instance kit/instances/P-G-T.json` juga bisa dipakai.

---

## 4. Temuan kritis tentang aturan & waktu
- **Schedule final dinilai langsung oleh oracle.** Final tidak perlu dievaluasi; `evaluate()` hanya informasi.
- **Kalau crash atau TLE**, yang dipakai schedule terbaik yang **pernah dievaluasi**. Evaluasi kandidat bagus sedini
  mungkin.
- **Checkpoint E yang tidak tercapai** (FE terpakai kurang dari 10/25/50%) diisi min(best, final). Pakai sedikit FE
  dengan hasil bagus berarti E ≈ Q. Kandidat terbaik sebaiknya dievaluasi paling awal.
- **Wall clock sama pentingnya dengan CPU.**
  - Harness membaca pipe **byte per byte** (`bufsize=0` + `readline`), jadi waktu per FE ≈ ukuran JSON solusi.
  - Waktu ini tidak masuk `time.process_time()` solver, tetapi masuk wall limit (2 × CPU).
  - Di laptop: sekitar 150 FE/s dengan prio ringkas vs sekitar 95 FE/s dengan prio berupa deadline float. Di tier
    normal (12k–20k FE), FE praktis **dibatasi waktu, bukan budget** (hanya sekitar 2.700 FE di P-G-N sebelum
    wall limit).
  - Solver wajib memantau `time.monotonic()` terhadap `time_limit_s` (berhenti sekitar 70%) dan `process_time()`
    terhadap `cpu_limit_s` (sekitar 75%).
- **Perkecil payload:** kirim `prio` sebagai posisi task dalam antrean VM (0,1,2,…), bukan deadline float.
  Urutannya sama, JSON-nya lebih pendek.
- **Public instance:** MIPS aktual = nominal, dan tidak ada cost cap atau deadline global. Hidden instance
  **mungkin** punya keduanya (kode kit mendukung `perturb_mips` dan `cost_max`), jadi solver harus tetap aman.
  Constraint RAM hanya ada di P-R-N.
- **Ukuran n = 1000:** `rayka/{salp,phs,minmaxga}` berstatus OK di instance uji n = 900–1000, m = 64 (wall sekitar 56 s dari 80 s,
  sekitar 3.000–4.000 FE). Cek dengan `python tools/make_large.py` lalu `tools/bench.py ... --inst-dir instances_large -i L-G-N L-S-T L-R-T`.
- **Server (Test run #56, Salp, P-G-N seed 1):** OK, CloudSim ✓ match, fitness 1,1904 (Q ≈ 75), **3.658 FE dalam
  35,3 s** (lebih banyak FE daripada laptop, sekitar 2.700). Solver berhenti karena guard wall 70%. Server tidak
  lebih lambat dari laptop.

---

## 5. Model galat estimasi (`kit/calibration.json`)
- `est = length_aktual × r`. Distribusi r bergantung pada **peringkat panjang aktual task di dalam instance**
  (20 bin, tabel 20 × 51 kuantil). Sudah terverifikasi cocok dengan public instance.
- Median r per bin (dari task terpendek ke terpanjang):
  `1.31 1.28 1.26 1.30 1.27 1.23 1.19 1.20 1.13 1.02 1.00 0.89 1.00 0.88 0.84 0.76 0.74 0.70 0.68 0.645`
  - task pendek di-overestimate sekitar 1,3×;
  - task terpanjang di-underestimate (aktual ≈ 1,55 × est);
  - sebaran per task besar: p10–p90 rasio aktual/est ≈ 0,53–1,5.
- **Akurasi surrogate** (Spearman fitness surrogate vs aktual pada schedule acak di sekitar heuristik,
  `tools/surrogate_study.py`):
  - kalibrasi peringkat `est / median_r[bin]` **membantu** heavy-tail (SDSC, P-R-T): ρ 0,97 → 0,99, bias hilang;
  - kalibrasi yang sama **merugikan** GoCJ: rentang panjangnya sempit, sehingga peringkat estimasi didominasi
    noise (regression to the mean);
  - estimator Bayesian (posterior mean) memperbaiki galat per task dan GoCJ, tetapi merugikan heavy-tail;
  - kesimpulan: **tidak ada satu surrogate terbaik**. Core memakai 3 varian (raw / calib / blend) dan memilih
    secara online dengan FE.

---

## 6. Gap ke BKS = masalah informasi, bukan optimizer
SA yang sama dijalankan 8 s dengan panjang **aktual** (cheat, hanya riset) vs dengan estimasi terbaik:

| instance | SA + aktual | SA + estimasi | heuristic | GA | BKS |
|---|---|---|---|---|---|
| P-G-T | **1.068** | 1.221 | 1.258 | 1.159 | 1.069 |
| P-G-N | **1.103** | 1.241 | 1.299 | 1.168 | 1.095 |
| P-R-T | **1.419** | 1.475 | 1.471 | 1.443 | 1.403 |
| P-S-T | **1.439** | 1.485 | 1.549 | 1.523 | 1.429 |
| P-R-N | **0.893** | 1.062 | 1.087 | 0.962 | 0.881 |
| P-S-N | **1.450** | 1.502 | 1.625 | 1.520 | 1.431 |

Kalau datanya benar, optimizer berbasis surrogate yang cepat sudah setara BKS. Semua sisa gap berasal dari noise
estimasi. Implikasinya: mengganti metaheuristik (GA → PSO → …) di surrogate **hampir tidak menaikkan nilai**.
Pengungkit terbesar adalah **cara memakai FE untuk mendapat informasi tentang durasi aktual** dan memilih schedule
yang benar-benar bagus di data aktual.

---

## 7. Kerangka bersama `shared/core.py` (opsional dipakai)
Tiga fase. Algoritma cukup mengisi fase B dan/atau C di `algo.py`, lalu `tools/build.py` menggabungkannya.

| fase | fungsi | isi | FE |
|---|---|---|---|
| A | `phase_a` | 3 varian panjang (raw/calib/blend) × heuristik (EDD-MCT, TOPSIS, Max-Min, Min-Min) + SA singkat; evaluasi 9 kandidat; pilih varian terbaik | 9 |
| B | `phase_b(ctx, until)` | metaheuristik di surrogate → list kandidat; `submit_candidates` mengevaluasi ≤ 16 terbaik | ≤ 16 |
| C | `phase_c(ctx)` atau `phase_c_default` | default: local search terarah evaluator (300 tetangga disaring delta surrogate, 32 terbaik dievaluasi per batch, terima perbaikan resmi terbaik) | sisa (dibatasi waktu) |

Komponen penting:
- `Model.fitness(a)`: surrogate O(n) dengan rumus resmi; urutan dalam VM = EDD.
- `Sched`: evaluasi inkremental per langkah relocate/swap, sekitar 30k langkah/s.
- `anneal()`: SA. `local_search()`: hill climbing.
- `Evaluator`: cache (tidak ada FE ganda), prio ringkas, batch ≤ 256, aman terhadap `BudgetExhausted`.
- `Timer`: guard CPU 75% dan wall 70%.
- `KeyCodec`: encoding random-key untuk algoritma kontinu.
- `topsis_build`: konstruksi TOPSIS dengan kriteria finish time, cost, keterlambatan, dan beban.

Template minimal `algo.py`:
```python
"""Nama algoritma + penjelasan singkat."""
from core import *  # BUILD:STRIP

def my_phase_b(ctx, until):           # ctx.md (Model), ctx.rng, ctx.timer, ctx.seeds [(fit_resmi, assign)], ctx.ev
    ...
    return [assign1, assign2, ...]    # kandidat; core yang mengevaluasi

SOLVE = make_solve(phase_b=my_phase_b, phase_c=None, name="NamaAlgo")
```

---

## 8. Hasil sejauh ini (public, 6 instance × 3 seed, `tools/leaderboard.py`)

| solver | nilai | Q | S | E | K | catatan |
|---|---|---|---|---|---|---|
| kit `edd_mct` | 56 | 45.0 | 100 | 45.0 | 82.8 | 0 FE; K tinggi |
| kit `local_search` | 62 | 57.6 | 85.6 | 57.7 | 70.5 | |
| `_baseline-ai` v1 | 77 | 77.7 | 87.5 | 73.8 | 73.4 | satu berkas tanpa core |
| `rayka/salp` (Salp Swarm) | **79** | 79.2 | 89.6 | 75.5 | 72.5 | core + SSA random-key + SA memetik |
| `rayka/salp_w85` (Salp, wall 85% / CPU 80%) | 79 | 78.9 | 92.7 | 75.6 | 73.7 | +sekitar 20% FE di tier normal; Q tidak berubah signifikan |
| `rayka/v2` (Salp adaptif + merge + prio ringkas, wall 85%) | 79–81 | 79.0–81.4 | 89–92 | 76.5–78.3 | 74.6–76.4 | Instance besar n=1000 (4 seed): median lebih baik di L-G-N/L-S-T/L-R-T, FE sekitar 5.900 vs 3.100 |
| `rayka/v3` (v2 + VNS terarah evaluator: tukar task berpanjang mirip, pindah dari VM kritis, plateau, 8 tetangga eksplorasi tanpa saringan) | 84 | 83.7 | 94.5 | 79.5 | 79.5 | n=1000 (4 seed): median L-G-N 1,188 · L-S-T 1,489 · L-R-T 1,756; semua OK, sekitar 69 dari 80 detik |
| `rayka/minmaxga` (GA seed Max-Min/Min-Min) | 78 | 78.0 | 89.9 | 75.2 | 73.3 | |
| `rayka/phs` (Polyrhythmic Harmony Search) | 78 | 77.6 | **98.6** | 75.3 | 71.5 | paling konsisten |
| `rayka/csa` (Clonal Selection, B + C) | 77 | 76.3 | 92.1 | 73.5 | 70.1 | CLONALG juga di fase C |
| `rayka/pso` (PSO random-key) | 77 | 76.6 | 96.3 | 74.6 | 70.4 | |

Pola per instance (semua solver core):
- kuat: P-S-T (Q ≈ 88), P-G-T (≈ 84), P-S-N (≈ 83);
- lemah: **P-R-T (Q ≈ 61–66)**, P-G-N (≈ 75), P-R-N (66–79, varians besar);
- **K turun ke sekitar 72** dari 83 (EDD-MCT), karena optimasi menukar SLA dengan makespan dan cost.

Nilai kelima solver core hampir sama karena fase C-nya sama, dan fase C itulah yang paling menentukan.

---

## 9. Arah eksplorasi (bebas; pilih yang menarik, jangan semua orang sama)
1. **Kalibrasi digital twin dari FE.**
   - Setiap pasangan (schedule, fitness resmi) adalah persamaan tentang panjang aktual.
   - Langkah local search memindahkan 1–2 task, jadi selisih fitness berisi informasi tentang task itu.
   - Fit L (per bin, per kelompok, atau per task, dengan prior dari tabel galat §5) supaya surrogate cocok dengan
     fitness resmi, lalu optimasi ulang. Ceritanya kuat untuk CPMK-2.
2. **Surrogate robust (skenario).** Sampel K skenario panjang aktual dari tabel galat, lalu optimasi fitness
   rata-rata atau kuantil. Hasilnya lebih tahan noise daripada satu tebakan.
3. **Pemilihan surrogate secara online.** Evaluasi beberapa schedule beragam, ukur korelasi tiap varian terhadap
   fitness resmi, lalu pakai yang terbaik atau kombinasi berbobot.
4. **Fase C yang lebih pintar.**
   - Pilih tetangga berdasarkan ketidakpastian (task panjang dengan galat besar), bukan hanya delta surrogate.
   - Bandit atau Thompson sampling untuk alokasi FE.
   - Terima beberapa perbaikan yang tidak saling bertabrakan sekaligus.
5. **Throughput FE.** Payload lebih kecil berarti lebih banyak informasi per detik di tier normal.
6. **Compliance (K, 15%).** Urutan dalam VM yang lebih baik dari EDD murni (slack, WSPT berbobot), atau penalti SLA
   tambahan di surrogate, untuk menaikkan K tanpa menurunkan Q.
7. **P-R-T / heavy-tail.** Makespan didominasi beberapa task raksasa. Taruh task raksasa di XLARGE dan seimbangkan
   sisanya. Pertimbangkan heuristik khusus.
8. **Konsistensi (S).** Hasil yang bergantung pada sisa waktu menaikkan CV. Bisa diatasi dengan budget iterasi
   deterministik.

---

## 10. Checklist sebelum upload
- [ ] Satu berkas, hanya stdlib/numpy/scipy, tidak ada `print` ke stdout.
- [ ] Bench penuh 6 × 3 tanpa status TLE/RE; nilai tercatat di `results/`.
- [ ] Guard CPU dan wall clock ada; kandidat terbaik sudah dievaluasi sebelum waktu habis.
- [ ] Aman bila `deadline` None, ada `cost_max` / `deadline_s`, MIPS berbeda, atau constraint RAM.
- [ ] Coba dulu sebagai Test run (lihat log), baru Graded, lalu tandai ★.
- [ ] Strategy card diisi (`final/STRATEGY-CARD.md`), termasuk deklarasi AI yang jujur.
- [ ] Semua anggota bisa menjelaskan kode: berapa FE per fase, di baris mana evaluator dipanggil, dan kenapa Q
      rendah di instance tertentu.


## Hasil graded
- **#62** (`final/solver.py`, Salp): nilai **75** (Q 74,6 · S 95,6 · E 72,5 · K 65,8). Semua OK. Paling lemah di
  instance n=1000: H-G3 Q 61, H-R3 Q 54,8. Di sana solver dibatasi waktu (sekitar 3.500 dari 20.000 FE).
- **Pelajaran:**
  - Di n=1000, optimasi surrogate (Salp/SA) lebih berharga daripada tambahan FE untuk local search; jangan dipangkas.
  - Waktu per FE didominasi ukuran JSON yang dibaca harness byte per byte (oracle cuma sekitar 0,7 ms).
  - Oracle mengurutkan task per VM berdasarkan (prio, id), jadi prio cukup naik bila urutan EDD mundur dalam id.
    Dengan begitu prio kebanyakan 1 digit.
- **v3** (terinspirasi pola A-2: walk yang dipandu evaluator + plateau, tapi implementasi dan nama sendiri).
  Tukar task berpanjang mirip efektif karena surrogate tidak bisa membedakannya, sedangkan evaluator bisa.
  Langkah ini mengeksploitasi galat estimasi.
- **#72** (`final/solver_v3.py`, Salp + VNS): nilai **83** (Q 83,1 · S 97,4 · E 80,1 · K 76,0). Q terendah ada di
  H-G3 (74), H-S1 (79), H-R3 (79), dan H-G2 (80).

## Riset menuju 90 (4 Des)
- **Batas atas informasi:** SA dengan panjang task ASLI (6 detik, mulai dari EDD-MCT) dibanding koreksi global
  terbaik `L = est*(calib/est)^w`:

  | Instance | Dengan panjang asli | Koreksi global terbaik | BKS |
  |---|---|---|---|
  | P-G-N | 1,103 | 1,268 | 1,095 |
  | P-R-N | 0,903 | 1,067 | 0,881 |

  Di SDSC dan P-R-T celahnya kecil. Kesimpulan: untuk GoCJ dan SYN, celahnya adalah informasi per task.
  Koreksi global saja tidak cukup.
- **Belajar panjang per task dari selisih Δfitness resmi − Δsurrogate (NLMS/Kaczmarz) gagal:**
  - tanpa clip, divergen;
  - dengan clip ±0,03 dan atribusi hanya ke task yang dipindah, galat turun dari 0,233 ke 0,195 (lambat);
  - dengan atribusi ke semua task di VM tersentuh, malah memburuk.
- **Titik awal local search berpengaruh besar.** Di P-G-N (120 batch × 32 FE, oracle langsung), hasil akhirnya
  1,16–1,31 tergantung heuristik dan varian awal. Fitness awal tidak memprediksi hasil akhir.
- **v3 tanpa Salp** (`anggota/rayka/v4/ablasi/nosalp.py`): public 83, hampir sama dengan v3 (84).
- **Multi-start dengan seleksi bertahap (racing) kalah dari single-start** pada budget yang sama:

  | Instance | Racing | Single-start |
  |---|---|---|
  | P-G-N | 1,175 | 1,165 |
  | P-R-N | 1,026 | 0,992 |
  | P-S-N | 1,488 | 1,471 |

  Kesimpulan: local search terus membaik, jadi budget sebaiknya dipusatkan ke satu jalur.
- **Tidak mengirim `prio` (urutan id) saat evaluasi:** korelasi peringkat dengan evaluasi EDD cuma 0,41–0,69, jadi ide
  ini tidak bisa dipakai.
- **v4 (`anggota/rayka/v4/solver.py`, upload di `final/solver_v4.py`):** strategi dipilih per keluarga instance
  (`problem.family`).
  - GoCJ/SDSC: 12 heuristik mentah (4 heuristik × 3 varian panjang) dievaluasi, lalu langsung VNS. Tanpa SA dan Salp.
  - SYN: jalur v3, yaitu polesan SA + Salp.
  - Hasil public: nilai 85 (Q 84,6 · S 99,4 · E 81,0 · K 78,9); v3 dapat 84.
  - Instance besar: L-G-N 1,183 (v3 1,188); L-S-T 1,496 (v3 1,489, sedikit lebih buruk dan masih dalam batas noise).
- **#73** (`final/solver_v4.py`): nilai **85** (Q 85,0 · S 99,0 · E 80,1 · K 77,5). 8 dari 9 instance hidden naik
  dibanding #72. Ini submission terbaik saat ini.

## Riset GoCJ besar (setelah #73)
- **Profil v4 di L-G-N:**
  - 94% waktu habis menunggu evaluasi (pipe harness); membuat tetangga cuma sekitar 6%.
  - Tingkat sukses per jenis langkah: pindah-dari-VM-kritis 14% (tapi cepat habis setelah makespan seimbang),
    tukar-mirip 0,8%, eksplorasi 1,1%, tukar acak 1,8%.
- **v5** (`anggota/rayka/v5/solver.py`, porsi slot per jenis langkah adaptif ala ALNS):
  - L-G-N median 1,178 (v4 1,183, masih dalam batas noise);
  - public 83 (v4 85). **Tidak dipakai.**
- **Koreksi Bayes panjang task** (prior GoCJ/SDSC dari calibration.json + tabel galat bersyarat):
  - Galat per task di GoCJ turun dari 0,31 ke 0,17.
  - Tapi SA dengan panjang itu lebih buruk. Penyebabnya, tabel bersyarat untuk kelompok 19 terlalu sempit
    (r 0,630–0,689), sehingga task 525k dengan r=0,705 ditebak 78k.
  - Dengan likelihood campuran 0,3 tabel + 0,7 `tempered_percentiles`, hasilnya setara blend
    (P-G-N 1,238 vs 1,244), masih jauh dari panjang asli (1,10).
  - Kesimpulan: rata-rata posterior tidak menggantikan identitas per task. Prototipe ada di
    scratchpad (`bayes_fast.py`), tidak dimasukkan ke solver.

## Identifikasi panjang task lewat probe (v6, 4 Des)
- **Pola top 3 baru** (C-8 95, C-2 94, C-7 91): semuanya mengidentifikasi panjang task dari evaluator. Nama dan kode
  mereka tidak dipakai; desain probe di bawah ini dibuat sendiri.
- **Ide probe:**
  - Satu VM 1-PE (SMALL) dibuat paling lama selesai. Caranya, task-task terbesar dipindah ke sana sampai
    selesainya 1,3× VM lain menurut estimasi.
  - Task i ditempel paling akhir di VM itu (prio > semua task di VM tsb), sehingga makespan naik tepat L_i/500.
    Untuk task rata-rata itu sekitar 0,06 fitness, sedangkan resolusi pembulatan cuma 0,001.
  - Satu task = satu FE.
- **Menyelesaikan panjangnya:**
  - Selisih fitness probe − dasar dihitung ulang di model (cukup VM asal dan VM probe, lewat `vm_stats`) sebagai
    fungsi L_i, lalu di-solve dengan secant.
  - Hasilnya digabung dengan estimasi awal, dibobot presisi:
    - galat ukur = 0,41·ulp / kemiringan;
    - galat prior = 0,3·L0.
  - Diulang 3 kali karena task lain ikut membaik.
- **Detail desain:**
  - Task yang menjadi pemberat di-probe di jadwal dasar kedua.
  - Task yang dibatasi RAM memakai VM probe sesuai tipe termurahnya. Untuk VM 2-PE, task ditaruh paling depan.
- **Akurasi:**
  - GoCJ dan SYN-N: galat median 0,5–1% (sebelumnya 24%).
  - SDSC dan SYN heavy-tail: median 3–7%. Task kecil tertutup pembulatan, tapi galat berbobot panjang hanya 0,3–0,5%.
- **SA 6 detik dengan panjang hasil identifikasi** hampir sama dengan SA yang diberi panjang asli:

  | Instance | Panjang identifikasi | Panjang asli |
  |---|---|---|
  | P-G-N | 1,108 | 1,104 |
  | P-R-N | 0,925 | 0,899 |
  | P-S-N | 1,483 | 1,476 |

- **Gagal:** koreksi offset pembulatan jadwal dasar (y0 − model) membuat hasil divergen karena galat pemberat masuk
  ke makespan. Ide ini dibuang.
- **v6** (`anggota/rayka/v6/solver.py` = `final/solver_v6.py`): A (12 heuristik) → I (identifikasi, ~n FE, maksimal
  40% budget, berhenti di t=0,5) → SA + Salp di model hasil identifikasi (semua keluarga) → VNS.
  - Public 3 seed: **93** (Q 95,6 · S 100 · E 89,6 · K 78,5); v4 dapat 85.
  - Instance besar: L-G-N 1,089 (v4 1,183); L-S-T 1,450 (v4 1,496); L-R-T 1,709.
  - Kelemahan: E di instance tight, karena probe memakan budget awal.
- **#94** (`final/solver_v6.py`): nilai **91** (Q 94,3 · S 97,8 · E 87,3 · K 75,5).
  - H-G3 Q 97,1; H-R3 terlemah (Q 87,5, E 72,2); H-R1 Q 89,3.
  - H-S3: S 84 karena seed #1 dapat 1,441, padahal dua seed lain 1,40.

## v7 (4 Des sore)
- **Probe dua tahap** bila budget kecil:
  - tahap 1: task terpanjang sampai 10% budget dikurangi 30 FE;
  - lalu solve, SA singkat (0,05 waktu), dan evaluasi hasilnya;
  - tahap 2: sisa task.
  - Dampak: E di tight naik. P-R-T 76,7 → sekitar 86–90; P-G-T 86,8 → 89–91.
- **Porsi probe tetap** (MAX_PROBE_SHARE 0,08/0,12/0,16) ternyata merugikan GoCJ tight (Q 98 → 94). Tidak dipakai.
- **Salp diganti satu SA lanjutan** (T0_rel 0,005) dari jadwal terbaik.
  - Dengan surrogate akurat, satu SA panjang mengalahkan multi-start 4×¼ waktu. Contoh panjang asli, 12 detik:
    P-R-T 1,409 vs 1,418.
  - Porsi waktu SA: 0,4–0,7 terbaik (public 94); 0,2–0,5 dapat 93; 0,6–0,85 dapat 93 (P-S-N turun).
- **Versi bersih** `anggota/rayka/v7/solver.py` = `final/solver_v7.py` (kode Salp/KeyCodec dibuang):
  - public 93–94 (Q 96,0–96,8 · E 92,8–93,2), noise antar-run sekitar 1;
  - besar: L-G-N 1,093, L-R-T 1,712, L-S-T 1,439.
- **#113** (`final/solver_v7.py`): nilai **93** (Q 96,2 · S 100 · E 92,8 · K 76,1). Ini submission terbaik saat ini.
  - Q per instance: H-G1 98,6; H-G2 97,2; H-G3 97,3; H-R1 95,5; H-R2 96,8; H-R3 89,6; H-S1 97,1; H-S2 98,2;
    H-S3 95,4.
  - Terlemah: H-R3 (Q 89,6, K 54,5).
