"""Score extraction outputs against the hand-labelled gold file.

Compares every outputs/<name>.json (a ProductRecord) with the matching document in
data/gold/extraction_gold.json, following the rules in the gold file's "_meta".

Run from the repo root:
    python scripts/score_extraction.py
    python scripts/score_extraction.py --outputs outputs --gold data/gold/extraction_gold.json --json results.json

Verdicts per scored item: correct / wrong / missing.
- Scalar fields (manufacturer, product_name, model_code, product_type, weight): one item each.
- materials, dimensions: one item per gold entry (extra output entries are not penalised).
- missing = the output says not_stated (or has nothing) where the gold has a value.
- A status mismatch is wrong: gold found vs output ambiguous ("over-hedged"),
  gold ambiguous vs output found ("missed gap"), unless the gold's accept_also allows it.

Every wrong/missing item is also checked against the cached page text the model saw
(data/cache/pdf_text/). If the expected value isn't in that text, the item is marked
"[not in page text: input/OCR]": the miss happened before the model.

'Ib' written for 'lb' in the weight value is counted separately as a formatting issue;
it does not make the weight wrong.
"""

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from trade_compliance_agent.config import REPO_ROOT
from trade_compliance_agent.pdf_text import cache_path_for

FIELDS = ["manufacturer", "product_name", "model_code", "product_type", "weight", "materials", "dimensions"]
VERDICTS = ["correct", "wrong", "missing"]

IN_TOLERANCE = 0.01   # inches
MM_TOLERANCE = 0.5    # millimetres
WEIGHT_TOLERANCE = 0.5

NOT_IN_TEXT_HINT = "[not in page text: input/OCR]"


# ---------------------------------------------------------------------------
# Text and number helpers
# ---------------------------------------------------------------------------

_DASHES = re.compile(r"[\-‐-―_]")


def norm(text: str) -> str:
    """Lowercase, dashes/underscores → space, collapse spaces, aluminium → aluminum."""
    text = _DASHES.sub(" ", text.lower()).replace("aluminium", "aluminum")
    return " ".join(text.split())


def alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def contains_any(text: str, keywords: list[str]) -> bool:
    n = norm(text)
    return any(norm(k) in n for k in keywords)


_UNICODE_FRACTIONS = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅛": 0.125, "⅜": 0.375, "⅝": 0.625, "⅞": 0.875}
_NUMBER_RE = re.compile(
    r"(?P<mw>\d+)[\s-]+(?P<mn>\d+)/(?P<md>\d+)"          # 66 7/8, 74-3/4
    r"|(?P<uw>\d+)?\s*(?P<uf>[½¼¾⅛⅜⅝⅞])"                  # 66⅞, ½
    r"|(?P<fn>\d+)/(?P<fd>\d+)"                           # 7/8
    r"|(?P<dec>\d+(?:\.\d+)?)"                            # 72, 17.5
)
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")


def parse_numbers(text: str) -> list[float]:
    """All numbers in a string: decimals, mixed fractions, unicode fractions, 1,829."""
    text = _THOUSANDS_RE.sub("", text)
    numbers = []
    for m in _NUMBER_RE.finditer(text):
        if m["mw"]:
            numbers.append(int(m["mw"]) + int(m["mn"]) / int(m["md"]))
        elif m["uf"]:
            numbers.append(int(m["uw"] or 0) + _UNICODE_FRACTIONS[m["uf"]])
        elif m["fn"]:
            numbers.append(int(m["fn"]) / int(m["fd"]))
        else:
            numbers.append(float(m["dec"]))
    return numbers


def has_number(numbers: list[float], target: float, tolerance: float) -> bool:
    return any(abs(n - target) <= tolerance for n in numbers)


_LB_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:lbs?|ibs?|pounds?)\b", re.IGNORECASE)
_KG_RE = re.compile(r"(\d+(?:\.\d+)?)\s*kgs?\b", re.IGNORECASE)
_IB_RE = re.compile(r"\d\s*Ibs?\b")   # capital I: OCR misreading of 'lb'


def parse_weight(text: str) -> tuple[float | None, float | None]:
    text = _THOUSANDS_RE.sub("", text)
    lb, kg = _LB_RE.search(text), _KG_RE.search(text)
    return (float(lb[1]) if lb else None, float(kg[1]) if kg else None)


