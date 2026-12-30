# **MashChef: Project Specification**

Application Target: Version 1 \| Specification Revision: V4 \| Last Updated: December 30, 2026

| Field | Details   |
| :---- | :---- |
| **Summary** | You enter what is in your fridge, and the app returns a real recipe, estimated nutrition facts, and a grocery list of missing ingredients. |
| **Release Target** | Version 1 (full-stack web application with agent backend and automated evaluation suite) |
| **Core Stack** | React, Python (3.11+), Django, Django REST framework, OpenAI-compatible Python SDK, MCP Python SDK (v2), Docker |
| **Inference & Cost Model** | Free local model (Qwen3 VL 8B) during development, transitioning to pay-as-you-go OpenRouter API credits once the app runs end-to-end. Recipe and nutrition data use free developer APIs. |

## **1\. Project Overview**

MashChef is a web application that helps users turn ingredients they already have into a practical meal plan. It solves a common everyday problem in a way anyone can understand immediately, while using a clean full-stack architecture and a real AI agent workflow on the backend.

The language model never invents recipes or estimates nutrition math on its own. External APIs supply verified recipes and nutrition records, while Python code performs ingredient matching, missing-item diffs, and calorie and macro calculations. All model calls sit behind a single swappable OpenAI-compatible client adapter so development runs locally on Qwen3 VL 8B and switches cleanly to OpenRouter via environment variables later.

## **2\. User Flow and Version 1 Scope**

### **User Flow**

> 1. The user adds, edits, or deletes ingredients currently in their pantry.  
> 2. The user optionally selects filters such as dietary preference, category, or serving count.  
> 3. The user clicks a button to request a meal suggestion.  
> 4. The application displays a real recipe with step-by-step instructions, ingredients already on hand, a grocery list of missing items, and estimated nutrition per serving.  
> 5. The user saves the recipe and grocery list to review later.

### **Version 1 Deliverables**

> * Full pantry management (add, edit, delete items) backed by a database.  
> * Complete request flow from React frontend through Django REST API to the agent backend and back.  
> * Swappable OpenAI-compatible LLM adapter supporting local Qwen3 VL 8B during development and OpenRouter once deployed or ready for hosted inference.  
> * Single tool-calling agent loop as the core baseline, structured cleanly so specialized subagents can be split out after the baseline passes reliably.  
> * Real recipe lookup through TheMealDB V1 API (no fabricated meals).  
> * Deterministic missing-ingredient comparison and nutrition totals calculated in Python using USDA FoodData Central V1 data.  
> * Saved recipes and linked grocery lists stored in the database.  
> * Local MCP server exposing core pantry, recipe, and nutrition tools cleanly outside Django views.  
> * Automated unit tests and an evaluation script running a fixed set of 10 to 15 pantry test cases to compare local Qwen3 VL 8B against OpenRouter.  
> * Docker setup for running the application consistently.

**Out of scope for Version 1:** User login accounts, barcode scanning, photo or image-based fridge scanning (text input only in Version 1), live streaming progress updates in the UI, recipe ratings, and multi-day meal planning.

## **3\. Tech Stack and Implementation Notes**

