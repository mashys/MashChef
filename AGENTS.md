# AGENTS.md

Full project spec lives in `docs/spec.md` — read it when needed for a milestone.

## Core Rules
- Stack: Python 3.11+, Django + DRF, React.
- MCP Python SDK v2: use `from mcp.server import MCPServer` (never legacy `FastMCP`).
- Pin `httpx` or `requests` explicitly in `requirements.txt`.

## App LLM Rule
- In `backend/agent/llm_client.py`, read `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` from `.env`.
- Fail fast if `LLM_API_KEY` is empty, and pass `api_key` explicitly.
- Local Qwen3 VL 8B for dev; OpenRouter later.
- OpenCode is only used to write code, never inside the app.

## Workflow
- Only create/edit files needed for the active milestone — no empty placeholders for later milestones.
- Run tests before moving on.
- Never commit `.env` or real keys.

## Current Active Milestone
- Milestone 1: Backend Setup.
