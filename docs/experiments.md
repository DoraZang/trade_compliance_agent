# Extraction experiments — rounds 0 to 3

Dev set: the 10 Wishbone spec sheets in `data/raw/` (all image-only PDFs, read by OCR).
Gold labels: `data/gold/extraction_gold.json`, verified by Dora on 2026-12-05.
Scorer: `scripts/score_extraction.py` (110 scored items per run). Model: `claude-haiku-5-5`.

The prompt rules and the OCR settings were tuned on these 10 sheets, so they are a dev
set, not a test set. Veritas (January) is the held-out test.

## Rounds 0–3

| Round | What changed | Runs | ALL % (per run) | Docs w/ all materials correct (per run) | model_code | 'Ib' in weight | Cost per run |
|---|---|---|---|---|---|---|---|
| R0 | Baseline prompt, OCR v1 (`9fdae3e`) | 1 | 85% | 6/10 | 2/10 | 8 | not logged |
| R1 | Prompt: 4 rules: spec table over description; options aren't the configuration (→ ambiguous); OCR noise; clean values / verbatim quotes, never change digits (`a743312`) | 2 | 88%, 87% | 8, 9 | 2/10 | 0 | not logged¹ |
| R2 | Prompt: keep ambiguous components in the list; manufacturer fallback to email/website/address (`308b8c3`) | 2 | 89%, 88% | 9, 8 | 2/10 | 0 | ~$0.016 |
| R3 | OCR only: v2 adds a second pass for white-on-dark text; prompt as in R2 (`b9cc085`) | 3 | 95%, 95%, 96% | 8, 7, 9 | 10/10 (all runs) | 0 | ~$0.016 |

¹ Token usage wasn't logged in R0 or R1 (logging bug, fixed in `f67b4d8`). From R2 on, a run of
10 documents uses about 28k input and 26k output tokens.

**Takeaways**
- R0 → R1 is a real gain that shows in every run: the spec table now wins over the description, the garbled logo is no longer used, and `Ib` → `lb` went from 8 to 0 without any digits changing.
- R1 → R2 is mostly within run-to-run noise (1–2 of 110 items). Manufacturer is the exception: 10/10 in both runs.
- R2 → R3 is the largest gain. The model codes were in a white-on-dark header that OCR skipped. With OCR v2, page-text coverage of gold values went from 99 to 107 of 109, and extraction followed (model_code 2/10 → 10/10).

## Known limitations and where they will be handled

| Limitation | Example (R3) | Where handled |
|---|---|---|
| OCR digit errors in body text | beselt height `21 in (633 mm)` (true 533); modena width `21.5 in (5646 mm)` (true 546); wrong in every run | **Phase 4 unit check**: inches × 25.4 must match the mm value (21 in = 533.4 mm, so 633 is off by 19% and 5646 by 934%); the same check for lb ↔ kg. A mismatch is flagged, not silently fixed. |
| Unstable statuses between runs | hex all-options lumber left out in 2/3 runs; perma-step lumber over-hedged in 2/3; Rutherford roof folded into the panels entry in 1/3 | **Self-consistency** (Phase 3 / v2 idea): run N times; a field whose status or value disagrees is low confidence → abstain. |
| Scorer matches one output entry to two gold items | a "Roof panels" entry matches both the roof and the panel item, so a miss is labeled *wrong* instead of *missing* | **Later**: one-to-one matching in the scorer. |
| Quote doesn't support the value | value `BVHPT-84` with quote `BAYVIEW COLLECTION - PICNIC TABLES` (1 of 30 model codes) | **Phase 4, guardrail 2**: the quote must contain or support the value, not just exist (fuzzy match). |
| Collection name used as product type | perma-step product_type `Site accent(s)` (from the new header line) instead of step; 3/3 runs | **Open**: one document so far. Add a prompt rule if Veritas shows it again. |
| Tuned on the dev set | prompt rules from R0–R2 errors; OCR blur radius 40 picked on these sheets | **Veritas** (January) as the held-out test. |

## Appendix: per-run scores

| Run | manufacturer | product_name | model_code | product_type | weight | materials | dimensions | ALL |
|---|---|---|---|---|---|---|---|---|
| R0 | 9/10 | 10/10 | 2/10 | 9/10 | 10/10 | 18/22 | 36/38 | 94/110 |
| R1 run 1 | 10/10 | 10/10 | 2/10 | 9/10 | 10/10 | 20/22 | 36/38 | 97/110 |
| R1 run 2 | 8/10 | 10/10 | 2/10 | 9/10 | 10/10 | 21/22 | 36/38 | 96/110 |
| R2 run 1 | 10/10 | 10/10 | 2/10 | 9/10 | 10/10 | 21/22 | 36/38 | 98/110 |
| R2 run 2 | 10/10 | 10/10 | 2/10 | 9/10 | 10/10 | 20/22 | 36/38 | 97/110 |
| R3 run 1 | 10/10 | 10/10 | 10/10 | 9/10 | 10/10 | 20/22 | 36/38 | 105/110 |
| R3 run 2 | 10/10 | 10/10 | 10/10 | 9/10 | 10/10 | 19/22 | 36/38 | 104/110 |
| R3 run 3 | 10/10 | 10/10 | 10/10 | 9/10 | 10/10 | 21/22 | 36/38 | 106/110 |

Files: outputs in `outputs_round*/`, scores in `results_round*.json`, OCR coverage in
`results_ocr_v1.json` / `results_ocr_v2.json`.
