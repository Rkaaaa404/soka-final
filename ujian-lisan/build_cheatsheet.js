// Cheatsheet ujian lisan versi ringkas: kode kiri, penjelasan kanan
const fs = require("fs");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell, WidthType, ShadingType,
  BorderStyle, AlignmentType, HeadingLevel, LevelFormat, Footer, Header, PageNumber, LineRuleType,
  VerticalAlign,
} = require("docx");

const SRC = fs.readFileSync(process.argv[2], "utf8").replace(/\r/g, "").split("\n");
const OUT = process.argv[3];
const L = (n) => SRC[n - 1];

const FONT = "Calibri", MONO = "Consolas";
const W = 10178; // A4, margin kiri-kanan 0.6"
const NAVY = "1F3864", BLUE = "1F4E79", RED = "B00000";
const BASE = 19; // 9.5 pt

function runs(text, base = {}) {
  const out = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`|\bL\d{2,4}(?:-\d{2,4})?\b)/g;
  let last = 0, m;
  const sz = base.size || BASE;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), font: FONT, ...base }));
    const t = m[0];
    if (t.startsWith("**")) out.push(new TextRun({ text: t.slice(2, -2), bold: true, font: FONT, ...base }));
    else if (t.startsWith("`")) out.push(new TextRun({ text: t.slice(1, -1), font: MONO, size: sz - 2, color: base.color, shading: { type: ShadingType.CLEAR, fill: "EDEDED", color: "auto" } }));
    else out.push(new TextRun({ text: t, bold: true, color: BLUE, font: FONT, size: sz }));
    last = m.index + t.length;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), font: FONT, ...base }));
  return out;
}

const body = [];
const P = (t, o = {}) => body.push(new Paragraph({ children: runs(t, o.run || {}), spacing: { after: o.after ?? 60 } }));
const H1 = (t) => body.push(new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun(t)] }));
const H2 = (t) => body.push(new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(t)] }));
const B = (t) => body.push(new Paragraph({ numbering: { reference: "bul", level: 0 }, children: runs(t), spacing: { after: 30 } }));
function box(lines, fill = "E8F0FB", border = BLUE) {
  lines.forEach((t, k) => body.push(new Paragraph({
    children: runs(t), shading: { type: ShadingType.CLEAR, fill, color: "auto" },
    border: { left: { style: BorderStyle.SINGLE, size: 24, color: border, space: 6 } },
    spacing: { after: k === lines.length - 1 ? 100 : 0, before: k === 0 ? 40 : 0 }, indent: { left: 120, right: 120 },
  })));
}

const thin = { style: BorderStyle.SINGLE, size: 4, color: "B7C3D7" };
const none = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
function table(headers, rows, widths, sz = 16) {
  const mk = (txt, w, head, zebra) => new TableCell({
    width: { size: w, type: WidthType.DXA }, borders: { top: thin, bottom: thin, left: thin, right: thin },
    shading: { type: ShadingType.CLEAR, color: "auto", fill: head ? NAVY : zebra ? "F3F6FA" : "FFFFFF" },
    margins: { top: 25, bottom: 25, left: 70, right: 70 },
    children: String(txt).split("\n").map((ln) => new Paragraph({ children: runs(ln, head ? { bold: true, color: "FFFFFF", size: sz } : { size: sz }), spacing: { after: 0 } })),
  });
  const trs = [];
  if (headers) trs.push(new TableRow({ tableHeader: true, cantSplit: true, children: headers.map((h, i) => mk(h, widths[i], true)) }));
  rows.forEach((r, k) => trs.push(new TableRow({ cantSplit: true, children: r.map((c, i) => mk(c, widths[i], false, k % 2 === 1)) })));
  body.push(new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: widths, rows: trs }));
  body.push(new Paragraph({ children: [], spacing: { after: 60 } }));
}

// ---------- kode di kiri, penjelasan di kanan
const CIRC = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳";
const CODE_W = 6500, NOTE_W = W - CODE_W;
function code(title, ranges, marks) {
  const lo = ranges[0][0], hi = ranges[ranges.length - 1][1];
  body.push(new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun(`${title}  `), new TextRun({ text: `L${lo}-${hi}`, color: BLUE })] }));
  // baris yang ditampilkan + penanda celah
  const items = [];
  ranges.forEach(([a, b], k) => {
    if (k > 0) items.push({ gap: true });
    for (let n = a; n <= b; n++) items.push({ n });
  });
  const shown = items.filter((x) => !x.gap && L(x.n).trim() !== "");
  const indent = Math.min(...shown.map((x) => L(x.n).match(/^ */)[0].length));
  const keys = Object.keys(marks).map(Number).sort((a, b) => a - b);
  keys.forEach((k) => { if (!items.some((x) => x.n === k)) throw new Error(`mark L${k} tidak tampil di ${title}`); });
  const badge = {}; keys.forEach((k, i) => (badge[k] = CIRC[i]));

  // posisi baris yang punya catatan -> rentang rowSpan
  const starts = items.map((x, i) => (x.n !== undefined && badge[x.n] ? i : -1)).filter((i) => i >= 0);
  const spanAt = {};
  if (starts[0] > 0) spanAt[0] = { len: starts[0], note: null };
  starts.forEach((s, j) => (spanAt[s] = { len: (j + 1 < starts.length ? starts[j + 1] : items.length) - s, note: items[s].n }));

  const line = { line: 172, lineRule: LineRuleType.EXACT };
  const rows = items.map((x, i) => {
    let codeCell;
    if (x.gap) {
      codeCell = new TableCell({ width: { size: CODE_W, type: WidthType.DXA }, borders: { top: none, bottom: none, left: none, right: none }, shading: { type: ShadingType.CLEAR, color: "auto", fill: "F6F8FA" }, margins: { top: 0, bottom: 0, left: 60, right: 40 },
        children: [new Paragraph({ spacing: { after: 0, ...line }, children: [new TextRun({ text: "     ⋮", font: MONO, size: 14, color: "8A8A8A" })] })] });
    } else {
      const hl = !!badge[x.n];
      const txt = L(x.n).slice(indent) || " ";
      codeCell = new TableCell({ width: { size: CODE_W, type: WidthType.DXA }, borders: { top: none, bottom: none, left: none, right: none },
        shading: { type: ShadingType.CLEAR, color: "auto", fill: hl ? "FFE98A" : "F6F8FA" }, margins: { top: 0, bottom: 0, left: 60, right: 40 },
        children: [new Paragraph({ spacing: { after: 0, ...line }, children: [
          new TextRun({ text: String(x.n).padStart(4, " ") + (hl ? badge[x.n] : " ") + " ", font: MONO, size: 14, color: hl ? RED : "8A8A8A", bold: hl }),
          new TextRun({ text: txt, font: MONO, size: 14, bold: hl }),
        ] })] });
    }
    const cells = [codeCell];
    if (spanAt[i]) {
      const s = spanAt[i];
      cells.push(new TableCell({
        width: { size: NOTE_W, type: WidthType.DXA }, rowSpan: s.len, verticalAlign: VerticalAlign.TOP,
        borders: { top: s.note ? { style: BorderStyle.DOTTED, size: 4, color: "C9CED6" } : none, bottom: none, left: thin, right: none },
        margins: { top: 0, bottom: 0, left: 100, right: 40 },
        children: [new Paragraph({ spacing: { after: 0, line: 200, lineRule: LineRuleType.AT_LEAST }, children: s.note
          ? [new TextRun({ text: badge[s.note] + " ", bold: true, color: RED, font: FONT, size: 16 }), ...runs(marks[s.note], { size: 16 })]
          : [new TextRun({ text: "", size: 16 })] })],
      }));
    }
    return new TableRow({ children: cells });
  });
  body.push(new Table({
    width: { size: W, type: WidthType.DXA }, columnWidths: [CODE_W, NOTE_W], rows,
    borders: { top: thin, bottom: thin, left: thin, right: thin, insideHorizontal: none, insideVertical: thin },
  }));
  body.push(new Paragraph({ children: [], spacing: { after: 40 } }));
}

/* ===================================================================== ISI */

