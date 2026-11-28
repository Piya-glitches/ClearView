# ClearView backend

FastAPI + SQLAlchemy (SQLite) backend for ClearView. Everything runs locally; business data never leaves the device.
It owns: workspaces, schema-backed onboarding, staged file ingestion, the operations view, the external-event feed,
the deterministic impact/scenario engine, and the decision log. **It contains no LLM calls** - see "Plugging in the LLM".

## Run
```bash
python -m venv .venv && . .venv/bin/activate        # Windows/WSL: same
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000           # docs at http://localhost:8000/docs
python scripts/demo_data.py demo_data               # synthetic polymer-packaging CSVs (dates relative to today)
pytest                                              # 16 tests, real HTTP flow end to end
```

## Layout
```
app/
  config.py db.py models.py deps.py tasks.py main.py
  data/        checklist.json canonical.json vocab.json units.json taxonomy.json   <- behaviour lives in data, not code
  services/    onboarding ingestion parsing canonical validation snapshot projection
               matching scenarios analysis operations feed decisions util
  routers/     workspaces onboarding imports operations feed alerts chat
scripts/demo_data.py    tests/
```

## API (all under /api, Bearer token except feed push)
| Area | Endpoints |
|---|---|
| Workspace | `POST /workspaces`, `POST /workspaces/signin`, `GET/PATCH/DELETE /workspaces/me` (DELETE erases everything) |
| Onboarding | `GET /onboarding/state`, `/next`, `POST /answers`, `/confirm`, `/skip`, `/facts/bulk` (LLM entry point), `GET /profile` |
| Data | `GET /schema`, `POST /imports` (multipart: file, category, sheet), `PUT /imports/{id}/mapping`, `POST .../validate`, `GET .../error-report`, `POST .../commit`, `GET /data/summary`, `/documents`, `/documents/{id}/chunks` |
| Operations | `GET /operations`, `/operations/{supply_chain|warehouse|production|orders}`, `/operations/graph` |
| External signals | `POST /feed/snapshots` (X-Feed-Secret), `POST /feed/sync`, `GET /feed/status`, `/events`, `/events/{id}`, `POST /events/statement`, `/targeted-search/proposals[/{id}/approve|deny]`, `GET /privacy/outbound-log` |
| Decisions | `GET /alerts`, `/alerts/{id}`, `POST /alerts/{id}/decision`, `POST /decisions/{id}/outcome`, `GET /decisions`, `/preferences`, `/dashboard`, `/context`, `POST /analysis/recompute` |
| Chat store | `POST /chat/sessions`, `POST/GET /chat/sessions/{id}/messages` |

## Behaviour worth knowing
- **Import pipeline**: quarantine -> parse (csv/tsv/xlsx; pdf/docx/pptx/txt stored as documents) -> suggested mapping (`auto` / `confirm`; ambiguous never silently guessed) -> validation (types, units, dates dd/mm default, FK refs, duplicates, ranges) -> preview -> atomic commit with idempotency (same file+mapping+options = no-op). `snapshot` mode replaces a category, `upsert` merges.
- **Unit conversion** (kg/tonne/g/quintal, l/ml, pcs) in BOM, POs, price lists, into the material's own unit.
- **Projection**: demand = open production plans x BOM (+scrap), spread over plan dates; supply = open POs; stockout = first day the balance goes negative.
- **Events** are gated: only `corroborated`/`confirmed` feed events (>=2 independent publishers / a primary source) raise alerts. Owner statements are `unverified` and only produce alerts labelled `scenario_assumption`. Withdrawn/contradicted events retire their alerts.
- **Scenarios** (do nothing, buy from primary, alternate supplier, substitute, prioritise orders, buy early before a price rise) are evaluated by re-running the projection; each carries assumptions and evidence. Ranking: feasible -> resolves stockout -> residual exposure -> cost -> learned accept-rate; `aggressive` risk appetite ranks cost first. Cash limit marks options infeasible.
- **Learning** is transparent counters per scenario type (`/preferences`), not a hidden model.
- **Qualitative events** (regulation, demand) that match but cannot be quantified produce `low` severity alerts, never invented numbers.

## Plugging in the LLM (next step)
| Task | Use |
|---|---|
| Rephrase the next onboarding question | `GET /onboarding/next` (deterministic choice; LLM only rewords `prompt`) |
| Extract facts from free text / voice | `POST /onboarding/facts/bulk` (validated, stored `unconfirmed`) |
| Structured extraction from PDF/DOC uploads | `GET /documents`, `/documents/{id}/chunks` (status `pending_structured_extraction`); write rows back via the import flow |
| RAG over company docs | chunks endpoint -> embed into Chroma/FAISS |
| Explain an alert, answer questions | `GET /context`, `GET /alerts/{id}` (all numbers precomputed - LLM should narrate, not calculate) |
| Owner-stated events | LLM fills `POST /events/statement` fields from the sentence |
| Cloud Scout/Orchestrator | `POST /feed/snapshots` with `X-Feed-Secret`; event schema in `app/services/feed.py::EventIn` |
| Conversation log | `/chat/sessions/...` |

## Known limits (honest list)
- Sign-in is email-only for a local, single-machine trust boundary; add real auth before any network exposure (bind to 127.0.0.1).
- SQLite + `create_all` (no migrations yet); add Alembic before schema changes in production.
- Records are validated JSON rows, not per-entity tables; fine at SME scale, revisit for large data.
- Order exposure is an approximation: open orders due on/after the stockout date for products using the material.
- Scanned PDFs (no text layer) are flagged `needs_ocr`; OCR is not included.
