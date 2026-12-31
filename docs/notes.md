# MashChef — Progress & Handoff Notes

Last updated: 2026-12-31 (end of Milestone 1)

## How to work with this user

- This is their first real project. They have completed a course covering the stack, so explanations are revision, but they want thorough, step-by-step explanations of every file, command, and concept. Go slowly, explain before/while doing, and do not rush ahead.
- They like to run the Django dev server in their own terminal so they can watch the logs.
- OpenCode Plan/Build agents are used: in Plan mode discuss only; switch to Build to execute.
- They want each milestone tested, reviewed, committed, and usually pushed before moving on.
- They explicitly asked to save handoff context here before starting a new chat per milestone.

## Environment (Windows / PowerShell)

- Repo: `C:\MashChef`; git remote `origin` = https://github.com/mashys/MashChef.git (public); branch `main`.
- System Python is **3.14.7** on PATH. Project virtualenv: `C:\MashChef\.venv` (Python 3.14.7) with **Django 6.1.4** installed.
- Always use the venv interpreter; run `manage.py` from `C:\MashChef\backend`:
  - Tests: `cd C:\MashChef\backend; ..\.venv\Scripts\python.exe manage.py test`
  - Server: `..\.venv\Scripts\python.exe manage.py runserver` (user often runs this themselves)
  - Other: same prefix for `makemigrations`, `migrate`, `shell`, `createsuperuser`.
- Repo-local git identity is set (`mashys` / `mashys@users.noreply.github.com`) because the **global** git config has `user.name` and `user.email` literally set to `=`. Leave global config alone unless the user asks to fix it.
- GitHub push auth works non-interactively via Git Credential Manager. `gh` CLI and SSH keys are not set up.
- `core.autocrlf=true` produces harmless LF→CRLF warnings on commit.
- A background-shell `runserver` once died with `Shell.NotFoundError`; prefer letting the user run the server, or restart it if needed.

## Milestone 1 — COMPLETE: Backend Setup

All work is committed and pushed. Commits on `main`:

- `83cee29` Add project specification and agent guidance
- `08b0394` Set up Django backend scaffold, pantry models, and reviewer subagent
- `56d5781` Add model and admin tests; harden PantryItem labels

### What exists

- `.gitignore` — ignores `.venv/`, `.env`/`.env.*` (except `!.env.example`), `db.sqlite3`, `__pycache__/`, `staticfiles/`.
- `.env.example` — committed placeholders for `LLM_BASE_URL`, `LLM_API_KEY` (placeholder `local`), `LLM_MODEL`, `USDA_API_KEY`.
- `.env` — local copy of the example, still placeholder values (no real keys yet); git-ignored.
- `.opencode/agents/reviewer.md` — custom read-only **reviewer** subagent (committed). It can only run `git status *` / `git diff *` shell commands and cannot run tests or edit files.
- `backend/requirements.txt` — pins `Django==6.1.4` only.
- `backend/manage.py` and `backend/config/` — Django project:
  - `settings.py`: `pantry` is in `INSTALLED_APPS`; SQLite at `backend/db.sqlite3`; **`.env` is NOT loaded yet** (`python-dotenv` not installed — add it when a milestone first needs env loading).
  - `urls.py`: admin route only (API routes arrive M5).
  - `wsgi.py` present; `asgi.py` was intentionally deleted.
- `backend/pantry/` — the app:
  - `models.py`: all five spec §6 models — `PantryItem`, `SavedRecipe`, `GroceryList`, `NutritionCache`, `EvalRun`.
  - `admin.py`: all five registered with `list_display`; `NutritionCache` also has `search_fields`.
  - `migrations/0001_initial.py`: applied; migration files are committed.
  - `tests.py`: **17 passing tests** (model creation/defaults, JSON round-trips, `__str__` formatting incl. Decimal/int/float/None-unit edge cases, ordering, FK cascade + related name, unique constraint, admin registration and changelist/add page smoke tests).
  - `views.py` was intentionally deleted (DRF views arrive M5).

### Local dev database (git-ignored)

- Superuser username: **`mashehor3`** (password known to the user; do NOT store it here).
- Sample admin records created through the real admin UI during verification:
  - PantryItem: `Chicken (250 Grams)` (user-created), `Eggs (6 pcs)` (agent-created)
  - SavedRecipe: TheMealDB id `52772` "Teriyaki Chicken Casserole", servings 4, sample ingredients/nutrition JSON
  - GroceryList linked to that recipe with one sample item
  - NutritionCache: `chicken breast` (fdc_id 171077, 165 kcal / 31 protein / 0 carbs / 3.6 fat)
  - EvalRun: `Qwen/Qwen3-VL-8B-Instruct` 9/12 with a sample note
