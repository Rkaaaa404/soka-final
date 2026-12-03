"""Gabungkan shared/core.py + <folder>/algo.py menjadi <folder>/solver.py (SATU berkas, siap upload).

    python tools/build.py                        # semua algo.py di bawah anggota/ (rekursif)
    python tools/build.py rayka/salp binar/ide1  # sebagian (path relatif terhadap anggota/)

Baris yang mengandung "BUILD:STRIP" (mis. `from core import *`) dibuang. Edit algo.py / core.py, JANGAN
edit solver.py langsung (akan tertimpa).
"""
import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(name: str) -> Path:
    algo = ROOT / "anggota" / name / "algo.py"
    name = name.replace("\\", "/")
    core = (ROOT / "shared" / "core.py").read_text(encoding="utf-8")
    src = algo.read_text(encoding="utf-8")
    body = "\n".join(l for l in src.splitlines() if "BUILD:STRIP" not in l)
    # docstring algo jadi docstring modul
    out = (body.strip() + "\n").split('"""', 2)
    doc = f'"""{out[1]}"""\n' if src.lstrip().startswith('"""') else ""
    rest = out[2] if doc else body
    text = (doc + "# Berkas ini DIBANGKITKAN oleh tools/build.py dari shared/core.py + anggota/"
            f"{name}/algo.py. Jangan edit langsung.\n" + core + "\n\n# ===== ALGORITMA =====\n"
            + rest.strip() + '\n\n\nif __name__ == "__main__":\n    run(SOLVE)\n')
    dst = algo.parent / "solver.py"
    dst.write_text(text, encoding="utf-8")
    py_compile.compile(str(dst), doraise=True)
    return dst


def main():
    base = ROOT / "anggota"
    names = sys.argv[1:] or sorted(p.parent.relative_to(base).as_posix() for p in base.glob("**/algo.py"))
    for n in names:
        print("built", build(n).relative_to(ROOT))


if __name__ == "__main__":
    main()