| Layer | Technology | Role   |
| :---- | :---- | :---- |
| **Frontend** | React | User interface for pantry management, meal filters, recipe display, nutrition summary, and saved lists. |
| **Backend** | Python (3.11+) and Django | Data models, migrations, admin panel, input handling, and application settings. Python 3.11 or newer satisfies MCP Python SDK v2 requirements. |
| **REST API** | Django REST framework | Serializers, request validation, and JSON endpoints consumed by React. |
| **Database** | SQLite (local) / PostgreSQL (production) | Stores pantry items, saved recipes, grocery lists, nutrition cache, and evaluation logs. |
| **LLM Client & Models** | OpenAI-compatible Python SDK (local Qwen3 VL 8B / OpenRouter) | Wrapped inside one adapter (agent/llm\_client.py) configured via LLM\_BASE\_URL, LLM\_API\_KEY, and LLM\_MODEL in .env. Runs locally against Qwen3 VL 8B during build and swaps to OpenRouter (base URL https\://openrouter.ai/api/v1 and a provider-prefixed model slug) once the app works. Validate that LLM\_API\_KEY is non-empty and pass api\_key explicitly to avoid silent fallback to OPENAI\_API\_KEY. |
| **Tool Protocol** | Official MCP Python SDK (v2) | Standardized tool interface separating backend data calls from Django views and agent loops. Import MCPServer from mcp.server (not legacy FastMCP imports from older tutorials), and pin HTTP client libraries (such as httpx or requests) explicitly in requirements.txt since v2 no longer installs httpx automatically. |
| **Recipe API** | TheMealDB V1 API | Free recipe search and meal detail lookups during development and educational use. |
| **Nutrition API** | USDA FoodData Central V1 API | Public domain nutrient lookup data using a free developer key stored in environment variables. |
| **Deployment** | Docker and Docker Compose | Packages services for repeatable local startup and cloud hosting. |

## **4\. System Architecture**

The system is divided into five clear layers so web handling, model provider access, AI orchestration, tool calls, and external integrations stay separate and easy to test independently.

### **Layered Architecture View**

| Layer | Main Components | Responsibility and Boundary   |
| :---- | :---- | :---- |
| **1\. Presentation** | React Web App | Collects pantry items and filters, sends JSON requests to the REST API, and renders recipes, nutrition cards, and grocery lists. |
| **2\. Backend API** | Django and Django REST framework | Validates incoming payloads, manages database CRUD operations, calls the agent loop, and returns structured JSON. |
| **3\. Agent Layer** | Single Agent Loop, LLM Client Adapter (llm\_client.py), Skills Files (plus post-baseline subagents) | Reads tool\_calls from the model, executes requested tools via Python, validates tool arguments and output JSON schema, and isolates provider calls. Starts as one loop for reliability on an 8B local model; splits into Recipe and Nutrition subagents after the single loop works reliably. |
| **4\. Tool & Service Layer** | MCP Server (MCPServer) and Python Helper Services | Wraps recipe and nutrition API clients, cleans raw JSON responses, diffs pantry vs. recipe items, and calculates exact nutrition math. |
| **5\. Data & External** | Database, Local/OpenRouter LLM Endpoint, TheMealDB V1, USDA FoodData Central V1 | Persists user pantry state, saved meals, cached nutrients, and eval runs. Supplies inference plus grounded external recipe and food composition records. |

### **End-to-End Request Lifecycle (POST /api/suggest-meal/)**

| Step | Path | Action and Output   |
| :---- | :---- | :---- |
| **1** | React to Django API | Sends optional meal filters (diet, category, servings). Django validates input and loads current pantry records from the database. |
| **2** | Django API to Agent Loop | Passes the pantry list, filters, and output schema rules to agent/agent\_loop.py, which calls the LLM through agent/llm\_client.py. |
| **3** | Agent Loop to Recipe Tools | Parses model tool\_calls, validates arguments in Python, queries TheMealDB V1 via MCP tools, strips raw noise, returns compact candidate meals, and fetches full details for the chosen meal ID. |
| **4** | Agent Loop to Nutrition & Diff | Runs Python diff logic to split owned vs. missing items, checks NutritionCache first then USDA V1 for misses, and sums exact calories and macros in Python. |
| **5** | Validation to Django API | Validates final JSON fields (real recipe ID, instructions, owned list, grocery list, per-serving nutrition totals) in Python, with a single retry or clear error fallback if malformed. |
| **6** | Django API to React | Returns the validated JSON payload for display. The user may optionally save the recipe and grocery list to the database. |

### **Repository Structure**

mashchef/  
  AGENTS.md               \# Persistent coding rules loaded automatically by OpenCode  
  README.md  
  docker-compose.yml  
  .env.example            \# Key names only (real .env stays untracked in .gitignore)  
  docs/  
    spec.md               \# Repo copy of this specification (no personal details)  
  backend/  
    manage.py  
    requirements.txt  
    config/               \# Django settings, urls, wsgi  
    pantry/               \# Models, admin, serializers, views, unit tests  
    services/             \# API clients (themealdb.py, usda.py)  
                          \# and Python math helpers (diff.py, units.py, nutrition.py)  
    agent/  
      llm\_client.py       \# Swappable OpenAI-compatible client (Qwen3 VL 8B / OpenRouter)  
      agent\_loop.py       \# Single tool-calling agent loop (built first)  
      skills/             \# Reusable Markdown rules (normalization, schema)  
    mcp\_server/  
      server.py           \# Local MCP server using from mcp.server import MCPServer  
      tests/              \# In-memory MCP tool tests  
    evals/  
      cases.json          \# Fixed 10 to 15 pantry test scenarios  
      run\_evals.py        \# Automated evaluation runner comparing local vs. OpenRouter  
  frontend/               \# React web application

Note: Create files milestone by milestone rather than creating empty placeholders for later milestones upfront. Dedicated recipe\_agent.py and nutrition\_agent.py modules are added only if splitting out subagents after the single agent loop passes reliably.

## **5\. AI Agent Design**

### **Agent Roles and Ownership**

| Component | Model / Runtime | Primary Responsibility | Output   |
| :---- | :---- | :---- | :---- |
| **LLM Client Adapter** | OpenAI-compatible Python SDK | Reads LLM\_BASE\_URL, LLM\_API\_KEY, and LLM\_MODEL from .env, raises an explicit error if LLM\_API\_KEY is missing, and passes api\_key explicitly so local and hosted providers swap cleanly. | Unified chat completion and tool\_calls objects |
| **Primary Agent Loop (Baseline)** | Local Qwen3 VL 8B (dev) / OpenRouter model (hosted) | Cleans messy pantry names, requests recipe searches via tool\_calls, respects dietary filters, triggers nutrition and diff lookups, and formats the final JSON response. | Validated recipe, owned list, grocery list, and macro summary |
| **Post-Baseline Split (Recipe & Nutrition Subagents)** | Same swappable adapter | Added only after the single loop passes reliably. Separates candidate recipe filtering from grocery and nutrition assembly, allowing different OpenRouter models per role later. | Same validated response contract |
| **Deterministic Helpers** | Plain Python | Handles JSON stripping, tool-argument and output schema validation, pantry set difference, unit normalization, and summing calories, protein, carbs, and fat. | Exact lists, validation errors, and numeric totals |

### **MCP Tool Contracts**

| Tool Name | Input | Behavior and Output   |
| :---- | :---- | :---- |
| get\_pantry\_items | None (current workspace) | Reads stored pantry items and returns normalized names, quantities, and units. |
| search\_recipes\_by\_pantry | List of key ingredients | Calls TheMealDB V1 once per ingredient, ranks overlapping meal IDs, and returns compact candidate summaries. |
| get\_recipe\_details | meal\_id | Fetches full meal record, strips empty or null slots, and returns clean title, instructions, and ingredient pairs. |
| lookup\_nutrition | List of ingredient names | Checks NutritionCache first, calls USDA FoodData Central V1 for misses, saves new entries, and returns kcal, protein, carbs, and fat per standard weight. |

### **Core Agent Design Rules**

> * **Keep math deterministic:** Never ask the LLM to add calories or compute missing grocery items in text. Python performs those calculations from verified inputs.  
> * **Trim external context:** Strip unused URLs, blank ingredient slots, and irrelevant nutrient rows before passing tool responses to the model so local 8B context stays small, fast, and reliable.  
> * **Validate tool arguments and outputs in Python:** Smaller local models can occasionally return invalid tool arguments or malformed JSON. Validate every call input and final JSON response in Python, with a bounded retry or explicit error message.  
> * **Isolate provider calls:** Keep all SDK configuration inside agent/llm\_client.py and pass LLM\_API\_KEY explicitly so switching between local Qwen3 VL 8B and OpenRouter requires editing only .env.  
> * **Separate code bugs from model limitations:** Fix tool schemas, data cleaning, and deterministic helpers first rather than over-tuning prompts around 8B quirks. Run deeper prompt tuning against the fixed evaluation suite after switching to OpenRouter.  
> * **Externalize reusable rules:** Keep ingredient normalization instructions, unit assumptions, and the strict output JSON schema in Markdown files under agent/skills/ instead of hardcoding them across views.  
> * **Fail transparently:** If an ingredient lacks a clear unit conversion or USDA match, mark it clearly as estimated or unmapped rather than inventing exact numbers.

## **6\. Data Model and REST API**

### **Database Schema**

| Model | Fields | Purpose   |
| :---- | :---- | :---- |
| **PantryItem** | id, name, quantity, unit, updated\_at | Stores what the user currently has in the fridge or pantry. |
| **SavedRecipe** | id, external\_recipe\_id, title, source\_name, instructions, ingredients\_json, servings, nutrition\_json, created\_at | Saves chosen meals with instructions and calculated nutrition breakdown. |
| **GroceryList** | id, recipe (ForeignKey to SavedRecipe), items\_json, created\_at | Stores missing items required to cook a saved recipe. |
| **NutritionCache** | id, normalized\_name, fdc\_id, kcal\_per\_unit, protein\_per\_unit, carbs\_per\_unit, fat\_per\_unit, fetched\_at | Caches USDA results locally to cut repeat requests and speed up responses. |
| **EvalRun** | id, run\_date, model\_id, pass\_count, total\_cases, notes | Compares evaluation pass rates across model swaps (local Qwen3 VL 8B baseline vs. OpenRouter runs) using the same test cases. |

### **REST API Endpoints**

| Method | Endpoint | Purpose   |
| :---- | :---- | :---- |
| **GET / POST** | /api/pantry/ | List all pantry items or add a new item. |
| **PATCH / DELETE** | /api/pantry/\<id\>/ | Update quantity or unit, or remove an item. |
| **POST** | /api/suggest-meal/ | Runs the agent pipeline using stored pantry items and optional filters. Returns recipe, owned items, grocery list, and nutrition. |
| **GET / POST** | /api/recipes/ | List saved recipes or save a suggested recipe along with its grocery list. |
| **GET / DELETE** | /api/recipes/\<id\>/ | Retrieve one saved recipe and its grocery list, or delete it. |

## **7\. External API and Model Integrations**

| Service | Access and Limits | Integration Rules   |
| :---- | :---- | :---- |
| **LLM Inference (Local / OpenRouter)** | Local Qwen3 VL 8B server during development (free); OpenRouter pay-as-you-go API key after the app runs. | Configure via LLM\_BASE\_URL, LLM\_API\_KEY, and LLM\_MODEL in .env. Use text-only prompts in Version 1 to keep local latency low. For OpenRouter, set LLM\_BASE\_URL to https\://openrouter.ai/api/v1 and use a provider-prefixed model slug. Never commit paid API keys or expose the backend publicly without basic auth or rate limiting. |
| **TheMealDB V1** | Free developer test key ("1") in the URL path for development and educational use (supporter upgrade required before public app store release). | The V1 filter endpoint accepts one ingredient per request, so query one key ingredient at a time and rank overlapping meal IDs in Python. Call the lookup endpoint by ID for full details and guard against empty or null ingredient fields. |
| **USDA FoodData Central V1** | Free api.data.gov key stored in .env. Monitor rate-limit headers and handle HTTP 429 responses cleanly. | Never commit API keys to source control. Use batch lookup requests for multiple FDC IDs when available, extract Energy in kcal (filtering out kJ entries), protein, carbohydrates, and total fat, and cache results locally. Credit FoodData Central as the public domain data source. |

## **8\. Testing and Evaluation**

### **Unit Tests**

Run with Django's test runner and pytest using mocked HTTP responses so tests remain fast, free, and repeatable:

> * Parsing TheMealDB V1 payloads containing empty or null ingredient fields.  
> * Selecting kcal energy rows instead of kJ rows from USDA FoodData Central V1 responses.  
> * Excluding owned pantry items from the generated grocery list.  
> * Unit conversion edge cases and unknown-unit fallbacks.  
> * LLM client adapter behavior (explicit LLM\_API\_KEY passing, missing-key error check, tool\_calls parsing, and invalid-JSON retry/fallback).  
> * In-memory MCP tool tests against MCPServer.

### **Agent Evaluation Criteria**

An automated script runs the same fixed JSON file of 10 to 15 representative pantry scenarios against local Qwen3 VL 8B (baseline) and later against OpenRouter, saving results to EvalRun for direct comparison:

| Check | Pass Criteria   |
| :---- | :---- |
| **Grounded Recipe** | The agent retrieved a meal via tool call and returned a valid external recipe ID rather than inventing a recipe. |
| **Grocery List Accuracy** | Ingredients already present in the test pantry do not appear on the missing grocery list. |
| **Valid Output Schema** | Response parses cleanly into the exact JSON structure required by the React frontend. |
| **Nutrition Integrity** | Calories and macros match the sum computed in Python from cached or fetched USDA data. |
| **Filter Compliance** | Dietary preferences (such as vegetarian) are respected with no conflicting ingredients. |

## **9\. Development Milestones**

| Milestone | Scope | Completion Criteria   |
| :---- | :---- | :---- |
| **1\. Backend Setup** | Initialize Django project, virtual environment (Python 3.11+), .gitignore, .env.example (including LLM\_BASE\_URL, LLM\_API\_KEY, LLM\_MODEL, and USDA key), and database models. | Migrations apply cleanly and records work in Django admin. |
| **2\. Data Services** | Build Python clients for TheMealDB V1 and USDA V1, JSON cleanup, pantry diffing, and nutrition math helpers. | Unit tests pass using saved sample JSON payloads. |
| **3\. Single Agent Loop** | Implement agent/llm\_client.py targeting local Qwen3 VL 8B and a standalone agent/agent\_loop.py script that processes tool\_calls, runs recipe/nutrition tools, and validates JSON output in Python. | Prints valid structured JSON referencing a real meal ID, owned list, grocery list, and macros. |
| **4\. MCP Server (and Subagent Split)** | Expose tools via MCPServer and verify in-memory tests. Only split the single loop into dedicated Recipe and Nutrition subagents after the single loop passes reliably. | In-memory MCP tests pass and an end-to-end MCP-backed run returns recipe, grocery list, and macros. |
| **5\. API and React UI** | Implement DRF endpoints and connect a React interface for pantry edits, suggestions, and saved lists. | Complete user flow works in the browser from fridge input to saved meal. |
| **6\. Evals, OpenRouter Swap & Docker** | Add the automated 10 to 15 case eval runner, capture the local Qwen3 VL 8B baseline in EvalRun, swap .env to OpenRouter to rerun the same cases, add Docker Compose, and write README.md. | App starts with one Docker Compose command and EvalRun records both local and OpenRouter results. |

## **10\. Implementation Conventions**

> * **MCP Python SDK v2 import and dependencies:** Requires Python 3.11+. Always use from mcp.server import MCPServer (rather than legacy FastMCP imports found in older examples), and pin httpx or requests explicitly in requirements.txt because mcp v2 no longer installs httpx automatically.  
> * **Explicit API key binding:** Inside agent/llm\_client.py, read LLM\_BASE\_URL, LLM\_API\_KEY, and LLM\_MODEL from environment variables, fail fast if LLM\_API\_KEY is empty, and pass api\_key explicitly to the client constructor so the SDK never falls back silently to OPENAI\_API\_KEY. (Use a placeholder string such as local for local Qwen3 VL 8B servers that ignore keys.)  
> * **Milestone-scoped changes:** Only create and modify files needed for the current milestone; verify tests pass and commit to Git before moving to the next milestone.  
> * **Repository instructions:** Store concise project conventions, test commands, and active milestone scope in AGENTS.md at the repository root so coding tools load them automatically.