"""Kiem tra file char-v2, world-v2 va rplab-lore-1 bang chinh bo nap cua RP Lab.

Chay tu bat ky dau trong repo:
    python .agents/skills/rplab-v4-creator/scripts/validate.py <file.json> [file2.json ...]
    python .agents/skills/rplab-v4-creator/scripts/validate.py lorebook.json --world world.json

--world: doi chieu id trong lorebook (about char:/loc:, known_by) voi mot world-v2.
Thoat voi ma 1 neu co LOI. CANH BAO khong chan, nhung nen sua.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from rplab.epistemic import lorebook  # noqa: E402
from rplab.schemas import verify  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--world", help="world-v2 để đối chiếu id cho lorebook")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    world = json.loads(Path(args.world).read_text(encoding="utf-8-sig")) if args.world else None
    bad = 0
    for f in args.files:
        errors: list[str] = []
        warnings: list[str] = []
        try:
            obj = json.loads(Path(f).read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Không đọc được JSON: {exc}")
            obj = {}
        fmt = obj.get("format") if isinstance(obj, dict) else None
        if not errors:
            if fmt == "char-v2":
                rep = verify.verify_char(obj)
                errors, warnings = rep["errors"], rep["warnings"]
            elif fmt == "world-v2":
                rep = verify.verify_world(obj)
                errors, warnings = rep["errors"], rep["warnings"]
            elif fmt == lorebook.FORMAT:
                rep = verify.verify_lorebook(obj, world)
                errors, warnings = rep["errors"], rep["warnings"]
            else:
                errors.append(f"format không hỗ trợ: {fmt!r} (cần char-v2, world-v2 hoặc {lorebook.FORMAT})")
        status = "LỖI" if errors else "OK"
        print(f"[{status}] {f} ({fmt})")
        for e in errors:
            print(f"  LỖI: {e}")
        for x in warnings:
            print(f"  cảnh báo: {x}")
        bad += bool(errors)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