# ---------------------------------------------------------------------------
# Output-field helpers
# ---------------------------------------------------------------------------

def status_of(f: dict | None) -> str:
    return (f or {}).get("status", "not_stated")


def describe(f: dict | None, limit: int = 70) -> str:
    st = status_of(f)
    if st == "found":
        text = repr(f["value"])
    elif st == "ambiguous":
        text = "ambiguous: " + " | ".join(f.get("candidates", []))
    else:
        text = "not_stated"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def status_note(gold_status: str, out_status: str) -> str:
    if gold_status == "found" and out_status == "ambiguous":
        return "over-hedged: output ambiguous, gold found"
    if gold_status == "ambiguous" and out_status == "found":
        return "missed gap: output found, gold ambiguous"
    return ""


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

@dataclass
class Item:
    field: str
    label: str
    verdict: str            # correct | wrong | missing
    expected: str
    got: str
    note: str = ""
    not_in_page_text: bool | None = None   # None = not checked (correct, or no cached text)


@dataclass
class DocResult:
    source_file: str
    has_output: bool
    ib_issue: bool = False
    items: list[Item] = field(default_factory=list)

    def counts(self, field_name: str) -> dict[str, int]:
        c = dict.fromkeys(VERDICTS, 0)
        for item in self.items:
            if item.field == field_name:
                c[item.verdict] += 1
        return c


# ---------------------------------------------------------------------------
# Page text (what the model saw)
# ---------------------------------------------------------------------------

@dataclass
class PageText:
    text: str
    numbers: list[float]

    def has_keywords(self, keywords: list[str]) -> bool:
        return contains_any(self.text, keywords)


def load_page_text(source_file: str) -> PageText | None:
    pdf = REPO_ROOT / source_file
    if not pdf.is_file():
        return None
    cache = cache_path_for(pdf)
    if not cache.is_file():
        return None
    data = json.loads(cache.read_text(encoding="utf-8-sig"))
    text = "\n".join(p["text"] for p in data["pages"])
    return PageText(text=text, numbers=parse_numbers(text))


# ---------------------------------------------------------------------------
# Scoring: scalar fields
# ---------------------------------------------------------------------------

def score_scalar(field_name: str, expected: str, out_field: dict | None, matches, gold_status: str = "found") -> Item:
    st = status_of(out_field)
    got = describe(out_field)
    if st == "not_stated":
        return Item(field_name, field_name, "missing", expected, got)
    if st == "found" and matches(out_field["value"]):
        return Item(field_name, field_name, "correct", expected, got)
    return Item(field_name, field_name, "wrong", expected, got, note=status_note(gold_status, st))


def score_weight(gold_weight: dict, out_field: dict | None) -> Item:
    st = status_of(out_field)
    got = describe(out_field)
    if gold_weight["status"] == "not_stated":
        verdict = "correct" if st == "not_stated" else "wrong"
        note = "" if verdict == "correct" else "sheet states no weight"
        return Item("weight", "weight", verdict, "not_stated", got, note=note)

    lb, kg = gold_weight["lb"], gold_weight["kg"]

    def matches(value: str) -> bool:
        out_lb, out_kg = parse_weight(value)
        return (out_lb is not None and abs(out_lb - lb) <= WEIGHT_TOLERANCE
                and out_kg is not None and abs(out_kg - kg) <= WEIGHT_TOLERANCE)

    return score_scalar("weight", f"{lb:g} lb / {kg:g} kg", out_field, matches)


# ---------------------------------------------------------------------------
# Scoring: materials
# ---------------------------------------------------------------------------

def _material_spec_matches(spec: dict, out_material: dict) -> bool:
    st = status_of(out_material)
    if spec["status"] == "found":
        return st == "found" and contains_any(out_material["value"], spec["material_keywords"])
    if spec["status"] == "ambiguous":
        candidates = out_material.get("candidates", [])
        return st == "ambiguous" and all(
            any(contains_any(c, group) for c in candidates) for group in spec["candidate_keywords"]
        )
    raise ValueError(f"Unsupported gold material status: {spec['status']!r}")