body.push(new Paragraph({ children: [new TextRun({ text: "Cheatsheet ujian lisan SOKA", bold: true, size: 34, color: NAVY, font: FONT })], spacing: { after: 0 } }));
body.push(new Paragraph({ children: [new TextRun({ text: "Hybrid Task Scheduling 2026 · Kelompok B-5 · Submission #323 ★", size: 22, color: BLUE, font: FONT })], spacing: { after: 100 } }));

table(null, [
  ["Submission final", "#323 \"Probe-Identified SA + Evaluator VNS (v9) 2\", hybrid, graded, 7 Des 2026 09:22 WIB, bertanda ★"],
  ["Nilai", "**96**. Q 98.4 (kualitas), S 100 (stabil), E 96.2 (cepat bagus), K 80.9 (patuh deadline). 0.6·98.4 + 0.1·100 + 0.15·96.2 + 0.15·80.9 = 95.6, dibulatkan 96."],
  ["Kode", "`solver.py` di #323 sama persis dengan `final/solver_v9.py` (1435 baris). Nomor baris di cheatsheet ini sama dengan yang dibuka penguji."],
  ["Lain-lain", "Cuma library bawaan Python (`bisect`, `math`, `sys`, `time`) dan `soka_sdk`, tanpa numpy. 27 dari 27 run berhasil, semua lolos cek CloudSim."],
], [1700, 8478], 17);

box([
  "**Cara jawab dalam 35 detik:** jawab intinya dulu dalam satu kalimat, lalu tunjuk fungsi dan nomor barisnya, lalu tambah satu alasan atau angka.",
  "Contoh: \"Evaluator resmi cuma dipanggil di dua tempat, baris L891 di eval_pairs dan L1035 di run_probes. Semua tahap lain lewat eval_pairs, jadi jadwal yang sama tidak pernah dinilai dua kali.\"",
  "Benar dengan bukti 0, tanpa bukti −2, salah −4, diam −5. Kalau tahu intinya, langsung angkat tangan, lalu cari barisnya di bagian 4.",
], "FFF6DD", "C98A00");

/* ---- 1 */
H1("1. Istilah dasar (baca ini dulu)");
table(["Istilah", "Artinya dalam bahasa sederhana", "Di kode"], [
  ["Task, VM, PE", "Task = pekerjaan yang harus dijalankan. VM = komputer virtual tempat task jalan. PE = core di VM. SMALL 1 core 500 MIPS, MEDIUM 1 core 1000, LARGE 2 core 1000, XLARGE 2 core 2000 (MIPS = kecepatan)", "L123-125"],
  ["Jadwal: assign dan prio", "assign = task ini ditaruh di VM mana. prio = nomor antrean di VM itu, angka kecil jalan duluan", "L246-257"],
  ["Panjang task", "Seberapa berat task. Solver cuma diberi perkiraan (`est_length`) yang bisa meleset sekitar 30%. Waktu jalan = panjang / MIPS", "L94-111"],
  ["Fitness", "Skor satu jadwal, makin kecil makin bagus. Gabungan dari makespan, biaya, ketidakseimbangan beban, dan keterlambatan", "L208-229"],
  ["Makespan", "Waktu sampai task terakhir selesai", "L210"],
  ["Deadline, telat, SLA", "Tiap task punya batas waktu. Telat kalau selesai lewat deadline + 0.05 detik. SLA = ukuran seberapa banyak dan seberapa lama yang telat", "L182-186, L222"],
  ["Evaluator", "Fungsi resmi dari judge yang menghitung fitness asli sebuah jadwal", "L891, L1035"],
  ["FE dan budget", "FE = satu kali minta nilai ke evaluator. Jumlahnya dibatasi (budget), misalnya 1.500 atau 20.000", "L855"],
  ["Surrogate (model kami)", "Kalkulator fitness buatan kami sendiri. Gratis, tidak makan FE, tapi hasilnya hanya seakurat data panjang task yang kami punya", "L115"],
  ["Probe", "Jadwal uji coba yang dikirim ke evaluator hanya untuk mengukur panjang satu task", "L953-1104"],
  ["Prior", "Tebakan awal panjang task sebelum diukur", "L1403"],
  ["ulp", "Langkah pembulatan terkecil. Evaluator membulatkan fitness ke 4 angka penting, jadi untuk fitness 1.xxx langkahnya 0.001", "L953-954"],
  ["Heuristik", "Aturan cepat untuk menyusun jadwal, misalnya: taruh tiap task di VM yang paling cepat menyelesaikannya (MCT)", "L737-851"],
  ["EDD", "Urutkan task dari deadline paling dekat", "L144-148"],
  ["Moore-Hodgson", "Cara mengurutkan antrean satu mesin supaya jumlah task yang telat sesedikit mungkin", "L262-288"],
  ["SA (Simulated Annealing)", "Coba-coba perubahan acak. Di awal kadang mau menerima perubahan yang lebih jelek supaya tidak terjebak, makin lama makin pilih-pilih", "L443-649"],
  ["VNS / local search", "Coba banyak perubahan kecil, kirim yang paling menjanjikan ke evaluator, ambil yang terbukti lebih baik", "L1305-1381"],
  ["Q, S, E, K", "Q = kualitas hasil akhir. S = hasil stabil antar-run. E = sudah bagus sejak awal (dicek saat FE terpakai 10%, 25%, 50%). K = patuh deadline dan batas biaya", "bagian 5"],
  ["BKS", "Best Known Solution, hasil terbaik yang diketahui. Dapat Q = 100", ""],
  ["GoCJ, SDSC, SYN", "Tiga jenis dataset. SDSC dan sebagian SYN heavy-tail: kebanyakan task kecil, sedikit task yang sangat besar", ""],
], [2000, 6678, 1500], 15);

/* ---- 2 */
H1("2. Dua pertanyaan pembuka");
H2("Kenapa pilih algoritma ini?");
box([
  "Masalah utamanya ada di data panjang task. Solver cuma diberi perkiraan yang bisa meleset sekitar 30%. Kami tes dengan menjalankan SA yang sama dua kali. Pakai perkiraan, hasilnya 1.241. Pakai panjang asli dari file oracle lokal, hasilnya 1.103, hampir sama dengan BKS 1.095. Artinya algoritma pencariannya sudah cukup, yang perlu diperbaiki datanya.",
  "Jadi solver kami memakai sebagian jatah FE untuk mengukur panjang task yang asli (L1181). Setelah datanya benar, SA mencari jadwal di model kami sendiri tanpa menghabiskan FE (L443). Sisa FE dipakai VNS untuk mengecek perbaikan langsung ke evaluator resmi (L1305).",
]);
B("Sebelumnya kami sudah coba lima algoritma lain: Salp 79, GA 78, Harmony Search 78, Clonal Selection 77, PSO 77 (tes public). Nilainya mirip semua karena semuanya mencari di model yang datanya salah. Setelah datanya benar, satu SA panjang malah lebih bagus daripada Salp (P-R-T 1.409 lawan 1.418).");
B("SA cocok karena tiap langkahnya murah. Memindah satu task cuma mengubah 2 VM, jadi cukup dua VM itu yang dihitung ulang (L565-576), sekitar 100 ribu langkah per detik.");
B("Model kami masih sedikit meleset untuk task yang ukurannya mirip. VNS sengaja menukar task-task seperti itu lalu mengecek ke evaluator (L690), jadi sisa galat itu ikut terkoreksi.");
B("Heuristik di awal langsung memberi jadwal yang cukup bagus di FE ke-6. Ini menjaga nilai E dan jadi cadangan kalau ada error.");

