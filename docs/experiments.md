# Extraction experiments — rounds 0 to 3

Dev set: the 10 Wishbone spec sheets in `data/raw/` (all image-only PDFs, read by OCR).
Gold labels: `data/gold/extraction_gold.json`, verified by Dora on 2026-12-05.
Scorer: `scripts/score_extraction.py`. Model: `claude-haiku-5-5` in every run.

Because the prompt rules were written from errors on these 10 sheets, they are a dev
set, not a test set. Veritas (January) is the held-out test.

## What changed in each round

| Round | Change | Code version | Runs |
|---|---|---|---|
| R0 | Baseline prompt, OCR pipeline v1 | `9fdae3e` | 1 |
| R1 | Prompt: 4 rules (spec table over description; options are not the configuration → ambiguous; OCR noise; clean values, verbatim quotes, never change digits) | `a743312` | 2 |
| R2 | Prompt: rule 2 says to keep ambiguous components ("do not leave it out"); rule 3 adds a manufacturer fallback (email domain, website, address) | `308b8c3` | 2 |
| R3 | OCR only: pipeline v2 adds a second pass on the inverted page for white-on-dark text (prompt same as R2) | `b9cc085` | 3 |

## Results per run

Scored items: 5 scalar fields per document, plus one item per gold material (22) and per gold dimension (38), for 110 in total.

| Run | manufacturer | product_name | model_code | product_type | weight | materials | dimensions | ALL | Docs w/ all materials correct | 'Ib' in weight |
|---|---|---|---|---|---|---|---|---|---|---|
| R0 | 9/10 | 10/10 | 2/10 | 9/10 | 10/10 | 18/22 | 36/38 | 94/110 (85%) | 6/10 | 8 |
| R1 run 1 | 10/10 | 10/10 | 2/10 | 9/10 | 10/10 | 20/22 | 36/38 | 97/110 (88%) | 8/10 | 0 |
| R1 run 2 | 8/10 | 10/10 | 2/10 | 9/10 | 10/10 | 21/22 | 36/38 | 96/110 (87%) | 9/10 | 0 |
| R2 run 1 | 10/10 | 10/10 | 2/10 | 9/10 | 10/10 | 21/22 | 36/38 | 98/110 (89%) | 9/10 | 0 |
| R2 run 2 | 10/10 | 10/10 | 2/10 | 9/10 | 10/10 | 20/22 | 36/38 | 97/110 (88%) | 8/10 | 0 |
| R3 run 1 | 10/10 | 10/10 | 10/10 | 9/10 | 10/10 | 20/22 | 36/38 | 105/110 (95%) | 8/10 | 0 |
| R3 run 2 | 10/10 | 10/10 | 10/10 | 9/10 | 10/10 | 19/22 | 36/38 | 104/110 (95%) | 7/10 | 0 |
| R3 run 3 | 10/10 | 10/10 | 10/10 | 9/10 | 10/10 | 21/22 | 36/38 | 106/110 (96%) | 9/10 | 0 |

## Per round

| Round | Mean ALL | Range | OCR coverage of gold values | Tokens per run (in / out) | Cost per run |
|---|---|---|---|---|---|
| R0 | 85.5% | – | 99/109 | not logged | – |
| R1 | 87.7% | 87–88% | 99/109 | not logged (logging bug, fixed in `f67b4d8`) | – |
| R2 | 88.6% | 88–89% | 99/109 | ~27.8k / ~25.5k | ~$0.016 |
| R3 | 95.5% | 95–96% | 107/109 | ~28.5k / ~26.4k | ~$0.016 |

"OCR coverage" = how many gold values appear in the page text the model sees at all
(`scripts/check_ocr_coverage.py`). It's the ceiling for extraction.

## Findings

- **R0 → R1 (prompt): real gain.** It showed up in every run: modena slats became cedar (spec table wins), Rutherford all-options lumber became ambiguous, the perma-step manufacturer was no longer the garbled logo `Wishb2ne`, and `Ib` → `lb` dropped from 8 to 0 without any digits changing.
- **R1 → R2 (prompt): mostly within run-to-run noise.** The one clear win was manufacturer, 10/10 in both runs, with the email domain and address quoted as evidence. The hex all-options lumber was still left out in one of two runs.
- **R2 → R3 (OCR): the largest gain.** The model codes are printed in white on a dark header, which OCR pass 1 skipped. With pass 2, page-text coverage went from 99 to 107 of 109, and extraction followed: model_code went from 2/10 to 10/10 in all three runs.
- **Noise:** with the same prompt, runs differ by 1–2 items out of 110. Differences between rounds smaller than that aren't meaningful. Every difference between runs was a choice of status (found / ambiguous / not_stated); no invented values were found.

## Remaining errors (R3)

| Item | Cause | Runs affected |
|---|---|---|
| beselt total_height (`633` instead of `533` mm) | OCR digit error in the body text | 3/3 |
| modena total_width (`5646` instead of `546` mm) | OCR digit error in the body text | 3/3 |
| perma-step product_type (`Site accent(s)` instead of step) | model takes the collection name from the new header line as the product type | 3/3 |
| hex all-options lumber | model leaves the ambiguous component out, despite rule 2 | 2/3 |
| perma-step lumber | model marks it ambiguous when the spec table states it (over-hedged) | 2/3 |
| Rutherford roof (both sheets) | model folds the aluminum roof into the polycarbonate panels entry | 1/3 each |

## Caveats

- **Dev set:** the prompt rules and the OCR blur radius (40) were tuned on these 10 sheets, so the scores are optimistic. Veritas will show how well they generalize.
- **Scorer limitation:** one output entry can match two gold items (e.g. "Roof panels" matches both roof and panel), so some misses are labeled *wrong* where *missing* would be more accurate. A fix (one-to-one matching) is listed in design.md.
- **Evidence isn't scored yet:** in one R3 run, a model code was given with a quote that doesn't contain it. Guardrail 2 (Phase 4) should check that the quote supports the value.

## Files

- Outputs: `outputs_round0/`, `outputs_round1_run{1,2}/`, `outputs_round2_run{1,2}/`, `outputs_round3_run{1,2,3}/`
- Scores: `results_round0.json`, `results_round{1,2}_run{1,2}.json`, `results_round3_run{1,2,3}.json`
- OCR coverage: `results_ocr_v1.json`, `results_ocr_v2.json`
