# FYI Docs MCP Server (Python) for Azure Functions

A Model Context Protocol (MCP) server for **FYI Docs** (Document Management System) built with Python and deployed on Azure Functions.

## Features

- **10 MCP Tools** for searching and retrieving FYI data:
  - `search_documents` - Search documents with filters
  - `search_clients` - Search clients (entities)
  - `list_jobs` - List jobs
  - `list_tasks` - List tasks
  - `list_cabinets` - List filing cabinets
  - `check_fyi_connection` - Verify FYI API connectivity
  - `fyi_raw_list` - Generic list against any FYI resource
  - `find_client_documents` - Find all documents for a client/group with year filtering
  - `get_document_content` - Extract text from PDF/text documents
  - `get_document_file` - Download document files (base64 up to 10MB)
  - `find_all_client_documents` - Search persistent document index
  - `refresh_document_index` - Rebuild document index

- **Security**: API key authentication (Bearer token or `x-api-key` header)
- **Deployment**: Azure Functions (HTTP triggers) - no containers needed
- **Runtime**: Python 3.10+

## Quick Start

### Prerequisites

- Python 3.10+
- Azure Functions Core Tools (`func`)
- FYI API credentials (Access ID, Access Secret)

### Local Development

```bash
# Clone and navigate
cd fyi-docs-mcp-python

# Create virtual environment
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy and configure local settings
cp local.settings.json.example local.settings.json
# Edit local.settings.json with your FYI credentials

# Start local Azure Functions host
func start
```

The server will be available at:
- `http://localhost:7071/api/` - Server info
- `http://localhost:7071/api/health` - Health check
- `http://localhost:7071/api/mcp` - MCP endpoint (requires API key)

### Configuration

| Variable | Required | Description |
|----------|----------|-------------|
| `FYI_ACCESS_ID` | Yes | FYI Custom App Access ID |
| `FYI_ACCESS_SECRET` | Yes | FYI Custom App Access Secret |
| `FYI_REGION` | No | Region: `uk`, `au`, `anz` (default: `uk`) |
| `MCP_API_KEY` | Yes | Shared secret for `/mcp` endpoint (min 16 chars) |
| `FYI_APPLICATION_ID` | No | FYI Application ID |
| `FYI_API_USER` | No | API user email (for acting as user) |
| `FYI_BASE_URL` | No | Override base URL |
| `FYI_INDEX_PATH` | No | Path for document index (default: `./data/fyi-document-index.json`) |

### Azure Functions Deployment

1. Create an Azure Function App (Python 3.11, Consumption or Premium plan)
2. Configure Application Settings in Azure Portal with the variables above
3. Deploy via GitHub Actions (configure `AZURE_CREDENTIALS` and `AZURE_FUNCTIONAPP_PUBLISH_PROFILE` secrets)

Or deploy manually:
```bash
func azure functionapp publish <FUNCTION_APP_NAME>
```

## MCP Client Configuration

Configure your MCP client to connect to the deployed endpoint:

```json
{
  "mcpServers": {
    "fyi-docs": {
      "url": "https://<your-function-app>.azurewebsites.net/api/mcp",
      "headers": {
        "Authorization": "Bearer <MCP_API_KEY>"
      }
    }
  }
}
```

## Available Tools

### search_documents
Search and list documents with filters:
```json
{
  "query": "annual report",
  "entity_id": "12345",
  "cabinet_id": "67890",
  "job_id": "11111",
  "status": "Approved",
  "page": 1,
  "per_page": 25
}
```

### search_clients
Search clients (entities):
```json
{
  "query": "Smith",
  "email": "john@example.com",
  "status": "Active",
  "page": 1,
  "per_page": 25
}
```

### find_client_documents
Find all documents for a client or client group:
```json
{
  "entity_id": "12345",
  "group_id": "67890",
  "year": "2026",
  "this_client_only": false
}
```

### get_document_content
Extract text from a document:
```json
{
  "document_id": "uuid-here",
  "from_page": 1,
  "to_page": 5,
  "max_chars": 40000,
  "include_text": true
}
```

### get_document_file
Download a document file:
```json
{
  "document_id": "uuid-here",
  "include_base64": false
}
```

## Document Index

The `find_all_client_documents` and `refresh_document_index` tools use a local JSON file for persistence. For production Azure Functions deployment, replace with Azure Blob Storage (see `azure-storage-blob` in optional dependencies).

## Architecture

```
functions/
├── http_trigger/     # /api/mcp - MCP Streamable HTTP endpoint
├── health/           # /api/health - Public health check
└── root/             # /api/ - Server info

fyi_docs_mcp/
├── config.py         # Pydantic settings management
├── client.py         # Async FYI API client (httpx)
├── types.py          # Pydantic models
├── server.py         # FastMCP server creation
├── tools/            # MCP tool implementations
└── utils/response.py # Response formatting utilities
```

## License

Internal use - Somerset Accountancy Services.