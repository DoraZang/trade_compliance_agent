"""Check OCR coverage: for each gold value, does it appear in the cached page text?

No API calls. Uses the same checks as score_extraction.py's "not in page text" hint,
so it measures how much of the gold the model can possibly get right.

Run from the repo root (after the PDFs have been read once, so the cache exists):
    python scripts/check_ocr_coverage.py
    python scripts/check_ocr_coverage.py --json results_ocr_v2.json --baseline results_ocr_v1.json
"""

import argparse
import json
import sys
from pathlib import Path

from score_extraction import (
    FIELDS,
    IN_TOLERANCE,
    MM_TOLERANCE,
    WEIGHT_TOLERANCE,
    alnum,
    contains_any,
    has_number,
    load_json,
    load_page_text,
    norm,
)
from trade_compliance_agent.config import REPO_ROOT
from trade_compliance_agent.pdf_text import cache_path_for


def gold_checks(doc: dict, meta: dict) -> list[tuple[str, str, callable]]:
    """(field, label, predicate(page)) for every gold value of one document."""
    checks = [
        ("manufacturer", "manufacturer", lambda p: p.has_keywords(meta["manufacturer_keywords"])),
        ("product_name", "product_name", lambda p: norm(doc["product_name"]) in norm(p.text)),
        ("model_code", "model_code", lambda p: alnum(doc["model_code"]) in alnum(p.text)),
        ("product_type", "product_type", lambda p: p.has_keywords(doc["product_type_keywords"])),
    ]
    w = doc["weight"]
    if w["status"] == "found":
        checks.append(("weight", "weight", lambda p: has_number(p.numbers, w["lb"], WEIGHT_TOLERANCE)
                       and has_number(p.numbers, w["kg"], WEIGHT_TOLERANCE)))
    for m in doc["materials"]:
        groups = [m["material_keywords"]] if m["status"] == "found" else m["candidate_keywords"]
        checks.append(("materials", m["component_keywords"][0],
                       lambda p, g=groups: all(contains_any(p.text, k) for k in g)))
    for d in doc["dimensions"]:
        checks.append(("dimensions", d["name"],
                       lambda p, d=d: has_number(p.numbers, d["in"], IN_TOLERANCE)
                       and has_number(p.numbers, d["mm"], MM_TOLERANCE)))
    return checks


def pipeline_version(source_file: str) -> int | None:
    pdf = REPO_ROOT / source_file
    if not pdf.is_file() or not cache_path_for(pdf).is_file():
        return None
    return load_json(cache_path_for(pdf)).get("ocr_pipeline_version", 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check which gold values appear in the cached page text.")
    parser.add_argument("--gold", type=Path, default=REPO_ROOT / "data" / "gold" / "extraction_gold.json")
    parser.add_argument("--json", type=Path, help="Write per-item results to this file")
    parser.add_argument("--baseline", type=Path, help="Earlier --json file; list items found there but not now")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    gold = load_json(args.gold)
    meta = gold["_meta"]
    results = []
    for doc in gold["documents"]:
        page = load_page_text(doc["source_file"])
        entry = {"source_file": doc["source_file"], "ocr_pipeline_version": pipeline_version(doc["source_file"]),
                 "items": []}
        if page is None:
            print(f"WARNING: no cached page text for {doc['source_file']}; read the PDF first", file=sys.stderr)
        for field, label, pred in gold_checks(doc, meta):
            entry["items"].append({"field": field, "label": label, "found": bool(page and pred(page))})
        results.append(entry)

    # Report
    versions = sorted({str(r["ocr_pipeline_version"]) for r in results})
    print(f"OCR coverage of gold values (cache pipeline version: {', '.join(versions)})\n")
    print(f"  {'field':<14}{'in text':>9}{'total':>7}")
    all_found = all_total = 0
    for f in FIELDS:
        items = [i for r in results for i in r["items"] if i["field"] == f]
        found = sum(i["found"] for i in items)
        all_found += found
        all_total += len(items)
        print(f"  {f:<14}{found:>9}{len(items):>7}")
    print(f"  {'ALL':<14}{all_found:>9}{all_total:>7}\n")

    print("Not in page text:")
    for r in results:
        for i in r["items"]:
            if not i["found"]:
                print(f"  - {Path(r['source_file']).name}: {i['field']} {i['label']}")

    if args.baseline:
        before = {(r["source_file"], i["field"], i["label"]): i["found"]
                  for r in load_json(args.baseline)["documents"] for i in r["items"]}
        now = {(r["source_file"], i["field"], i["label"]): i["found"] for r in results for i in r["items"]}
        lost = [k for k, was in before.items() if was and not now.get(k, False)]
        gained = [k for k, is_ in now.items() if is_ and not before.get(k, False)]
        print(f"\nCompared with {args.baseline.name}: gained {len(gained)}, lost {len(lost)}")
        for k in lost:
            print(f"  LOST: {Path(k[0]).name}: {k[1]} {k[2]}")
        for k in gained:
            print(f"  gained: {Path(k[0]).name}: {k[1]} {k[2]}")

    if args.json:
        payload = {"gold": args.gold.resolve().relative_to(REPO_ROOT).as_posix(), "documents": results}
        args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
