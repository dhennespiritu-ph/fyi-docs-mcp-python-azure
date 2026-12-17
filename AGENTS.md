# AGENTS.md
Guidance for coding agents working on **fyi-docs-mcp-python** (`fyimcp`).
## Project
Remote **MCP server** for **FYI Docs** (DMS) for Somerset Accountancy Services. Python + FastMCP, Streamable HTTP, deployed on Azure Functions from GitHub.
## Stack
| Piece | Choice |
|-------|--------|
| Runtime | Python 3.11+ |
| Language | Python (type hints, pydantic) |
| MCP SDK | `mcp` (FastMCP) |
| Transport | Streamable HTTP (stateless) |
| HTTP | `httpx` (async) |
| FYI HTTP | `httpx` native async |
| Validation | Pydantic v2 |
| PDF Extraction | `unpdf` |
| Hosting | Azure Functions (GitHub-connected) |
## What has been done
1. Git + Python scaffold; GitHub remote `origin` → `https://github.com/dhennespiritu/fyi-docs-mcp.git`
2. Azure Functions documented as deploy target
3. **v1 implementation** of the FYI Docs MCP server:
   - FYI client (`fyi_mcp/client.py`) with regional base URLs and required headers
   - Tools: `search_documents`, `search_clients`, `list_jobs`, `list_tasks`, `list_cabinets`, `fyi_raw_list`, `check_fyi_connection`
   - Client tools: `find_client_documents`, `find_all_client_documents`
   - Document tools: `get_document_content`, `get_document_file`
   - Index tools: `get_document_index_status`, `refresh_document_index`
   - Streamable HTTP on `/api/mcp`, health on `/api/health`
   - `host.json`, `Dockerfile`, `.env.example`, `railway.toml`
   - Fail-fast config via Pydantic; summarised/redacted tool responses
## Conventions
- Prefer `pip install -r requirements.txt` for dependencies.
- Secrets only in `.env` (local) or Azure Function App settings — never commit.
- Entry: `function_app.py`. MCP registration: `fyi_mcp/server.py`.
- Document new tools and env vars in `README.md` when you add them.
- v1 is **read-only** (list/search only). Do not add upsert/write without an explicit product decision.
### Git: commit every step
- **After every meaningful change, create a git commit.** Do not batch multiple unrelated steps into one commit.
- Commit when a discrete unit of work is done — before moving on to the next step.
- Prefer small, focused commits with clear messages that explain *why*.
- Never leave finished work uncommitted at the end of a task or session.
- Do not commit secrets, `.env` files, or credentials.
- Push to `origin` when the user asks, or when finishing deploy-relevant work for Azure Functions.
## Deployment (Azure Functions)
- Linked to GitHub; pushes to the connected branch deploy.
- Start: `python -m azure.functions host start` (or `func start` locally)
- Health: `GET /api/health`
- MCP URL: `https://<function-app>.azurewebsites.net/api/mcp`
- Listen on `process.env.PORT` (handled by Functions runtime).
- Set `FYI_ACCESS_ID`, `FYI_ACCESS_SECRET`, `FYI_REGION`, `MCP_API_KEY` in Function App settings.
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
pip install -r requirements.txt
func start              # local development
python -m pytest        # run tests (when added)
```
PATH note (Windows): ensure Python and Azure Functions Core Tools are on PATH.