def material_ok(gold_item: dict, out_material: dict) -> bool:
    specs = [gold_item] + ([gold_item["accept_also"]] if "accept_also" in gold_item else [])
    return any(_material_spec_matches(s, out_material) for s in specs)


def describe_material_spec(spec: dict) -> str:
    if spec["status"] == "found":
        return "found: " + "|".join(spec["material_keywords"])
    return "ambiguous: " + " + ".join("[" + "|".join(g) + "]" for g in spec["candidate_keywords"])


def score_material(gold_item: dict, out_materials: list[dict]) -> Item:
    label = gold_item["component_keywords"][0]
    expected = describe_material_spec(gold_item)
    if "accept_also" in gold_item:
        expected += " (or " + describe_material_spec(gold_item["accept_also"]) + ")"

    def got_of(m: dict) -> str:
        return f"{m['component']}: {describe(m['material'])}"

    matching = [m for m in out_materials if contains_any(m["component"], gold_item["component_keywords"])]
    for m in matching:
        if material_ok(gold_item, m["material"]):
            return Item("materials", label, "correct", expected, got_of(m))

    stated = [m for m in matching if status_of(m["material"]) != "not_stated"]
    if stated:
        m = stated[0]
        note = status_note(gold_item["status"], status_of(m["material"]))
        return Item("materials", label, "wrong", expected, got_of(m), note=note)

    # Fallback: component named differently (e.g. "overall construction") but right material.
    for m in out_materials:
        if material_ok(gold_item, m["material"]):
            return Item("materials", label, "correct", expected, got_of(m),
                        note=f"matched by material; component named {m['component']!r}")

    got = got_of(matching[0]) if matching else "(no matching component)"
    return Item("materials", label, "missing", expected, got)


# ---------------------------------------------------------------------------
# Scoring: dimensions
# ---------------------------------------------------------------------------

def _dim_numbers_match(gold_dim: dict, out_dim: dict) -> bool:
    numbers = parse_numbers(out_dim["value"])
    return has_number(numbers, gold_dim["in"], IN_TOLERANCE) and has_number(numbers, gold_dim["mm"], MM_TOLERANCE)


def score_dimensions(gold_dims: list[dict], out_dims: list[dict]) -> list[Item]:
    used: set[int] = set()
    results: list[Item | None] = [None] * len(gold_dims)

    def expected_of(g: dict) -> str:
        return f"{g['in']:g} in / {g['mm']:g} mm"

    def got_of(d: dict) -> str:
        return f"{d['name']}: {d['value']!r}"

    # Pass 1: numeric matches claim their output dimension first.
    for gi, g in enumerate(gold_dims):
        for oi, d in enumerate(out_dims):
            if oi not in used and _dim_numbers_match(g, d):
                used.add(oi)
                results[gi] = Item("dimensions", g["name"], "correct", expected_of(g), got_of(d))
                break

    # Pass 2: no numeric match → a same-named output dimension means wrong, else missing.
    for gi, g in enumerate(gold_dims):
        if results[gi] is not None:
            continue
        name_tokens = set(norm(g["name"]).split()) - {"total"}
        for oi, d in enumerate(out_dims):
            if oi not in used and name_tokens <= set(norm(d["name"]).split()):
                used.add(oi)
                results[gi] = Item("dimensions", g["name"], "wrong", expected_of(g), got_of(d))
                break
        else:
            results[gi] = Item("dimensions", g["name"], "missing", expected_of(g), "(no matching dimension)")

    return results  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Page-text check for wrong/missing items
# ---------------------------------------------------------------------------

