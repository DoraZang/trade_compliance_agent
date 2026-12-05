# Design Notes — trade-compliance-agent

## Goal
Turn a small Canadian manufacturer's public website and messy documents
into product records ready for CUSMA paperwork: structured attributes with
evidence, top-3 HS code candidates with confidence, and a list of missing info.
The agent never makes the final call; low confidence → abstain → human broker.

## Scope (v1)
In: read public pages + PDFs · extract attributes with evidence ·
gap detection · hierarchical HS classification (Chapter → Heading →
Subheading) with top-3 + confidence + abstention · 3 guardrails ·
one sync FastAPI endpoint · evaluation.
Out: sanctions / party screening · certificates of origin ·
any internship data · production deployment.
v2: hybrid retrieval, more guardrails, async jobs, Streamlit UI,
CUSMA rules-of-origin check, MCP server.

## Planned tools (by phase)
- Phase 2: fetch_page (domain allowlist), list_documents, read_pdf
- Phase 3: search_hts (hand-written BM25 over USITC HTS)
- Phase 4: validate_hs_code (deterministic check, not an LLM call)

## Guardrails (v1)
1. HS code must exist in the HTS
2. Evidence quote must appear in the source document
   (Phase 4: matching must be fuzzy, not exact — OCR'd pages can contain
   small character errors, so an exact substring check would reject valid quotes)
   Phase 4 also: the quote must support the value, not just exist in the document.
   Seen in round 3: value "BVHPT-84" with quote "BAYVIEW COLLECTION - PICNIC TABLES"
   (the quote is real text, but doesn't contain the code).
3. Prompt-injection defense for fetched web content

## Data
- Manufacturer docs: 1–2 public manufacturers (~15 docs) + ~5 synthetic docs
- HTS: USITC export (CSV/JSON, public domain)
- Ground truth: CBP CROSS rulings via ATLAS dataset (dev 50 / test 150)
- Hand labels: 10 docs for extraction eval

## Stack
Python 3.11+ · pip + venv · Anthropic official SDK · Pydantic ·
httpx + BeautifulSoup · pdfplumber or PyMuPDF · FastAPI · pytest.
No LangChain / LlamaIndex.

## Open questions
1. "ambiguous" mixes two cases: the document contradicts itself vs. multiple
   configurations. Decide in Phase 3 whether gap detection needs to tell them apart.
2. Dimensions sometimes include duplicates from the description text.
3. A page whose text layer holds only headers/footers (>= MIN_TEXT_CHARS) but whose
   specs are an image will skip OCR and lose the specs. Log the char count per page
   so this is easy to spot.
4. OCR skips white-on-dark header text. On the Wishbone sheets the model code sits
   in that header (top right), so it never reaches the model (8 of 10 docs). Options:
   preprocess the image (invert / threshold) or OCR the header strip separately.

## Ideas for Phase 3 / v2
- Self-consistency: run extraction N times; if a field's status or value disagrees
  across runs, treat it as low confidence and abstain.
- Scorer limitation: one output entry can match two gold items (e.g. a "Roof panels"
  entry matches both the roof and the panel item). Fix later with one-to-one matching.

## Decision log
- 2026-11-29: Track 2 chosen; scope compressed to ~45h; v1 by 2027-02-21.
- 2026-11-29: Python + Anthropic SDK; pip + venv; sanctions screening out of scope.
- 2026-11-30: Extraction uses tool_choice auto + strict: true + system prompt
  (forced tool_choice returns 400 on current models); error if no tool call.
- 2026-11-30: All collected manufacturer PDFs are image-only. PDF reading =
  pdfplumber first, Tesseract OCR fallback for pages with no text.
  Consequence: evidence matching (guardrail 2) must be fuzzy.
- 2026-12-05: Prompt rules in round 1 were written from errors on the 10 Wishbone
  docs, so these docs are now a dev set. Veritas (January) is the held-out test
  for whether the rules generalize.
- 2026-12-05: Inference is allowed for 'found' only when the quote is the
  supporting evidence (e.g. email domain).
- 2026-12-05: OCR pipeline v2 (round 3). Second Tesseract pass on the inverted
  page, keeping only words centred on a dark background (Gaussian blur radius 40,
  brightness < 128); lines not already in pass 1 are appended under
  "[Text from dark-background areas]". Pass 1 unchanged. Coverage of gold values
  in page text 99 → 107 of 109; model codes 2 → 10 of 10; nothing lost.
  Rejected: merging the whole inverted pass (adds body duplicates with conflicting
  numbers), single-pass local contrast flip (lost footer email on 7 sheets),
  cropping dark bands (crops lose context, 8/10 codes).
  Caveats: (1) blur radius 40 was tuned on the 10 dev sheets (radius 15 failed:
  large white letters brighten the blurred background), so Veritas must confirm
  it generalizes. (2) Some added lines are partly garbled (e.g. "Wishbene Le ERE
  Sct e REQUESTED NOV 2026"); no word-confidence filter for now.
- 2026-12-05: Schema edge cases, decided while writing tests/test_schema.py:
  (1) status "found" with an empty or whitespace-only value is invalid;
  (2) status "ambiguous" requires distinct candidates (compared ignoring case and
  surrounding spaces). All 90 saved outputs from rounds 0-3 still validate.

Schema (Pydantic, in src/trade_compliance_agent/schema.py):
- Evidence: quote (verbatim from source), page (int)
- Field: status Literal["found","not_stated","ambiguous"], value: str | None,
  candidates: list[str], evidence: list[Evidence]
  Validator rules:
    found → value required and non-blank, candidates empty, evidence >= 1
    not_stated → value None, candidates empty, evidence empty
    ambiguous → value None, candidates >= 2 and distinct, evidence >= 1
- MaterialComponent: component: str, material: Field
- Dimension: name: str, value: str (as written in source), evidence: Evidence
- ProductRecord: source_file (set by code, not LLM), manufacturer, product_name,
  model_code, product_type, intended_use, weight (all Field),
  materials: list[MaterialComponent], dimensions: list[Dimension]