- This is local sample data only; it is not in Git.

### M1 verification status

- `manage.py test`: 17/17 OK; `manage.py check` clean; `makemigrations --check --dry-run` reports no drift.
- Admin add + list verified in a browser for all five models; rows re-read from SQLite and confirmed.
- Reviewer subagent ran; its one real finding (`PantryItem.__str__` used `f'{Decimal:f}'`, which crashes on plain `int` before DB refresh) was fixed with `Decimal(str(...))` plus extra tests.

## Decisions and conventions established

- Add dependencies only in the milestone that first uses them: DRF in M5; `python-dotenv` + OpenAI SDK in M3 (or earlier if env loading is needed); `httpx`/`requests` and `mcp` in M2/M4.
- AGENTS.md rule: `httpx` or `requests` must be pinned explicitly in `requirements.txt` (MCP Python SDK v2 does not install httpx automatically).
- Quantities use `DecimalField(max_digits=8, decimal_places=2)`; `PantryItem.__str__` trims trailing zeros and treats unit as optional.
- JSON fields use `default=list` / `default=dict` (never shared mutable defaults).
- `GroceryList.recipe` FK is `CASCADE` with `related_name='grocery_lists'`.
- `NutritionCache.normalized_name` is `unique=True` (the cache key).
- `docs/spec.md` is the byte-faithful V4 spec; never rewrite or drop requirements.

## Next: Milestone 2 — Data Services (spec §9)

**Scope:** Python clients for TheMealDB V1 and USDA FoodData Central V1, JSON cleanup, pantry-vs-recipe diffing, and nutrition math helpers.
**Completion criterion:** unit tests pass using saved sample JSON payloads.

Planned location per the spec's repo tree:

```
backend/services/
  __init__.py
  themealdb.py   # TheMealDB V1 client
  usda.py        # USDA FDC V1 client
  diff.py        # owned vs missing ingredient diff
  units.py       # unit normalization/conversion + unknown-unit fallback
  nutrition.py   # deterministic calorie/macro summation
  tests/         # unit tests + saved sample JSON fixtures
```

(Exact test layout can follow Django conventions, e.g. `services/tests/` with JSON fixtures — decide in the new chat.)

Rules to honor:

- **TheMealDB V1:** dev test key `"1"` is part of the URL path; the filter endpoint accepts ONE ingredient per call — loop key ingredients, rank overlapping meal IDs in Python; fetch full details by meal ID; guard empty/null ingredient slots (`strIngredient1..20`, `strMeasure1..20`).
- **USDA FDC V1:** key comes from `USDA_API_KEY` in `.env` (the user still needs a real free api.data.gov key for live calls; tests must use saved/mocked JSON so no key/network is needed); select Energy rows whose unit is **kcal**, never kJ; handle HTTP 429 cleanly; check `NutritionCache` first and persist misses; use batch FDC lookups when available.
- Missing-ingredient diffs, unit conversions, and calorie/macro totals are deterministic Python — never computed inside LLM prompts/text.
- Pin `httpx` or `requests` explicitly in `backend/requirements.txt`.
- Add `python-dotenv` (or equivalent) and load `.env` where the clients read settings; never commit `.env`.
- Run `manage.py test` before committing; run the `reviewer` subagent on the diff; commit and push.

## Later milestones (quick reminder)

- **M3:** `backend/agent/llm_client.py` (read `LLM_BASE_URL`/`LLM_API_KEY`/`LLM_MODEL` from `.env`, fail fast on empty `LLM_API_KEY`, pass `api_key` explicitly; placeholder key `local` for the local server) + standalone `agent_loop.py` tool-calling loop; deterministic validation in Python.
- **M4:** `backend/mcp_server/server.py` using `from mcp.server import MCPServer` (never legacy `FastMCP`) + in-memory MCP tests; only split recipe/nutrition subagents after the single loop is reliable.
- **M5:** DRF endpoints (`/api/pantry/`, `/api/suggest-meal/`, `/api/recipes/`) + React frontend.
- **M6:** 10–15 eval cases + `run_evals.py` recording `EvalRun`, OpenRouter swap, Docker Compose, `README.md`.

## Open minor items

- Global git identity is broken (`user.name==`, `user.email==`); fixed per-repo only — ask before changing global config.
- No `README.md` yet (planned M6).
- The user's `runserver` may still be running in their own terminal on port 8000; stop it with `Ctrl+C` if needed.
- `.opencode/agents/reviewer.md` is committed and available in new chats in this repo.
