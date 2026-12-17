# FYI Docs MCP Server (Python)

MCP server for FYI Docs (Document Management System) — Streamable HTTP on Azure Functions with Python.

## Features

- **Streamable HTTP Transport** — Stateless MCP over HTTP
- **Azure Functions Ready** — Deploy to Azure Functions with minimal configuration
- **FYI API Integration** — Full support for FYI External API
- **Document Search & Retrieval** — Search, list, and download documents
- **Client Document Discovery** — Find all documents for a client
- **Content Extraction** — Extract text from PDFs and text files
- **Document Index** — Background catalogue for fast client document lookups
- **API Key Authentication** — Secure access with API keys

## Tools

| Tool | Description |
|------|-------------|
| `search_documents` | Search FYI document records with filters |
| `search_clients` | Search FYI client/entity records |
| `list_jobs` | List FYI jobs with filters |
| `list_tasks` | List FYI tasks with verification |
| `list_cabinets` | List FYI filing cabinets |
| `check_fyi_connection` | Check FYI API connection |
| `fyi_raw_list` | Diagnostic raw list for approved resources |
| `find_client_documents` | Find documents linked to client jobs |
| `find_all_client_documents` | Find all client documents using saved index |
| `get_document_content` | Extract text from documents |
| `get_document_file` | Download original document files |
| `get_document_index_status` | Check document index status |
| `refresh_document_index` | Refresh or rebuild document index |

## Quick Start

### Local Development

```bash
# Install dependencies
pip install -r requirements.txt

# Copy and configure environment
cp .env.example .env
# Edit .env with your FYI credentials

# Run locally with Azure Functions Core Tools
func start
```

### Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `FYI_ACCESS_ID` | Yes | FYI API Access ID |
| `FYI_ACCESS_SECRET` | Yes | FYI API Access Secret |
| `FYI_REGION` | No | Region: `uk`, `au`, `anz` (default: `uk`) |
| `FYI_APPLICATION_ID` | No | Optional application ID |
| `FYI_API_USER` | No | Optional API user (email) |
| `FYI_BASE_URL` | No | Override base URL |
| `MCP_API_KEY` | Yes | Shared secret for MCP access (min 16 chars) |
| `MCP_ALLOWED_ORIGINS` | No | Comma-separated allowed CORS origins |
| `AzureWebJobsStorage` | Yes (Azure) | Azure Storage connection string |

### Azure Functions Deployment

1. **Create Function App** in Azure Portal
2. **Configure Application Settings** with environment variables above
3. **Deploy** using VS Code Azure Functions extension or GitHub Actions

```bash
# Using Azure CLI
az functionapp deployment source config-zip \
  --resource-group myResourceGroup \
  --name myFunctionApp \
  --src function.zip
```

### Docker Deployment

```bash
# Build
docker build -t fyi-docs-mcp .

# Run locally
docker run -p 80:80 --env-file .env fyi-docs-mcp
```

### Railway Deployment

Connected to GitHub — pushes to main branch auto-deploy.

```toml
# railway.toml configured for Docker deployment
```

## FYI API Notes

- **Base URLs:**
  - UK: `https://api-eu-west-2.fyi.app/external`
  - AU/ANZ: `https://api-ap-southeast-2.fyi.app/external`
- **Authentication:** `x-fyi-access-id` + `x-fyi-access-secret` headers
- **List Pattern:** `POST {base}/{resource}` with `{metadata: {action: {value: "list"}, data: {...}}}`

## Project Structure

```
fyi_mcp/
├── config.py          # Configuration management
├── client.py          # FYI HTTP client
├── types.py           # Type definitions
├── response.py        # Response utilities
├── server.py          # MCP server setup
├── tools/
│   ├── documents.py       # Document search
│   ├── clients.py         # Client search
│   ├── jobs.py            # Job listing
│   ├── tasks.py           # Task listing
│   ├── cabinets.py        # Cabinet listing
│   ├── connection.py      # Connection check & raw list
│   ├── client_documents.py # Client document finder
│   ├── document_content.py # Text extraction
│   ├── document_file.py    # File download
│   └── document_index.py   # Background document index
function_app.py      # Azure Functions entry point
host.json            # Functions configuration
requirements.txt     # Python dependencies
Dockerfile           # Container configuration
railway.toml         # Railway deployment
.env.example         # Environment template
```

## Security

- All credentials stored in environment variables only
- API key authentication on `/api/mcp` endpoint
- CORS configurable via `MCP_ALLOWED_ORIGINS`
- No secrets in code or logs
- Read-only operations (v1)

## License

Internal use — Somerset Accountancy Services