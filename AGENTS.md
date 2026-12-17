# AGENTS.md
Guidance for coding agents working on **fyi-docs-mcp-python** (`fyimcp`).
## Project
Remote **MCP server** for **FYI Docs** (DMS) for Somerset Accountancy Services. Python + Azure Functions (HTTP triggers), deployed on Azure Functions from GitHub.
## Stack
| Piece | Choice |
|-------|--------|
| Runtime | Python 3.10+ |
| Language | Python (strict typing) |
| MCP SDK | `mcp>=1.6.0,<2.0.0` (FastMCP v1) |
| Transport | Streamable HTTP via `FastMCP.streamable_http_app()` |
| HTTP | `httpx` async client |
| FYI HTTP | `httpx` async client |
| Validation | Pydantic v2 + pydantic-settings |
| Hosting | Azure Functions (GitHub-connected) |
## What has been done
1. Git + Python scaffold; GitHub remote `origin` → `https://github.com/bruce212/fyi-mcp.git`
2. Azure Functions documented as deploy target
3. **v1 implementation** of the FYI Docs MCP server:
   - FYI client (`fyi_docs_mcp/client.py`) with regional base URLs and required headers
   - Tools: `search_documents`, `search_clients`, `list_jobs`, `list_tasks`, `list_cabinets`, `fyi_raw_list`, `check_fyi_connection`, `find_client_documents`, `get_document_content`, `get_document_file`, `find_all_client_documents`, `refresh_document_index`
   - Streamable HTTP on `/api/mcp`, health on `/api/health`
   - `host.json`, `requirements.txt`, `local.settings.json.example`
   - Fail-fast config via Pydantic; summarised/redacted tool responses
## Conventions
- Prefer Python (`pip install`, `python -m pytest`) over npm/node.
- Secrets only in `local.settings.json` (local) or Azure Function App Settings — never commit.
- Entry: `functions/http_trigger/__init__.py` (ASGI handler). MCP registration: `fyi_docs_mcp/server.py`.
- Document new tools and env vars in `README.md` when you add them.
- v1 is **read-only** (list/search only). Do not add upsert/write without an explicit product decision.
### Git: commit every step
- **After every meaningful change, create a git commit.** Do not batch multiple unrelated steps into one commit.
- Commit when a discrete unit of work is done — before moving on to the next step.
- Prefer small, focused commits with clear messages that explain *why*.
- Never leave finished work uncommitted at the end of a task or session.
- Do not commit secrets, `local.settings.json` files, or credentials.
- Push to `origin` when the user asks, or when finishing deploy-relevant work for Azure Functions.
## Deployment (Azure Functions)
- Linked to GitHub; pushes to the connected branch deploy via GitHub Actions.
- Start: Azure Functions Python worker runs ASGI app from `functions/http_trigger/mcp_asgi.py`
- Health: `GET /api/health` (public)
- MCP URL: `https://<function-app>.azurewebsites.net/api/mcp` (requires API key)
- Set `FYI_ACCESS_ID`, `FYI_ACCESS_SECRET`, `FYI_REGION`, `MCP_API_KEY` in Azure Function App Settings.
## FYI API notes
- Docs: https://developers.fyi.app/
- List pattern: `POST {base}/{resource}` with body  
  `{ metadata: { action: { value: "list" }, data: { page, per_page, ...filters } } }`
- Headers: `x-fyi-access-id`, `x-fyi-access-secret`; optional `x-fyi-application-id`, `x-api-user`
- Clients = entities → resource `entity`
- UK prod base: `https://api-eu-west-2.fyi.app/external`
- AU prod base: `https://api-ap-southeast-2.fyi.app/external`
## Commands
```bash
# Local development
pip install -r requirements.txt
cp local.settings.json.example local.settings.json
# Edit local.settings.json with your FYI credentials
func start

# Run type checks
pip install mypy ruff
mypy fyi_docs_mcp
ruff check fyi_docs_mcp

# Deploy (via GitHub Actions)
git push origin main
```
PATH note (Windows): ensure Python and Azure Functions Core Tools (`func`) are on PATH.