H2("Prosesnya gimana sampai dapat 96?");
P("Setiap ide kami ukur dulu di laptop pakai `tools/bench.py` (6 instance public × 3 seed, rumus nilai resmi). Kalau nilainya naik, baru diupload sebagai graded.");
table(["Submit", "Yang diubah", "Nilai", "Yang kami pelajari"], [
  ["lokal 1-3 Des", "Coba baseline dari kit (56 dan 62) dan 5 metaheuristik", "77-79", "Ganti algoritma hampir tidak mengubah nilai"],
  ["#62, 4 Des", "Salp Swarm digabung SA", "75", "Di 1000 task kehabisan waktu, Q cuma 55-61"],
  ["#72, 4 Des", "Ditambah VNS yang mengecek ke evaluator", "83", "Evaluator bisa membetulkan kesalahan model"],
  ["#73, 4 Des", "Strategi dibedakan per jenis dataset", "85", "GoCJ dan SDSC tidak butuh Salp"],
  ["#94, 4 Des", "Mengukur panjang task asli lewat probe", "91", "Lompatan terbesar. Galat panjang turun dari ±24% ke ±1%"],
  ["#113, 4 Des", "Probe dibagi 2 tahap, Salp diganti satu SA panjang", "93", "Nilai E naik di budget kecil"],
  ["#256, 6 Des", "v8: jadwal awal hemat biaya, lewati task yang terlalu kecil untuk diukur, SA lebih cepat, Moore-Hodgson", "95", "Q sekitar 98"],
  ["**#323, 7 Des ★**", "v9: tahap B2 untuk memperbaiki keterlambatan, SA kedua yang lebih mementingkan deadline, rapikan antrean VM 1-core", "**96**", "K naik ke 80.9"],
], [1500, 4600, 700, 3378]);
P("#371 (SA + VNS + LNS Adaptif) juga dapat 96 (Q 98.4, E 96.3, K 80.3), tapi yang ditandai final #323 karena K-nya sedikit lebih tinggi.", { run: { size: 16, italics: true } });

/* ---- 3 */
H1("3. Urutan kerja solver (fungsi solve)");
table(["Tahap", "Yang dilakukan", "FE", "Baris"], [
  ["Persiapan", "Siapkan pengatur waktu, 3 versi tebakan panjang task (raw, calib, blend), dan Evaluator dengan cache", "0", "L1395-1397"],
  ["A, jadwal awal", "Untuk tiap versi tebakan, buat beberapa jadwal pakai heuristik. Dua terbaik per versi dikirim ke evaluator, jadi 3 × 2", "6", "L930-949, dipanggil L1402"],
  ["Pilih tebakan awal", "GoCJ dan SDSC pakai versi blend, SYN pakai versi yang menang di tahap A", "0", "L1403"],
  ["I, ukur panjang task", "Kirim 1 probe per task yang cukup besar untuk diukur, maksimal 40% budget. Kalau budget kecil, dibagi 2 tahap dan di tengahnya ada SA singkat", "≈ jumlah task", "L1181-1216, dipanggil L1404"],
  ["B, SA", "Coba 3 titik awal, ambil yang terbaik, lalu jalankan SA panjang. Ada putaran kedua yang lebih mementingkan deadline (bobot 1.25)", "≤ 4", "L1107-1178, dipanggil L1415"],
  ["B2, perbaiki telat", "Pindah atau tukar task di VM yang punya task telat, hanya diterima kalau membaik. Tidak makan FE kecuali 1 di akhir", "0-1", "L1232-1293, dipanggil L1418"],
  ["C, VNS", "Ulangi terus: buat 300 perubahan kecil, nilai di model kami, kirim 32 ke evaluator (24 terbaik + 8 acak), ambil yang lebih baik", "sisa", "L1305-1381, dipanggil L1422"],
  ["Rapikan akhir", "Jadwal terbaik dikirim sekali lagi dengan urutan antrean yang dirapikan", "1", "L1424-1425"],
  ["Selesai", "Kembalikan jadwal terbaik yang pernah dinilai evaluator", "0", "L1429-1431"],
], [1550, 5228, 800, 2600]);

H2("Contoh log saat solver jalan");
table(["Log", "Artinya"], [
  ["Tes #320, P-G-N, 600 task, budget 12.000 (kode sama dengan #323)", ""],
  ["`[A] versi=calib best=1.285 via cc_1.4 FE=6`", "Tahap A pas 6 FE. Jadwal terbaik dari heuristik hemat biaya."],
  ["`[I] tahap 1: 2 dasar, 600/600/600 task, FE=608`", "Budget besar, jadi semua task diukur sekaligus: 2 jadwal dasar + 600 probe."],
  ["`[B] Multi-start SA sampai t=0.64` lalu `best=1.109 FE=612`", "SA berhenti di 64% waktu supaya VNS kebagian waktu. SA cuma pakai 4 FE."],
  ["`[B2] SLA repair: 50/21712 ... FE=613`", "50 dari 21.712 percobaan diterima, lalu 1 FE untuk cek."],
  ["`[C] VNS: 5 perbaikan, 84 plateau, best=1.104`", "VNS menurunkan fitness dari 1.109 ke 1.104."],
  ["`selesai best=1.104 FE=3453/12000 t=1.00`", "Berhenti karena waktu habis, bukan FE. Q sekitar 98 (BKS 1.095)."],
  ["Lokal P-G-T, 300 task, budget 1.500", ""],
  ["`[I] tahap 1: 2 dasar, 135/300/300 task, FE=143`", "Budget kecil: tahap 1 cuma 135 task terbesar (10% × 1500 − 15)."],
  ["`[I-early] best=1.159 FE=146`", "Sudah ada jadwal bagus sebelum pengecekan E pertama di 150 FE."],
  ["`[I] tahap 2 ... FE=313`, `[B] best=1.08`, `[C] best=1.071`", "Sisa task diukur, lalu SA dan VNS menghabiskan 1.500 FE."],
], [4600, 5578]);

/* ---- 4 */
H1("4. Cari baris cepat");
table(["Topik", "Baris", "Keterangan singkat"], [
  ["Panggilan evaluator resmi", "L891, L1035", "Cuma 2 tempat: `eval_pairs` dan `run_probes`"],
  ["Siapa saja yang minta nilai", "L944, L1178, L1213, L1292, L1346, L1368, L1425", "Tahap A, B, I, B2, C, dan rapikan akhir"],
  ["Cache, supaya FE tidak dobel", "L861, L878-885", "Jadwal yang sama tidak dinilai dua kali"],
  ["Maksimal 256 jadwal per kirim", "L888", "Batas dari SDK"],
  ["FE habis di tengah jalan", "L892-894, L1036-1037, L1426-1427", "Errornya ditangkap, jadwal terbaik tetap dikembalikan"],
  ["Fitness sama persis", "L901", "Pilih yang keterlambatannya lebih kecil"],
  ["Jadwal yang dikembalikan", "L921-926, L1429", "Yang terbaik dari semua yang pernah dinilai"],
  ["Batas waktu", "L35-36, L75-90", "Berhenti di 78% waktu CPU atau 85% waktu nyata"],
  ["Koreksi tebakan panjang", "L30-31, L94-104", "Perkiraan disesuaikan, diulang 8 kali"],
  ["3 versi tebakan panjang", "L107-111", "raw, calib, blend"],
  ["Rumus fitness", "L208-229", "Makespan L216, biaya L217, beban L212-218, telat L222, penalti L224-229"],
  ["Hitung satu VM (1 core / 2 core)", "L176-187 / L188-206", "2 core: task masuk ke core yang lebih dulu kosong"],
  ["Toleransi telat 0.05 detik", "L32, L185", "Sama dengan judge"],
  ["Syarat RAM", "L126-127, L549, L600, L743, L960, L973", "Task hanya ditaruh di VM yang RAM-nya cukup"],
  ["Urut deadline (EDD)", "L144-148, L231-235", "Antrean tiap VM urut deadline"],
  ["Nomor antrean ringkas", "L246-257", "Supaya data yang dikirim lebih kecil"],
  ["Moore-Hodgson", "L262-288", "Kurangi jumlah task telat"],
  ["Atur urutan antrean", "L315-435", "VM 1 core pakai Moore-Hodgson, VM 2 core pilih dari beberapa urutan"],
  ["Rapikan antrean 1 core (v9)", "L290-313, L352-355", "Tukar dua task bersebelahan kalau membaik"],
  ["SA", "L443-649", "Pindah task 65%, tukar 2 task 35%"],
  ["Suhu SA dan aturan terima", "L506-508, L525, L578, L634", "Suhu turun pelan mengikuti waktu"],
  ["Task berat", "L515", "Daftar task terpanjang, `max(16, n//7)` buah"],
  ["Heuristik", "L737-762, L765-801, L804-828", "MCT, TOPSIS, hemat biaya"],
  ["Kumpulan jadwal awal", "L834-851", "4 heuristik + 7 varian hemat biaya"],
  ["Tahap A", "L930-949", "6 FE"],
  ["Pilih tebakan awal", "L1403", "blend untuk GoCJ dan SDSC"],
  ["Tahap I", "L1181-1216", "Ukur lalu hitung panjang"],
  ["Lewati task kecil", "L44, L1091-1104", "Perubahan di bawah 1.2 langkah pembulatan tidak terlihat"],
  ["Batas probe 40%", "L41, L1186", "Sisanya untuk mencari jadwal"],
  ["Probe 2 tahap", "L45-47, L1189-1193, L1207-1215", "Untuk budget kecil"],
  ["VM probe paling lama", "L40, L965-976", "Diberi task berat sampai ≥ 1.4× VM lain"],
  ["Posisi task yang diukur", "L987, L994-995", "1 core: paling belakang. 2 core: paling depan"],
  ["2 jadwal dasar", "L999-1014", "Supaya task pemberat juga bisa diukur"],
  ["Hitung panjang dari hasil probe", "L1049-1088", "Lalu digabung dengan tebakan awal"],
  ["Langkah pembulatan (ulp)", "L953-954", "0.001 untuk fitness 1 sampai 10"],
  ["Tahap B", "L1107-1178", "SA dari 3 titik awal"],
  ["SA kedua lebih mementingkan deadline", "L57, L1153-1159", "Bobot 1.25"],
  ["Kapan SA berhenti", "L50-51, L1385-1391", "Antara 64% dan 80% waktu"],
  ["Tahap B2", "L55, L1232-1293", "Perbaiki task telat"],
  ["Tahap C, VNS", "L1305-1381", "32 FE per putaran"],
  ["Jenis perubahan VNS", "L690-733", "Tukar task mirip 40%, dari VM paling lama 20%, acak 40%"],
  ["Angka 300 / 32 / 8", "L60-64, L1312, L1321-1342", "N_NEIGHBORS, BATCH, EXPLORE"],
  ["Gabung perbaikan, langkah seri", "L1353-1373, L1378-1380", "Merge dan plateau"],
  ["Log", "L70-71", "Ditulis ke stderr, karena stdout dipakai untuk komunikasi dengan judge"],
], [2500, 3200, 4478], 15);

