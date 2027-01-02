# MashChef — Progress & Handoff Notes

Last updated: 2027-01-02 (end of Milestone 2)

## How to work with this user

- This is their first real project. They have completed a course covering the stack, so explanations are revision, but they want thorough, step-by-step explanations of every file, command, and concept. Go slowly, explain before/while doing, and do not rush ahead.
- They like to run the Django dev server in their own terminal so they can watch the logs.
- OpenCode Plan/Build agents are used: in Plan mode discuss only; switch to Build to execute.
- They want each milestone tested, reviewed, committed, and usually pushed before moving on.
- They explicitly asked to save handoff context here before starting a new chat per milestone.

## Environment (Windows / PowerShell)

- Repo: `C:\MashChef`; git remote `origin` = https://github.com/mashys/MashChef.git (public); branch `main`.
- System Python is **3.14.7** on PATH. Project virtualenv: `C:\MashChef\.venv` (Python 3.14.7) with **Django 6.1.4**, **httpx 0.29.0**, and **python-dotenv 1.2.5** installed.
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
- `.env` — local copy of the example; git-ignored. The real `USDA_API_KEY` is set there and works live; LLM keys remain placeholders until M3.
- `.opencode/agents/reviewer.md` — custom read-only **reviewer** subagent (committed). It can only run `git status *` / `git diff *` shell commands and cannot run tests or edit files.
- `backend/requirements.txt` — at M1 pinned `Django==6.1.4` only (M2 added `httpx` and `python-dotenv`; see below).
- `backend/manage.py` and `backend/config/` — Django project:
  - `settings.py`: `pantry` is in `INSTALLED_APPS`; SQLite at `backend/db.sqlite3`; `.env` is not loaded globally by Django settings (the USDA service loads the repo-root `.env` directly).
  - `urls.py`: admin route only (API routes arrive M5).
  - `wsgi.py` present; `asgi.py` was intentionally deleted.
- `backend/pantry/` — the app:
  - `models.py`: all five spec §6 models — `PantryItem`, `SavedRecipe`, `GroceryList`, `NutritionCache`, `EvalRun`.
  - `admin.py`: all five registered with `list_display`; `NutritionCache` also has `search_fields`.
  - `migrations/0001_initial.py`: applied; migration files are committed.
  - `tests.py`: 17 passing tests (model creation/defaults, JSON round-trips, `__str__` formatting incl. Decimal/int/float/None-unit edge cases, ordering, FK cascade + related name, unique constraint, admin registration and changelist/add page smoke tests).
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

## Milestone 2 — COMPLETE: Data Services

All work from steps 1–5 is committed; step 6 + this handoff are in the commit sequence below (all pushed to `origin/main` at wrap-up).

Commits on `main`:

- `1e68cd3` Add service dependencies, unit conversions, and pantry diff helper
- `f0048f6` Add USDA and TheMealDB data services
- `342f850` Add nutrition math, measure resolution, and cache-first lookup
- `f326751` Reject bare strings in TheMealDB ingredient search

### Dependencies

- `backend/requirements.txt` now pins `Django==6.1.4`, `httpx==0.29.0`, and `python-dotenv==1.2.5`, installed in `.venv`.

### What exists

- `backend/services/units.py` — unit normalization, free-text measure parsing, exact Decimal conversions:
  - Canonical mass units (`g`, `kg`, `oz`, `lb`), volume units (`ml`, `l`, `tsp`, `tbsp`, `cup`), count (`pcs`), plus aliases.
  - `normalize_unit`, `unit_kind`, `parse_measure` (integers, decimals, fractions, mixed numbers, unicode fractions; ranges/ambiguous input unparsed), `convert_quantity`, `to_grams` (volume requires explicit density; count never converts).
  - Errors: `UnitConversionError`, `UnknownUnitError`, `IncompatibleUnitError`.
- `backend/services/diff.py` — deterministic pantry vs recipe comparison:
  - `normalize_name` (lowercase, punctuation-free, accent-folded identity for cache/search; keeps meaningful words like `dried`/`brown`).
  - `match_key` (singularized, noise-filtered, sorted token set; conservative exact token-set equality; fallback keeps tokens if all are noise).
  - `diff_ingredients(recipe_ingredients, pantry_items)` → `{"owned": [...], "missing": [...]}` in recipe order; presence-based only; adds `matched_pantry_item` on owned entries; does not mutate inputs.