def expected_in_page_text(item: Item, gold: dict, meta: dict, page: PageText) -> bool:
    f = item.field
    if f == "manufacturer":
        return page.has_keywords(meta["manufacturer_keywords"])
    if f == "product_name":
        return norm(gold["product_name"]) in norm(page.text)
    if f == "model_code":
        return alnum(gold["model_code"]) in alnum(page.text)
    if f == "product_type":
        return page.has_keywords(gold["product_type_keywords"])
    if f == "weight":
        w = gold["weight"]
        if w["status"] != "found":
            return True
        return has_number(page.numbers, w["lb"], WEIGHT_TOLERANCE) and has_number(page.numbers, w["kg"], WEIGHT_TOLERANCE)
    if f == "materials":
        spec = next(m for m in gold["materials"] if m["component_keywords"][0] == item.label)
        if spec["status"] == "found":
            return page.has_keywords(spec["material_keywords"])
        return all(page.has_keywords(group) for group in spec["candidate_keywords"])
    if f == "dimensions":
        d = next(d for d in gold["dimensions"] if d["name"] == item.label)
        return has_number(page.numbers, d["in"], IN_TOLERANCE) and has_number(page.numbers, d["mm"], MM_TOLERANCE)
    raise ValueError(f"Unknown field {f!r}")


# ---------------------------------------------------------------------------
# Scoring: one document
# ---------------------------------------------------------------------------

def missing_document(gold: dict) -> DocResult:
    """Every gold item counts as missing when there is no output file."""
    result = DocResult(gold["source_file"], has_output=False)
    for f in FIELDS[:5]:
        result.items.append(Item(f, f, "missing", "-", "(no output file)"))
    for m in gold["materials"]:
        result.items.append(Item("materials", m["component_keywords"][0], "missing", "-", "(no output file)"))
    for d in gold["dimensions"]:
        result.items.append(Item("dimensions", d["name"], "missing", "-", "(no output file)"))
    return result


def score_document(gold: dict, output: dict, meta: dict, page: PageText | None) -> DocResult:
    result = DocResult(gold["source_file"], has_output=True)
    items = result.items

    items.append(score_scalar(
        "manufacturer", "|".join(meta["manufacturer_keywords"]), output.get("manufacturer"),
        lambda v: contains_any(v, meta["manufacturer_keywords"]),
    ))
    items.append(score_scalar(
        "product_name", gold["product_name"], output.get("product_name"),
        lambda v: norm(gold["product_name"]) in norm(v),
    ))
    items.append(score_scalar(
        "model_code", gold["model_code"], output.get("model_code"),
        lambda v: alnum(gold["model_code"]) in alnum(v),
    ))
    items.append(score_scalar(
        "product_type", "|".join(gold["product_type_keywords"]), output.get("product_type"),
        lambda v: contains_any(v, gold["product_type_keywords"]),
    ))
    items.append(score_weight(gold["weight"], output.get("weight")))

    out_materials = output.get("materials", [])
    items.extend(score_material(m, out_materials) for m in gold["materials"])
    items.extend(score_dimensions(gold["dimensions"], output.get("dimensions", [])))

    weight = output.get("weight")
    result.ib_issue = status_of(weight) == "found" and bool(_IB_RE.search(weight["value"]))

    if page is not None:
        for item in items:
            if item.verdict != "correct":
                item.not_in_page_text = not expected_in_page_text(item, gold, meta, page)
    return result


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _table(rows: list[tuple[str, dict[str, int]]], with_accuracy: bool = False) -> list[str]:
    header = f"  {'field':<14}{'correct':>8}{'wrong':>7}{'missing':>9}"
    if with_accuracy:
        header += f"{'accuracy':>10}"
    lines = [header]
    for name, c in rows:
        line = f"  {name:<14}{c['correct']:>8}{c['wrong']:>7}{c['missing']:>9}"
        if with_accuracy:
            total = sum(c.values())
            line += f"{(c['correct'] / total if total else 0):>10.0%}"
        lines.append(line)
    return lines