/* ---- 5 */
H1("5. Angka-angka penting dan rumus");
table(["Konstanta", "Nilai", "Baris", "Kenapa"], [
  ["CPU_FRAC, WALL_FRAC", "0.78, 0.85", "L35-36", "Supaya selesai sebelum batas waktu resmi. Dua-duanya dicek karena waktu menunggu judge tidak terhitung di CPU"],
  ["PRIOR_SD", "0.30", "L39", "Perkiraan panjang task meleset sekitar 30%"],
  ["CRITICAL_MARGIN", "1.4", "L40", "VM probe dibuat 1.4× lebih lama dari VM lain supaya tetap paling lama walau tebakan meleset"],
  ["MAX_PROBE_SHARE", "0.40", "L41", "Probe maksimal 40% FE, sisanya untuk mencari jadwal"],
  ["SOLVE_PASSES", "3", "L42", "Perhitungan panjang diulang 3 kali supaya makin akurat"],
  ["PROBE_TIME_LIMIT", "0.42", "L43", "Probe berhenti di 42% waktu"],
  ["MIN_SIGNAL_ULP", "1.2", "L44", "Task yang pengaruhnya lebih kecil dari ini tidak terlihat setelah pembulatan"],
  ["EARLY_SHARE, EARLY_RESERVE, EARLY_SA_TIME", "0.10, 15, 0.08", "L45-47", "Atur probe tahap 1 dan SA singkat sebelum pengecekan E pertama (10% FE)"],
  ["MIN_END_B, MAX_END_B", "0.64, 0.80", "L50-51", "SA berhenti di antara 64% dan 80% waktu, sisanya untuk VNS"],
  ["COST_CAP_ALPHAS", "1.05 sampai 2.20", "L52", "7 target makespan untuk heuristik hemat biaya"],
  ["REPAIR_TIME, SLA_BOOSTS", "0.05, (1.0, 1.25)", "L55-57", "Waktu B2, dan bobot deadline di dua putaran SA"],
  ["N_NEIGHBORS, BATCH, EXPLORE", "300, 32, 8", "L60-64", "300 perubahan dinilai gratis, 32 dikirim ke evaluator, 8 di antaranya acak"],
  ["P_SIMILAR, P_CRITICAL, SIMILAR_RANGE", "0.40, 0.20, 3", "L62-65", "Porsi jenis perubahan VNS"],
  ["T0_rel, T1_rel", "0.015, 1e-5", "L443", "Suhu awal dan akhir SA, relatif ke fitness"],
], [2700, 1450, 900, 5128], 15);

box([
  "**Fitness** (L208-229) = 0.35·makespan/M_LB + 0.25·biaya/C_LB + 0.10·DI + 0.30·SLA + 3·penalti. M_LB dan C_LB = batas bawah teoretis, dipakai supaya angkanya sebanding. DI = selisih beban VM paling sibuk dan paling santai dibagi rata-rata. SLA = rata-rata lama telat / M_LB + porsi task telat. Penalti hanya kalau ada batas biaya atau deadline global yang dilanggar. Evaluator membulatkan hasilnya ke 4 angka penting.",
  "**Nilai** = 0.60·Q + 0.10·S + 0.15·E + 0.15·K. Q membandingkan median fitness dengan patokan (BKS 100, GA 80, heuristik 50, acak 10). S = 100 kalau variasi antar-run ≤ 0.5%. E = rata-rata Q saat FE terpakai 10%, 25%, 50%. K dari pelanggaran deadline dan penalti.",
]);

/* ---- 6 */
H1("6. Strategy card dan buktinya");
table(["Isi strategy card", "Bukti di kode"], [
  ["Heuristik EDD-MCT, TOPSIS, Max-Min, Min-Min, hemat biaya", "L753-762, L765, L804, dikumpulkan di L831-851"],
  ["Mengukur panjang task: satu VM dibuat paling lama, task yang diukur ditaruh di ujung antreannya, kenaikan fitness dipakai untuk menghitung panjang", "L965-996, L1017-1046, L1049-1088"],
  ["SA dari beberapa titik awal + atur urutan antrean + B2", "L1107-1178, L315, L1232"],
  ["VNS yang dicek ke evaluator", "L1305-1381"],
  ["Tahap A 6 FE di 3 versi tebakan", "L930-944"],
  ["Tahap I sekitar 1 FE per task, maksimal 40%, task terlalu kecil dilewati, 2 tahap di budget kecil", "L1185-1193, L41, L44"],
  ["SA hampir tidak makan FE, B2 maksimal 1 FE", "SA tidak memanggil evaluator, hasilnya dinilai di L1178. B2 di L1291-1292"],
  ["VNS 300 perubahan, 32 FE (24 + 8), +1 FE saat gabung, pakai cache", "L1312, L1321-1342, L1346, L1368, L878"],
  ["Batas waktu CPU 78%, waktu nyata 85%", "L35-36"],
  ["Hitung telat sama dengan judge, toleransi 0.05 detik", "L222, L32"],
  ["Antrean urut deadline, VM 1 core pakai Moore-Hodgson, VM 2 core pilih dari beberapa urutan", "L231-235, L262, L357-433"],
  ["Kalau fitness sama, pilih yang telatnya lebih kecil", "L901"],
  ["Batas biaya dan deadline global dihitung sebagai penalti", "L224-229, L496-499"],
  ["`cost_cap_build` cuma untuk jadwal awal", "L804-828, tidak membaca `cost_max`"],
  ["Syarat RAM selalu dicek", "L126, L549, L600, L699, L743, L960, L973, L1259"],
  ["Deklarasi AI: Claude membantu sebagian kode awal", "Lihat bagian 9"],
], [5600, 4578]);