- `backend/services/themealdb.py` — TheMealDB V1 client (`TheMealDBClient`, `MealDBError`):
  - Dev key `"1"` is in the URL path (`BASE_URL = https://www.themealdb.com/api/json/v1`); injectable `transport`/`timeout`; context manager.
  - `filter_by_ingredient(ingredient)` → compact `{id, title}` list; `search_by_ingredients(ingredients, limit=5)` → one filter request per unique ingredient, higher overlap first, ties preserve first-seen order, adds `match_count`/`matched_ingredients`.
  - `get_recipe(meal_id)` → cleaned `{id, title, category, area, instructions, ingredients: [{name, measure}]}`; skips null/empty ingredient slots; HTML entities/`<br>` cleaned; returns `None` for unknown meals.
  - Raw URLs/thumbnails/tags are intentionally excluded to keep context small.
- `backend/services/usda.py` — USDA FoodData Central V1 client + nutrient extraction:
  - Loads repo-root `.env` on import with `load_dotenv(ENV_PATH, override=False)`; reads `USDA_API_KEY`; explicit `api_key` overrides env for tests; fails fast on missing/blank/placeholder (`your-usda-api-key-here`) with `USDAConfigError`.
  - `USDAClient.search_foods(query, page_size=5)` → `POST /foods/search` with `dataType: ["Foundation", "SR Legacy"]`, `pageNumber: 1`; returns compact `{fdc_id, description, data_type, nutrients}` per 100 g.
  - `USDAClient.get_foods(fdc_ids)` → validates positive IDs, deduplicates in first-seen order, chunks `GET /foods?fdcIds=...&format=abridged` at 20 IDs, returns compact foods; empty input returns `[]` with no request.
  - `extract_nutrients` handles flat search rows (`nutrientId`/`nutrientName`/`unitName`/`value`), flat abridged rows (`number`/`name`/`unitName`/`amount`), and nested detail rows (`nutrient: {id, name, unitName}` + `amount`).
  - Energy accepts **kcal only** (case-insensitive), ignores kJ regardless of order; priority `1008` (`208`) → `2047` (`957`) → `2048` (`958`) → other kcal; kJ-only/missing kcal → `kcal=None` (never converted).
  - Protein `1003` (`203`), carbs `1005` (`205`) with fallback `2039`, fat `1004` (`204`) with fallback `1085`; missing macros become `0.0`; invalid/NaN values skipped.
  - Errors: `USDAError` base; `USDAConfigError`; `USDARequestError` (optional `status_code`; 401/403 include “check USDA_API_KEY”); `USDARateLimitError` (subclass, `status_code=429`, parsed `retry_after` or `None`); no automatic retry; exception text never includes the key/URL.
- `backend/services/nutrition.py` — deterministic nutrition math + cache-first lookup:
  - `NUTRIENT_KEYS = ('kcal', 'protein', 'carbs', 'fat')`; values are per 100 g (USDA/cache).
  - `scale_nutrients(nutrients_per_100g, grams)`, `sum_nutrition(items)`, `per_serving(total_nutrition, servings)` — exact `Decimal` arithmetic and validation.
  - `ResolvedMeasure` / `resolve_measure(measure, *, density_g_per_ml=None, grams_per_piece=None)`:
    - Mass → exact grams (`status='exact'`, reason `mass`).
    - Volume → included with `estimated=True`; default 1 g/mL (`volume_default_density`) or explicit density (`volume_density`), still estimated.
    - Count (`pcs`) → requires `grams_per_piece`, then `estimated=True` (`count_piece_weight`); otherwise unmapped (`count_without_piece_weight`).
    - Unparseable (`unparsed`) and unknown units (`unknown_unit`) → unmapped.
  - `lookup_nutrition(names, *, client=None)`:
    - Normalizes/dedupes names with `normalize_name`; returns dict keyed by normalized name with `{name, normalized_name, matched, source, fdc_id, nutrients, reason}`.
    - Reads `NutritionCache` for all names in one query; cache hits need no client/key.
    - Misses: `search_foods` per normalized name (`page_size=5`), select first candidate with usable kcal (skips kJ-only), then one batch `get_foods` call for all unique selected IDs; successful matches saved with `update_or_create`; unmatched are not cached.
    - Lazy `USDAClient`: created only for misses, closed in `finally` when owned; caller-supplied client is left open.
  - `calculate_recipe_nutrition(ingredients, *, servings=1, client=None, densities=None, grams_per_piece=None)`:
    - Resolves measures first; only mapped-measure ingredients are sent to USDA.
    - Returns `{servings, totals, per_serving, estimated, unmapped, ingredients}`; per-ingredient entries include `status` (`exact`/`estimated`/`unmapped`), `reason`, `quantity`, `unit`, `grams`, `fdc_id`, `source`, `nutrients_per_100g`, `contribution`.
    - Estimated ingredients are included in totals; unmapped ingredients are excluded and listed in `unmapped` with reasons. Optional `densities`/`grams_per_piece` maps are keyed by normalized name. Inputs are not mutated.
