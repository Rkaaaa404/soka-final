"""Leaderboard internal kelompok dari results/*.json (hasil tools/bench.py).

    python tools/leaderboard.py            # urut nilai
    python tools/leaderboard.py --detail   # tambah Q per instance

Hanya hasil yang dijalankan dengan set instance & seed lengkap (6 x 3) yang layak dibandingkan.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--detail", action="store_true")
    a = ap.parse_args()
    rows = []
    for f in sorted((ROOT / "results").glob("*.json")):
        d = json.loads(f.read_text())
        n_inst = len(d["per_instance"])
        rows.append((d["final"]["nilai"], d, n_inst))
    rows.sort(key=lambda r: (-(r[2] == 6), -r[0]))
    print(f"{'#':>2} {'label':28} {'nilai':>5} {'Q':>5} {'S':>5} {'E':>5} {'K':>5}  inst×seed  waktu")
    for k, (nilai, d, n_inst) in enumerate(rows, 1):
        fin = d["final"]
        full = "" if n_inst == 6 and len(d["seeds"]) >= 3 else "  (parsial)"
        print(f"{k:>2} {d['label'][:28]:28} {nilai:>5} {fin['Q']:5.1f} {fin['S']:5.1f} {fin['E']:5.1f} {fin['K']:5.1f}"
              f"  {n_inst}×{len(d['seeds'])}       {d['time']}{full}")
        if a.detail:
            print("     " + "  ".join(f"{p['instance']}:Q{p['Q']:.0f}/K{p['K']:.0f}" for p in d["per_instance"]))


if __name__ == "__main__":
    main()