H2("Hasil #323 per instance");
table(["Instance", "Task / budget", "Q", "E", "K", "Median", "FE dipakai"], [
  ["H-G1 GoCJ", "300 / 1.500", "99.0", "91.2", "98.5", "1.0153", "1.500"],
  ["H-G2 GoCJ", "600 / 12.000", "99.3", "99.3", "85.8", "1.0782", "± 3.600"],
  ["H-G3 GoCJ", "1000 / 20.000", "97.3", "97.6", "77.6", "1.0995", "± 3.950"],
  ["H-R1 SYN", "500 / 2.500", "98.6", "94.4", "70.5", "1.3974", "2.419-2.500"],
  ["H-R2 SYN", "800 / 16.000", "98.8", "98.6", "88.6", "0.9339", "± 4.550"],
  ["H-R3 SYN", "1000 / 5.000", "97.6", "91.8", "72.6", "1.4491", "2.534-3.840"],
  ["H-S1 SDSC", "300 / 6.000", "97.2", "97.1", "81.5", "1.4353", "3.083-3.824"],
  ["H-S2 SDSC", "600 / 3.000", "99.6", "98.6", "72.5", "1.4689", "± 2.250"],
  ["H-S3 SDSC", "1000 / 20.000", "98.2", "97.6", "80.2", "1.3956", "2.307-4.033"],
], [1500, 1600, 900, 900, 900, 1300, 3078], 15);
P("S = 100 di semua instance. Q rata di 97 sampai 99.6 karena panjang task hasil ukur hampir sama dengan aslinya. E paling rendah di H-G1 dan H-R3 karena budget-nya kecil: di H-G1 pengecekan 10% jatuh di FE ke-150, saat probe tahap 1 baru selesai. K paling rendah di H-R1, H-S2, H-R3, dataset heavy-tail, karena solver lebih mengejar makespan dan biaya daripada deadline. Di budget besar FE tidak habis karena waktunya yang habis duluan: tiap kirim jadwal ke judge makan waktu.", { run: { size: 17 } });

/* ---- 7 */
H1("7. Bank soal");
let qn = 0;
const QA = [];
const sec = (t) => QA.push([t]);
const q = (a, b, c) => QA.push([String(++qn), a, b, c]);

sec("Evaluator, FE, waktu");
q("Di mana evaluator resmi dipanggil?", "Cuma di dua tempat: L891 di `eval_pairs` (dipakai semua tahap) dan L1035 di `run_probes` (khusus probe).", "L891, L1035");
q("Berapa FE yang dipakai tiap tahap?", "A pakai 6, I sekitar jumlah task (maksimal 40%), B paling banyak 4, B2 paling banyak 1, C memakai sisanya, rapikan akhir 1. Contoh P-G-N: 6, 608, 612, 613, lalu 3453.", "L944, L1186, L1178, L1292, L1346, L1425");
q("Bagaimana supaya FE tidak terbuang untuk jadwal yang sama?", "Ada cache: kalau jadwal yang persis sama pernah dinilai, nilainya diambil dari cache tanpa FE. Jadwal kembar dalam satu kiriman juga cuma dinilai sekali.", "L861, L878-885, L1336");
q("Kalau FE habis di tengah jalan?", "Errornya ditangkap di tiga tempat, dan solver tetap mengembalikan jadwal terbaik yang sudah pernah dinilai.", "L892, L1036, L1426, L1429");
q("Jadwal apa yang dikembalikan?", "Yang fitness-nya paling kecil dari semua yang pernah dinilai evaluator, termasuk hasil probe kalau ternyata lebih bagus.", "L921-926");
q("Kenapa ada batas 78% CPU dan 85% waktu nyata?", "Supaya jadwal final pasti terkirim sebelum waktu resmi habis. Waktu menunggu judge tidak terhitung di CPU, jadi waktu nyata juga dicek.", "L35-36, L79-87");
q("Kenapa FE tidak habis di budget besar?", "Yang habis duluan waktunya. Tiap kali jadwal dikirim ke judge ada waktu yang terpakai, jadi di budget 12.000 cuma sekitar 3.500 FE yang sempat dipakai.", "L1310");
q("Kenapa nomor antrean (prio) dibuat kecil?", "Judge mengurutkan antrean berdasarkan prio, lalu id task. Kami cuma menaikkan nomor kalau urutan id-nya turun, jadi urutannya tetap sama tapi angkanya kecil. Data yang dikirim jadi lebih pendek dan lebih cepat.", "L246-257");
q("Bagaimana menjaga nilai E?", "Tahap A sudah memberi jadwal bagus di FE ke-6. Di budget kecil, probe dibagi dua dan ada SA singkat sebelum pengecekan 10%.", "L944, L1189-1193, L1207-1215");

sec("Mengukur panjang task (tahap I)");
q("Evaluator cuma kasih satu angka, bagaimana bisa mengukur panjang satu task?", "Kami buat satu VM 1 core jadi yang paling lama selesai. Lalu task yang mau diukur dipindah ke ujung antrean VM itu. Makespan naik sebesar waktu jalan task itu, jadi dari kenaikan fitness kami bisa menghitung panjangnya.", "L965-996, L1017, L1049");
q("Kenapa VM probe harus yang paling lama?", "Karena makespan ditentukan VM yang paling lama. Kalau task ditambahkan ke VM itu, makespan langsung naik dan perubahannya cukup besar untuk terlihat. Dibuat 1.4× lebih lama supaya tetap paling lama walau tebakan meleset.", "L40, L971");
q("Kenapa task yang diukur ditaruh di belakang (1 core) atau di depan (2 core)?", "Di VM 1 core, task paling belakang tidak menggeser task lain, jadi waktu selesai VM naik pas sebesar waktu task itu. Di VM 2 core, task di belakang belum tentu masuk ke core yang paling lama, makanya ditaruh paling depan.", "L987, L1065");
q("Dari selisih fitness, bagaimana panjangnya dihitung?", "Model kami mencoba dua tebakan panjang (0.5× dan 1.5× tebakan awal) dan melihat selisih fitness yang dihasilkan. Lalu ditarik garis lurus di antara dua titik itu untuk mencari panjang yang cocok dengan hasil evaluator (metode secant).", "L1067-1082");
q("Apa arti angka 0.41 dan 0.30?", "Hasil ukur digabung dengan tebakan awal, yang lebih bisa dipercaya diberi bobot lebih besar. 0.41 = perkiraan galat karena pembulatan (dari √(2/12) ≈ 0.41 langkah). 0.30 = perkiraan galat tebakan awal (±30%).", "L1083-1085");
q("Kenapa perhitungannya diulang 3 kali?", "Fitness jadwal dasar juga bergantung pada panjang task lain di VM probe. Setelah panjang task membaik, perhitungan diulang supaya makin akurat.", "L42, L1051-1058");
q("Kenapa task yang kecil dilewati?", "Kalau task terlalu kecil, perubahan fitness-nya lebih kecil dari langkah pembulatan (di bawah 1.2 langkah), jadi tidak terlihat. Mengukurnya cuma membuang FE.", "L1091-1104");
q("Kenapa ada 2 jadwal dasar?", "Task-task berat yang dipakai untuk memperlama VM probe tidak bisa diukur di jadwal itu. Jadwal dasar kedua memakai VM lain supaya task-task itu juga bisa diukur.", "L1004-1013");
q("Task yang butuh RAM besar?", "Task dikelompokkan menurut VM paling lambat yang RAM-nya cukup, lalu diukur di VM jenis itu.", "L957-962, L1002");
q("Kenapa probe dibagi 2 tahap?", "Di budget kecil, kalau semua task diukur dulu, pengecekan E di 10% FE datang sebelum ada jadwal bagus. Jadi tahap 1 cuma task terbesar, lalu SA singkat, baru tahap 2.", "L1189-1193, L1207-1215");
q("Seberapa akurat hasil ukurnya?", "Tes lokal: untuk GoCJ dan SYN galatnya sekitar 0.5-1% (tebakan awal ±24%). SDSC 3-7%, tapi task besarnya akurat. Hasil SA dengan panjang hasil ukur hampir sama dengan pakai panjang asli (P-G-N 1.108 lawan 1.104).", "L1205");
q("Kenapa tebakan awal GoCJ/SDSC beda dengan SYN?", "Koreksi panjang (calib) membantu dataset heavy-tail, tapi malah merugikan GoCJ. Versi blend paling aman, sedangkan SYN pakai versi yang menang di tahap A.", "L1403");