- `backend/services/tests/` — **146 total tests** (17 pantry + 129 services):
  - `test_units.py` — 27 tests
  - `test_diff.py` — 21 tests
  - `test_themealdb.py` — 20 tests
  - `test_usda.py` — 24 tests
  - `test_nutrition.py` — 37 tests
- Saved fixtures (tests need **no key and no network**):
  - `themealdb_filter_chicken_breast.json`, `themealdb_filter_garlic.json`, `themealdb_lookup_52772.json`, `themealdb_lookup_edge_slots.json`
  - `usda_search_chicken.json`, `usda_search_soy_sauce.json`, `usda_foods_batch.json`, `usda_foods_kj_only.json`

### M2 verification status

- `manage.py test`: 146/146 OK.
- `manage.py check`: no issues. `makemigrations --check --dry-run`: no changes.
- Live smoke checks (manual, network):
  - TheMealDB: search for `["chicken breast", "garlic"]` returned 3 candidates; 2 matched both; recipe `53466` returned 15 ingredients and 14 instruction lines.
  - USDA FDC with public `DEMO_KEY`: `search_foods("chicken breast")` returned `2759004` (100.0 kcal) and `171515` (263.0 kcal); batch `get_foods([171077, 2759004, 174277])` returned clean per-100 g nutrients.
  - Local `.env`: `USDAClient()` with the real `USDA_API_KEY` initialized successfully and a live `search_foods("chicken breast", page_size=1)` returned `2759004` (100.0 kcal). (Placeholder keys still fail fast with `USDAConfigError`, covered by tests.)
- Reviewer subagent: **Approved** — no critical issues, security concerns, or spec violations. Folded in the low-risk review fixes before commit: explicit tests + docs that USDA errors (`USDARateLimitError`, `USDAConfigError`) propagate without partial cache writes; TheMealDB `search_by_ingredients` rejects bare strings/bytes with `TypeError`; non-finite float overflow guard in `_clean_food_nutrients`; `lookup_nutrition` rejects Mapping input; extra tests for duplicate ingredient names, two names sharing an FDC ID (batch dedupe), overflowing macros, and missing-key propagation. Deferred suggestions are listed under Open minor items.
- No model or migration changes in M2; local dev DB sample data untouched.

## Decisions and conventions established

- Add dependencies only in the milestone that first uses them: DRF in M5; OpenAI-compatible Python SDK in M3; `mcp` in M4. Pin explicit versions in `backend/requirements.txt`.
- AGENTS.md rule: `httpx` or `requests` must be pinned explicitly in `requirements.txt` (MCP Python SDK v2 does not install httpx automatically).
- Quantities use `DecimalField(max_digits=8, decimal_places=2)`; `PantryItem.__str__` trims trailing zeros and treats unit as optional.
- JSON fields use `default=list` / `default=dict` (never shared mutable defaults).
- `GroceryList.recipe` FK is `CASCADE` with `related_name='grocery_lists'`.
- `NutritionCache.normalized_name` is `unique=True` (the cache key).
- `docs/spec.md` is the byte-faithful V4 spec; never rewrite or drop requirements.
- (M2) External clients accept injectable `transport`/`timeout` (and explicit `api_key` for USDA); tests use `httpx.MockTransport` + saved fixtures and never require keys or network.
- (M2) USDA `.env` loading uses `load_dotenv(repo_root / '.env', override=False)` so real environment variables win; explicit `api_key` takes precedence; never log/embed keys or full request URLs in error text.
- (M2) USDA energy selection is kcal-only, priority nutrient ID 1008 → 2047 → 2048 → other kcal; kJ rows are always ignored; missing kcal stays `None`; macros missing default to `0.0`.
- (M2) HTTP 429 raises `USDARateLimitError` with parsed numeric `retry_after` (or `None`); no automatic retry.
- (M2) Nutrition math uses `Decimal`; USDA/cache values are per 100 g; `lookup_nutrition` is cache-first, dedupes by `normalize_name`, uses search then one batch `get_foods` for misses, saves only usable matches, and never caches unmatched foods.
- (M2) Volume-based recipe nutrition is included but always flagged `estimated` (default 1 g/mL, or explicit density); count measures require an explicit `grams_per_piece` and are estimated; unparseable/unknown/unmatched ingredients are excluded and reported in `unmapped` with reasons.

