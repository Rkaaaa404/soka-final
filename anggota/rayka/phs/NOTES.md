# Polyrhythmic Harmony Search (PHS)

Kode: `anggota/rayka/phs/algo.py` (algoritma) + `shared/core.py` (kerangka bersama).
`solver.py` = hasil `python tools/build.py rayka/phs` → **berkas inilah yang di-upload**.

## Alur & pemakaian FE (sama untuk semua, dari shared/core.py)
| fase | apa | FE |
|---|---|---|
| A `phase_a` | 3 varian panjang (raw/calib/blend) x (2 heuristik terbaik + 1 hasil SA singkat) | 9 FE |
| B `-` | tidak ada (PHS berjalan di fase C) | 0 |
| C `phase_c = phs() lalu phase_c_default` | PHS: ritme cepat (improvisasi + hill climbing, surrogate), ritme sedang (SA pada harmoni terbaik), ritme lambat tiap 20 iterasi (evaluasi resmi harmoni baru, koreksi offset surrogate). Setelah itu local search terarah evaluator. | sisa budget (dibatasi waktu) |

Evaluator hanya dipanggil lewat `Evaluator.__call__` (core). Cache membuat schedule yang sama tidak pernah
dikirim dua kali. `prio` dikirim sebagai posisi dalam VM (JSON ringkas, sehingga FE per detik lebih banyak).
Batas waktu: `Timer` menjaga CPU (75% cpu_limit) dan wall clock (70% time_limit).

## Penanganan batasan
- RAM: semua langkah memakai `md.elig[i]` (`problem.eligible_vms`), jadi tidak pernah ada assignment ilegal.
- Deadline/SLA: urutan dalam VM = EDD; SLA masuk fitness surrogate; TOPSIS di fase A memakai kriteria keterlambatan.
- Cost cap / deadline global: rumus penalti (lambda = 3) ada di `Model.compose`, jadi otomatis dihindari bila muncul di hidden instance.

## Deklarasi AI (Strategy card)
Kode ditulis dengan bantuan AI (Claude): **menulis kode**. Siapa pun yang memakai solver ini wajib memahami setiap baris
algo.py dan core.py sebelum ujian lisan.

## Hasil
| versi | label | nilai public | catatan |
|---|---|---|---|
| v1 | rayka-phs-v1 | 78 | versi awal |

## Pertanyaan latihan ujian lisan
1. Berapa FE di fase A dan dari mana angkanya? (3 varian x 3 kandidat)
2. Kenapa ada 3 varian panjang task, dan apa beda raw/calib/blend? (SSOT.md §5)
3. Di algoritmamu, bagian mana yang memakai surrogate dan bagian mana yang memakai evaluator?
4. Kenapa solver berhenti di 70% wall time walaupun CPU masih tersisa? (SSOT.md §4)
5. Apa yang terjadi bila budget habis di tengah batch? (`Evaluator`: BudgetExhausted → `final()`)