sec("SA (tahap B) dan perbaikan telat (B2)");
q("Perubahan apa saja yang dicoba SA?", "Pindah satu task ke VM lain (65%) atau tukar dua task (35%). Task yang dipindah dipilih acak, dari task berat, dari VM paling lama, atau dari VM yang punya task telat. VM tujuan selalu yang RAM-nya cukup.", "L527-563, L592-601");
q("Kapan SA menerima perubahan?", "Kalau hasilnya lebih baik, pasti diterima. Kalau lebih jelek, kadang tetap diterima dengan peluang exp(−selisih/suhu). Suhu turun pelan mengikuti waktu, jadi makin lama makin jarang menerima yang jelek.", "L506-508, L520-525, L578");
q("Kenapa SA bisa cepat?", "Satu perubahan cuma mengubah 2 VM, jadi hanya dua VM itu yang dihitung ulang. Kalau perubahannya ditolak, nilai lama dikembalikan.", "L565-576, L591");
q("Bagaimana SA dari beberapa titik awal?", "Ada 3 jadwal awal yang berbeda. Masing-masing di-SA sebentar (25% waktu), yang terbaik dilanjutkan dengan SA panjang. Lalu ada putaran kedua yang lebih mementingkan deadline. Dua hasilnya dinilai evaluator.", "L1135-1159");
q("Kenapa putaran kedua bobot deadline-nya 1.25?", "Supaya ada kandidat yang lebih patuh deadline. Evaluator yang menentukan mana yang lebih baik, dan kalau sama, dipilih yang telatnya lebih kecil. Tujuannya K naik tanpa menurunkan Q.", "L57, L1158, L901");
q("Kenapa kandidat juga dikirim dengan urutan EDD?", "Urutan antrean terbaik dihitung dari model kami yang masih bisa sedikit salah. Versi urut deadline jadi cadangan, evaluator yang memilih.", "L1173-1177");
q("Kapan SA berhenti?", "Solver menghitung waktu yang dibutuhkan VNS untuk memakai sisa FE, lalu SA berhenti sebelum itu. Batasnya antara 64% dan 80% waktu.", "L1385-1391");
q("Apa itu tahap B2?", "SA menghitung keterlambatan dengan antrean urut deadline, padahal yang dikirim pakai urutan Moore-Hodgson. B2 memindah atau menukar task di VM yang punya task telat, dihitung dengan urutan Moore-Hodgson, dan hanya menerima yang membaik. Tidak makan FE kecuali 1 di akhir.", "L1220-1293");

sec("VNS (tahap C)");
q("Apa yang terjadi di satu putaran VNS?", "Dibuat 300 perubahan kecil dan dinilai di model kami. 24 terbaik + 8 acak dikirim ke evaluator (32 FE). Kalau ada yang lebih baik, diambil. Kalau nilainya sama, tetap pindah.", "L1311-1380");
q("Jenis perubahan apa saja, dan di mana 'variable'-nya?", "Tukar dua task yang ukurannya mirip 40%, pindah task dari VM paling lama 20%, perubahan acak 40%. Jenisnya diacak tiap kali, jadi ada beberapa macam 'tetangga' yang dipakai.", "L703-709");
q("Kenapa menukar task yang ukurannya mirip?", "Di model kami dua task itu kelihatan hampir sama, tapi di evaluator bisa beda. Menukarnya memanfaatkan sisa kesalahan model.", "L690-701");
q("Kenapa ada 8 perubahan acak?", "Model kami bisa salah menilai. 8 perubahan acak memberi kesempatan ke perubahan yang dinilai jelek oleh model tapi ternyata bagus di evaluator.", "L1320-1326");
q("Apa itu merge dan plateau?", "Merge: beberapa perbaikan yang menyentuh VM berbeda digabung jadi satu, lalu dicek 1 FE. Plateau: karena fitness dibulatkan, banyak hasil yang nilainya sama. Langkah yang nilainya sama tetap diambil supaya pencarian tidak macet.", "L1353-1373, L1378-1380");

sec("Deadline, biaya, RAM");
q("Bagaimana deadline (SLA) ditangani?", "Keterlambatan masuk rumus fitness, sama dengan rumus judge. Antrean disusun urut deadline, VM 1 core diurut ulang pakai Moore-Hodgson. Ditambah putaran SA bobot 1.25, tahap B2, dan aturan pilih yang telatnya lebih kecil kalau seri.", "L222, L262, L315, L901");
q("Jelaskan Moore-Hodgson di kode.", "Task dijalankan urut deadline. Begitu ada yang telat, task yang paling lama jalannya dikeluarkan dari antrean. Task yang dikeluarkan ditaruh di belakang, urut dari yang paling pendek.", "L262-288");
q("Kenapa urutan di VM 1 core tidak mengubah makespan?", "Waktu selesai VM 1 core = jumlah waktu semua task-nya, apa pun urutannya. Biaya dan beban juga sama, jadi urutan cuma berpengaruh ke keterlambatan.", "L176-187, L292");
q("Urutan di VM 2 core?", "Di sini urutan bisa mengubah makespan. Jadi dicoba beberapa urutan (urut deadline, terpanjang dulu, dan varian Moore-Hodgson), lalu ditukar-tukar sedikit untuk dirapikan.", "L357-433");
q("Batas biaya dan deadline global?", "Kalau ada di soal, pelanggarannya dihitung sebagai penalti 3× di fitness. Instance public tidak punya, tapi kodenya sudah siap.", "L159-160, L224-229, L496-499");
q("Syarat RAM?", "Semua bagian (heuristik, SA, VNS, B2, probe) hanya memilih dari `eligible_vms(i)`, yaitu VM yang RAM-nya cukup. Saat menukar dua task, dicek dua arah.", "L126-127, L549, L600, L699");
q("Kalau instance tidak punya deadline?", "Deadline dianggap tak hingga dan bobot telat 0, jadi Moore-Hodgson dan B2 otomatis dilewati.", "L138-143, L154, L1235");

sec("Konsep dan hasil");
q("Beda model kami (surrogate) dan evaluator?", "Model kami gratis tapi pakai panjang task hasil tebakan atau ukur. Evaluator akurat tapi tiap kali dipakai menghabiskan 1 FE. Jadi pencarian dilakukan di model kami, evaluator untuk mengukur dan memastikan.", "L115, L855");
q("Kenapa tidak pakai `problem.surrogate` bawaan?", "Yang bawaan pakai perkiraan panjang dari soal. Kami perlu memasukkan panjang hasil ukur, mengatur urutan antrean sendiri, dan menghitung ulang cuma VM yang berubah.", "L162, L208");
q("Kenapa koreksi tebakan diulang 8 kali?", "Besarnya koreksi tergantung urutan task dari yang terkecil ke terbesar, padahal urutan aslinya belum diketahui. Jadi urutan ditebak, dikoreksi, ditebak lagi, sampai stabil.", "L94-104");
q("Jelaskan TOPSIS di kode.", "Untuk tiap task (urut deadline), tiap VM dinilai dari 4 hal: cepat selesai, biaya, telat, beban. Nilainya dinormalisasi dan diberi bobot 0.35/0.25/0.30/0.10, lalu dipilih VM yang paling dekat ke kondisi ideal.", "L765-801");
q("Instance terlemah dan kenapa?", "Q terendah H-S1 97.2. E terendah H-G1 91.2 karena budget cuma 1.500. K terendah H-R1 70.5 karena heavy-tail: solver lebih mengejar makespan dan biaya.", "Bagian 6");
q("Kenapa K (80.9) jauh di bawah Q (98.4)?", "Keterlambatan cuma 30% dari fitness, sedangkan K hanya melihat pelanggaran. Jadwal dengan fitness terbaik belum tentu yang paling patuh deadline. v9 menaikkan K lewat B2, SA bobot 1.25, dan rapikan antrean 1 core.", "L1232, L57, L290");
q("Arti CloudSim ✓ match?", "Jadwal kami dijalankan ulang di simulator CloudSim Plus dan hasilnya sama dengan evaluator, jadi cara kami menghitung jadwal sudah benar.", "Halaman #323");