## Next: Milestone 3 — Single Agent Loop (spec §9)

**Scope:** Implement `backend/agent/llm_client.py` (swappable OpenAI-compatible adapter) targeting local Qwen3 VL 8B and a standalone `backend/agent/agent_loop.py` script that processes `tool_calls`, runs recipe/nutrition tools, and validates JSON output in Python.

**Completion criterion:** prints valid structured JSON referencing a real meal ID, owned list, grocery list, and macros.

Rules to honor (spec §5, §7, §10 + AGENTS.md):

- `backend/agent/llm_client.py` reads `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` from `.env`; fail fast if `LLM_API_KEY` is empty; pass `api_key` explicitly so the SDK never silently falls back to `OPENAI_API_KEY`. Placeholder `local` is acceptable for the local Qwen3 VL 8B server.
- OpenCode is only for writing code, never inside the app.
- Add the OpenAI-compatible Python SDK dependency in M3 only and pin it; tests must mock LLM HTTP and require no key/network.
- The agent loop must use real tool calls with deterministic Python helpers:
  - Recipes: `services.themealdb.TheMealDBClient` (single-ingredient filter calls + ranked candidates + lookup details).
  - Diff: `services.diff.diff_ingredients`.
  - Nutrition: `services.nutrition.calculate_recipe_nutrition` / `lookup_nutrition` (cache-first, per-serving totals, flags for estimated/unmapped).
  - Never ask the LLM to invent recipes, perform unit conversions, diff groceries, or add calories in text.
- Trim external context (compact tool outputs) for the local 8B model; validate every tool-call argument and final JSON schema in Python with bounded retry or clear error fallback.
- Only create files needed for M3 (`backend/agent/`); MCP server comes in M4.
- Before moving on: run `manage.py test`, run the reviewer subagent, update this notes file, commit, push.

### Existing pieces ready for M3

- `TheMealDBClient`: `filter_by_ingredient`, `search_by_ingredients`, `get_recipe`.
- `diff_ingredients(recipe_ingredients, pantry_items)`.
- `lookup_nutrition(names, client=None)` and `calculate_recipe_nutrition(ingredients, servings=..., client=...)`.
- Note: the real `USDA_API_KEY` is set in local `.env` and `USDAClient()` works live (verified); tests still inject fakes/mocks and need no key or network.

## Later milestones (quick reminder)

- **M4:** `backend/mcp_server/server.py` using `from mcp.server import MCPServer` (never legacy `FastMCP`) + in-memory MCP tests; only split recipe/nutrition subagents after the single loop is reliable.
- **M5:** DRF endpoints (`/api/pantry/`, `/api/suggest-meal/`, `/api/recipes/`) + React frontend.
- **M6:** 10–15 eval cases + `run_evals.py` recording `EvalRun`, OpenRouter swap, Docker Compose, `README.md`.

## Open minor items

- Local `.env` has a real `USDA_API_KEY` set (git-ignored, never commit it). LLM `.env` values (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`) are still placeholders until M3.
- `usda.py` parses numeric `Retry-After` values only; HTTP-date `Retry-After` and `X-RateLimit-*` headers are not parsed/exposed yet (optional follow-up for smarter backoff in M3/M4).
- `nutrition.py` totals/per-serving values are `Decimal` (not JSON-ready) — M3/M5 must convert/round before putting them in MCP/API/JSONField output. The module also imports `NutritionCache` at import time, so a standalone M3 script must configure Django (`DJANGO_SETTINGS_MODULE=config.settings; django.setup()`) before importing it.
- Local `.gitignore` has an uncommitted edit adding `.vscode/settings.json` (left untouched by the milestone wrap-up).
- Global git identity is broken (`user.name==`, `user.email==`); fixed per-repo only — ask before changing global config.
- No `README.md` yet (planned M6).
- The user's `runserver` may still be running in their own terminal on port 8000; stop it with `Ctrl+C` if needed.
- `.opencode/agents/reviewer.md` is committed and available in new chats in this repo.