def print_report(results: list[DocResult], gold_path: Path, meta: dict) -> None:
    print(f"Gold: {gold_path.relative_to(REPO_ROOT).as_posix()}  (labeled_by: {meta.get('labeled_by', '?')})")
    if "to be verified" in meta.get("labeled_by", "").lower():
        print("NOTE: gold labels are not verified yet, so these scores are provisional.")
    print()

    for r in results:
        print(r.source_file + ("  [no output file]" if not r.has_output else ""))
        print("\n".join(_table([(f, r.counts(f)) for f in FIELDS])))
        if r.ib_issue:
            print("  formatting: weight value uses 'Ib' for 'lb'")
        issues = [i for i in r.items if i.verdict != "correct"]
        notes = [i for i in r.items if i.verdict == "correct" and i.note]
        if issues:
            print("  issues:")
            for i in issues:
                extra = f" ({i.note})" if i.note else ""
                hint = f" {NOT_IN_TEXT_HINT}" if i.not_in_page_text else ""
                print(f"    - {i.field} {i.label}: {i.verdict.upper()}, expected {i.expected}, got {i.got}{extra}{hint}")
        for i in notes:
            print(f"  note: {i.field} {i.label}: {i.note}")
        print()

    totals = {f: dict.fromkeys(VERDICTS, 0) for f in FIELDS}
    for r in results:
        for f in FIELDS:
            for v, n in r.counts(f).items():
                totals[f][v] += n
    overall = {v: sum(totals[f][v] for f in FIELDS) for v in VERDICTS}

    print(f"TOTALS ({len(results)} documents)")
    print("\n".join(_table([(f, totals[f]) for f in FIELDS] + [("ALL", overall)], with_accuracy=True)))
    print()

    all_materials_ok = sum(
        1 for r in results
        if r.counts("materials")["correct"] > 0
        and r.counts("materials")["wrong"] == 0 and r.counts("materials")["missing"] == 0
    )
    print(f"Documents with all materials correct: {all_materials_ok} / {len(results)}")

    weights_found = sum(
        1 for r in results for i in r.items if i.field == "weight" and i.got not in ("not_stated", "(no output file)")
    )
    print(f"Formatting: 'Ib' for 'lb' in the weight value in {sum(r.ib_issue for r in results)} "
          f"of {weights_found} documents with a stated weight")

    bad = [i for r in results for i in r.items if i.verdict != "correct"]
    not_in_text = sum(1 for i in bad if i.not_in_page_text)
    unchecked = sum(1 for i in bad if i.not_in_page_text is None)
    line = f"Not in page text (input/OCR problem, not the model): {not_in_text} of {len(bad)} wrong/missing items"
    if unchecked:
        line += f" ({unchecked} not checked: no cached page text)"
    print(line)


def results_to_json(results: list[DocResult], gold_path: Path, meta: dict) -> dict:
    return {
        "gold": gold_path.relative_to(REPO_ROOT).as_posix(),
        "labeled_by": meta.get("labeled_by"),
        "documents": [
            {**asdict(r), "counts": {f: r.counts(f) for f in FIELDS}} for r in results
        ],
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def load_json(path: Path) -> dict:
    # utf-8-sig: output files saved from PowerShell start with a BOM.
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score extraction outputs against the gold file.")
    parser.add_argument("--outputs", type=Path, default=REPO_ROOT / "outputs", help="Folder with <name>.json outputs")
    parser.add_argument("--gold", type=Path, default=REPO_ROOT / "data" / "gold" / "extraction_gold.json")
    parser.add_argument("--json", type=Path, help="Also write machine-readable results to this file")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    gold_path = args.gold.resolve()
    gold_data = load_json(gold_path)
    meta = gold_data["_meta"]
    if "manufacturer_keywords" not in meta:
        print("ERROR: gold _meta has no 'manufacturer_keywords'.", file=sys.stderr)
        return 1

    outputs: dict[str, dict] = {}
    for path in sorted(args.outputs.glob("*.json")):
        data = load_json(path)
        source = data.get("source_file")
        if not source:
            print(f"WARNING: {path.name} has no source_file; skipped", file=sys.stderr)
        elif source in outputs:
            print(f"WARNING: two outputs for {source}; using the first, skipping {path.name}", file=sys.stderr)
        else:
            outputs[source] = data

    gold_sources = {g["source_file"] for g in gold_data["documents"]}
    for source in sorted(set(outputs) - gold_sources):
        print(f"WARNING: no gold entry for {source}; skipped", file=sys.stderr)

    results = []
    for gold in gold_data["documents"]:
        output = outputs.get(gold["source_file"])
        if output is None:
            results.append(missing_document(gold))
        else:
            results.append(score_document(gold, output, meta, load_page_text(gold["source_file"])))

    print_report(results, gold_path, meta)
    if args.json:
        args.json.write_text(json.dumps(results_to_json(results, gold_path, meta), indent=2), encoding="utf-8")
        print(f"\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