const qrows = [];
QA.forEach((r) => {
  if (r.length === 1) {
    qrows.push(new TableRow({ cantSplit: true, children: [new TableCell({ columnSpan: 4, width: { size: W, type: WidthType.DXA }, borders: { top: thin, bottom: thin, left: thin, right: thin }, shading: { type: ShadingType.CLEAR, color: "auto", fill: "D9E2F3" }, margins: { top: 20, bottom: 20, left: 70, right: 70 }, children: [new Paragraph({ children: [new TextRun({ text: r[0], bold: true, color: NAVY, font: FONT, size: 16 })], spacing: { after: 0 } })] })] }));
  } else {
    const ws = [380, 2450, 5450, 1898];
    qrows.push(new TableRow({ cantSplit: true, children: r.map((t, i) => new TableCell({
      width: { size: ws[i], type: WidthType.DXA }, borders: { top: thin, bottom: thin, left: thin, right: thin },
      shading: { type: ShadingType.CLEAR, color: "auto", fill: i === 3 ? "EEF7EE" : "FFFFFF" }, margins: { top: 20, bottom: 20, left: 60, right: 60 },
      children: [new Paragraph({ children: runs(t, { size: 15, bold: i === 1 }), spacing: { after: 0 } })],
    })) }));
  }
});
body.push(new Table({ width: { size: W, type: WidthType.DXA }, columnWidths: [380, 2450, 5450, 1898], rows: [
  new TableRow({ tableHeader: true, children: ["#", "Pertanyaan", "Jawaban", "Bukti"].map((h, i) => new TableCell({ width: { size: [380, 2450, 5450, 1898][i], type: WidthType.DXA }, shading: { type: ShadingType.CLEAR, color: "auto", fill: NAVY }, margins: { top: 20, bottom: 20, left: 60, right: 60 }, children: [new Paragraph({ children: [new TextRun({ text: h, bold: true, color: "FFFFFF", font: FONT, size: 16 })], spacing: { after: 0 } })] })) }),
  ...qrows,
] }));
body.push(new Paragraph({ children: [], spacing: { after: 60 } }));

/* ---- 8 */
H1("8. Bedah kode");
P("Kiri: kode asli dengan nomor baris, baris kuning ditandai ①②. Kanan: penjelasan untuk baris itu. Tanda ⋮ berarti ada baris yang dilewati.", { run: { size: 16, italics: true } });

code("vm_stats: menghitung satu VM", [[172, 206]], {
  176: "VM 1 core: task jalan satu per satu, waktu selesai = jumlah waktu semua task.",
  182: "Kalau lewat deadline, lama telatnya dijumlahkan.",
  185: "Dihitung telat kalau lewat deadline lebih dari 0.05 detik.",
  187: "Hasil: waktu selesai, waktu sibuk, total telat, jumlah task telat, biaya.",
  194: "VM 2 core: task masuk ke core yang lebih dulu kosong.",
  206: "Waktu selesai VM = core yang paling lama.",
});
code("combine: rumus fitness", [[208, 229]], {
  210: "Makespan = VM yang paling lama selesai.",
  214: "Ketidakseimbangan beban antar-VM.",
  216: "Bobot 0.35 untuk makespan.",
  217: "Bobot 0.25 untuk biaya.",
  218: "Bobot 0.10 untuk ketidakseimbangan.",
  222: "Bobot 0.30 untuk keterlambatan.",
  225: "Penalti kalau ada batas deadline global atau biaya yang dilanggar.",
  229: "Penalti dikali 3.",
});
code("Antrean urut deadline dan nomor antrean", [[231, 235], [246, 257]], {
  233: "Task dimasukkan urut deadline, jadi antrean tiap VM ikut urut deadline.",
  253: "Nomor cuma naik kalau id task turun, karena judge memakai id untuk task yang nomornya sama.",
  255: "Hasilnya angka kecil, data yang dikirim lebih pendek.",
});
code("Moore-Hodgson untuk VM 1 core", [[262, 288]], {
  270: "Jalankan task urut deadline.",
  274: "Ada yang telat?",
  282: "Keluarkan task yang paling lama jalannya.",
  287: "Task yang dikeluarkan ditaruh di belakang, dari yang paling pendek.",
});
code("SA: suhu dan pilihan perubahan", [[506, 508], [515, 515], [519, 551]], {
  506: "Suhu awal 1.5% dari fitness awal, turun sampai sangat kecil.",
  515: "Daftar task berat (yang terpanjang).",
  520: "Tiap 256 langkah, cek waktu dan turunkan suhu.",
  525: "Suhu turun pelan mengikuti waktu yang sudah lewat.",
  528: "65% pindah task. Task-nya dipilih: 30% acak, 15% dari task berat,",
  534: "10% dari VM paling lama,",
  540: "10% dari VM yang punya task telat.",
  549: "VM tujuan hanya yang RAM-nya cukup.",
});
code("SA: hitung cepat dan aturan terima", [[565, 578], [587, 591]], {
  565: "Hanya VM asal dan VM tujuan yang dihitung ulang.",
  571: "Total biaya, telat, dan beban diperbarui dari selisihnya saja.",
  576: "Fitness setelah perubahan.",
  578: "Terima kalau lebih baik, atau kadang-kadang walau lebih jelek (tergantung suhu).",
  587: "Catat kalau ini yang terbaik.",
  591: "Kalau ditolak, kembalikan nilai lama.",
});
code("Jenis perubahan VNS", [[690, 709]], {
  693: "Cari pasangan task yang ukurannya berdekatan.",
  699: "Cek RAM dua arah sebelum ditukar.",
  705: "40%: tukar task berukuran mirip.",
  707: "20%: pindah task dari VM paling lama.",
  709: "40%: perubahan acak.",
});
code("Heuristik MCT", [[737, 762]], {
  744: "Kalau task ditaruh di VM j, kapan selesainya?",
  748: "Taruh di VM yang paling cepat menyelesaikannya.",
  754: "EDD-MCT: task diproses urut deadline.",
  758: "Max-Min: task terpanjang duluan.",
  762: "Min-Min: task terpendek duluan.",
});
code("eval_pairs: semua permintaan nilai lewat sini", [[871, 906]], {
  878: "Jadwal dijadikan kunci cache.",
  879: "Sudah pernah dinilai? Ambil dari cache, tidak makan FE.",
  881: "Jadwal kembar di kiriman yang sama cuma dikirim sekali.",
  888: "Maksimal 256 jadwal sekali kirim.",
  891: "Panggil evaluator resmi.",
  892: "FE habis: tandai dan berhenti.",
  896: "Jadwal yang tidak valid dianggap nilainya tak hingga.",
  901: "Simpan yang terbaik. Kalau seri, pilih yang telatnya lebih kecil.",
});
code("Tahap A: jadwal awal", [[930, 949]], {
  933: "Untuk tiap versi tebakan panjang (3 versi):",
  936: "ambil jadwal terbaik menurut model kami,",
  940: "ditambah yang terbaik dari jenis heuristik lain.",
  944: "Kirim ke evaluator: 3 × 2 = 6 FE.",
  947: "Versi pemenang dipakai sebagai tebakan awal untuk SYN.",
});
code("Menyiapkan jadwal untuk probe", [[953, 954], [965, 996]], {
  954: "Langkah pembulatan untuk 4 angka penting.",
  968: "Pilih VM probe dari kandidat.",
  971: "Berhenti kalau VM itu sudah 1.4× lebih lama dari VM lain.",
  973: "Kalau belum, tambahkan task besar ke VM itu.",
  987: "VM 2 core: task yang diukur paling depan. VM 1 core: paling belakang.",
  994: "Jadwal probe = jadwal dasar, cuma satu task yang dipindah.",
});
code("run_probes: mengirim probe", [[1026, 1046]], {
  1029: "Dikirim per 64 untuk 600 task ke atas, selain itu per 256.",
  1032: "Berhenti kalau FE habis atau sudah 42% waktu.",
  1035: "Panggil evaluator resmi untuk probe.",
  1041: "Nilai jadwal dasar sebagai patokan.",
  1043: "Simpan hasil tiap task.",
  1045: "Catat rata-rata waktu per FE, dipakai untuk menentukan kapan SA berhenti.",
});
code("solve_lengths: dari selisih fitness ke panjang task", [[1049, 1088]], {
  1051: "Diulang 3 kali.",
  1065: "Antrean VM probe setelah task dimasukkan.",
  1067: "Kalau panjang task = x, berapa selisih fitness menurut model?",
  1072: "Cukup hitung ulang VM asal dan VM probe.",
  1076: "Coba dua tebakan: 0.5× dan 1.5× tebakan awal.",
  1079: "Seberapa cepat selisihnya berubah.",
  1082: "Tarik garis lurus untuk dapat panjang yang cocok dengan hasil evaluator.",
  1083: "Seberapa besar galat karena pembulatan.",
  1084: "Seberapa besar galat tebakan awal (±30%).",
  1085: "Gabungkan keduanya, yang lebih bisa dipercaya bobotnya lebih besar.",
});
code("Memilih task yang layak diukur", [[1094, 1104]], {
  1098: "Mulai dari task yang paling besar.",
  1101: "Perkiraan seberapa besar task ini mengubah fitness.",
  1102: "Diukur hanya kalau perubahannya terlihat (≥ 1.2 langkah pembulatan).",
});
code("Tahap B: SA lalu dinilai", [[1135, 1159], [1166, 1178]], {
  1137: "25% waktu untuk mencoba semua titik awal.",
  1144: "SA singkat di tiap titik awal.",
  1146: "Pilih yang terbaik.",
  1156: "SA panjang (bobot deadline 1.0).",
  1158: "Lanjut lagi dengan bobot deadline 1.25.",
  1169: "Atur urutan antrean terbaik.",
  1174: "Kirim juga versi urut deadline sebagai cadangan.",
  1178: "Dinilai evaluator, paling banyak 4 FE.",
});
code("Tahap I: identify", [[1184, 1216]], {
  1186: "Probe maksimal 40% FE.",
  1189: "Jumlah task di tahap 1 = 10% budget − 15.",
  1193: "Kalau task-nya lebih banyak, dibagi dua tahap.",
  1200: "Jadwal dasar dibuat dari EDD-MCT.",
  1205: "Model baru dengan panjang hasil ukur.",
  1207: "Kalau masih ada tahap 2:",
  1213: "nilai jadwal awal terbaik (1 FE),",
  1214: "lalu SA singkat sebelum pengecekan E 10%.",
});
code("Tahap B2: perbaiki task telat", [[1235, 1241], [1246, 1258], [1278, 1293]], {
  1235: "Dilewati kalau soal tidak punya deadline.",
  1240: "Hitung tiap VM dengan urutan Moore-Hodgson.",
  1250: "Fokus ke VM yang punya task telat.",
  1253: "60% pindah task, 40% tukar.",
  1278: "Hitung ulang 2 VM yang berubah.",
  1283: "Hanya terima kalau lebih baik.",
  1292: "Kalau membaik, kirim ke evaluator (1 FE).",
});
code("Tahap C: VNS", [[1310, 1318], [1328, 1330], [1346, 1381]], {
  1310: "Jalan terus selama waktu dan FE masih ada.",
  1312: "Buat 300 perubahan kecil, nilai di model kami,",
  1318: "urutkan dari yang terbaik.",
  1329: "Ambil 24 terbaik + 8 acak = 32.",
  1346: "Kirim 32 jadwal ke evaluator.",
  1351: "Ada yang lebih baik dari sekarang?",
  1360: "Gabungkan perbaikan yang menyentuh VM berbeda.",
  1368: "Nilai hasil gabungan (1 FE).",
  1375: "Kalau gabungan tidak lebih baik, ambil satu perbaikan terbaik.",
  1378: "Kalau nilainya sama, tetap pindah supaya tidak macet.",
});
code("Kapan SA berhenti, dan fungsi solve", [[1385, 1391], [1394, 1431]], {
  1389: "Waktu yang dibutuhkan VNS = sisa FE × waktu per FE, ditambah 5%.",
  1391: "SA berhenti antara 64% dan 80% waktu.",
  1396: "Buat 3 versi tebakan panjang.",
  1402: "Tahap A.",
  1403: "Tebakan awal: blend untuk GoCJ dan SDSC.",
  1404: "Tahap I.",
  1412: "Sisakan 5% waktu untuk B2.",
  1415: "Tahap B.",
  1418: "Tahap B2.",
  1422: "Tahap C.",
  1425: "Rapikan antrean jadwal terbaik, kirim 1 FE.",
  1429: "Ambil jadwal terbaik.",
});

