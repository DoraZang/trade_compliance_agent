# trade-compliance-agent

A learning project: a trade-compliance assistant built directly on the
official Anthropic Python SDK (no LangChain / LlamaIndex).

Design decisions: see [docs/design.md](docs/design.md).

## Setup (Windows PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env   # then put your real API key in .env
```

PDFs without a text layer are OCR'd, which needs [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki)
on PATH (`winget install --id UB-Mannheim.TesseractOCR`, then add
`C:\Program Files\Tesseract-OCR` to PATH; check with `tesseract --version`).
Page text is cached in `data/cache/pdf_text/` (git-ignored).

## Run tests

```powershell
pytest
```

## Layout

```
src/trade_compliance_agent/   application code
tests/                        tests
docs/                         design notes and decisions
data/sample/                  small sample data (committed)
data/raw/                     large/real data (git-ignored)
scripts/                      one-off helper scripts
```