/* ---- 9 */
H1("9. Pertanyaan jebakan");
table(["Pertanyaan", "Jawaban yang aman"], [
  ["cost_cap_build itu cara menangani batas biaya?", "Bukan. Itu cuma heuristik jadwal awal yang memilih VM murah. Batas biaya resmi ditangani lewat penalti di L224-229 dan L496-499."],
  ["Max-Min kalian sama dengan Max-Min klasik?", "Versi sederhana: MCT dengan task terpanjang diproses duluan (L757-758). Max-Min klasik menghitung ulang semua task tiap putaran."],
  ["Di mana 'variable'-nya VNS?", "Ada tiga jenis perubahan yang dipilih acak tiap kali (L703-709). Gantinya acak, tidak berurutan."],
  ["SA memakai evaluator?", "Tidak. SA jalan di model kami, evaluator hanya menilai hasil akhirnya (L1178)."],
  ["prio itu deadline?", "Bukan. prio cuma nomor urut antrean (L246-257), dibuat dari urutan deadline atau Moore-Hodgson."],
  ["Kenapa tidak pakai numpy?", "Hitungannya kecil-kecil dan cuma 2 VM per langkah, library bawaan sudah cukup cepat."],
  ["Probe itu curang?", "Tidak. Probe cuma memakai evaluate() resmi, dan setiap probe jadwal yang sah dan dibayar 1 FE."],
  ["Hasilnya selalu sama tiap run?", "Hampir. Angka acak dari judge, tapi lama SA dan VNS bergantung waktu, jadi bisa beda sedikit. S tetap 100 karena variasinya < 0.5%."],
  ["Deklarasi AI?", "Sesuai strategy card: Claude membantu menulis sebagian kode awal. Semua versi kami uji dengan bench dan kami pahami. Jangan menambah klaim di luar itu."],
], [3000, 7178]);

/* ===================================================================== DOC */
const doc = new Document({
  creator: "Kelompok B-5", title: "Cheatsheet ujian lisan SOKA #323",
  styles: {
    default: { document: { run: { font: FONT, size: BASE } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 26, bold: true, color: NAVY }, paragraph: { spacing: { before: 200, after: 80 }, keepNext: true, outlineLevel: 0, border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: NAVY, space: 2 } } } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 21, bold: true, color: BLUE }, paragraph: { spacing: { before: 120, after: 50 }, keepNext: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true, run: { font: FONT, size: 18, bold: true, color: "333333" }, paragraph: { spacing: { before: 100, after: 30 }, keepNext: true, outlineLevel: 2 } },
    ],
  },
  numbering: { config: [{ reference: "bul", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT, style: { paragraph: { indent: { left: 300, hanging: 200 } } } }] }] },
  sections: [{
    properties: { page: { size: { width: 11906, height: 16838 }, margin: { top: 720, bottom: 720, left: 864, right: 864, header: 360, footer: 360 } } },
    headers: { default: new Header({ children: [new Paragraph({ alignment: AlignmentType.RIGHT, children: [new TextRun({ text: "B-5 · #323 ★ · final/solver_v9.py (1435 baris)", size: 14, color: "808080", font: FONT })] })] }) },
    footers: { default: new Footer({ children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ children: [PageNumber.CURRENT, " / ", PageNumber.TOTAL_PAGES], size: 14, color: "808080", font: FONT })] })] }) },
    children: body,
  }],
});
Packer.toBuffer(doc).then((b) => { fs.writeFileSync(OUT, b); console.log("OK", qn, "soal", b.length); });
