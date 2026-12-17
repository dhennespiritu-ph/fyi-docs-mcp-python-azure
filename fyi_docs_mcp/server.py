"""MCP Server creation and tool registration."""

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .client import FyiClient
from .config import get_config
from .tools.cabinets import list_cabinets
from .tools.client_documents import find_client_documents
from .tools.clients import search_clients
from .tools.connection import check_fyi_connection, fyi_raw_list
from .tools.document_content import get_document_content
from .tools.document_file import get_document_file
from .tools.document_index import (
    find_all_client_documents,
    refresh_document_index,
)
from .tools.documents import search_documents
from .tools.jobs import list_jobs
from .tools.tasks import list_tasks

SERVER_NAME = "fyi-docs-mcp"
SERVER_VERSION = "1.3.0"


def create_mcp_server() -> FastMCP:
    """Create a new MCP server instance with all FYI tools registered."""
    config = get_config()
    client = FyiClient(config)

    server = FastMCP(name=SERVER_NAME)

    # Register all tools using FastMCP v1 API
    server.add_tool(
        lambda args: search_documents(client, args),
        name="search_documents",
        title="Search FYI documents",
        description="Search and list documents in FYI Docs. Supports name query and filters by entity (client), cabinet, job, and status. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: search_clients(client, args),
        name="search_clients",
        title="Search FYI clients",
        description="Search and list clients in FYI. Clients are entities on the /entity endpoint. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: list_jobs(client, args),
        name="list_jobs",
        title="List FYI jobs",
        description="List jobs in FYI with optional name, entity, and status filters. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: list_tasks(client, args),
        name="list_tasks",
        title="List FYI tasks",
        description="List tasks in FYI with optional name, entity, job, and status filters. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: list_cabinets(client, args),
        name="list_cabinets",
        title="List FYI cabinets",
        description="List filing cabinets in FYI. Cabinets organise documents and control access. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: check_fyi_connection(client, args),
        name="check_fyi_connection",
        title="Check FYI connection",
        description="Verify FYI API credentials and regional base URL by listing a single cabinet. Does not return secrets.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: fyi_raw_list(client, args),
        name="fyi_raw_list",
        title="FYI raw list",
        description="Low-level read-only list against any FYI External API resource (POST list action). Use when a specialised tool is not enough. Results are summarised; secrets redacted.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: find_client_documents(client, args),
        name="find_client_documents",
        title="Find all documents for a client (or its client group)",
        description="Lists every document filed under the jobs of ONE client (emails, workpapers, returns, statements), with cabinet, job and year. Give entity_id (a client id). By default only that client is searched. To include every client in the same client group, set this_client_only to false, or give group_id. Optionally give a year such as 2026 to return only documents with that year set; documents with no year set are listed separately and are never guessed. Documents not filed under any job are not included. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: get_document_content(client, args),
        name="get_document_content",
        title="Read the contents of one FYI document",
        description="Downloads one document from FYI by its id (from find_client_documents) and returns its details plus its text. Reads PDFs that contain real text, and plain text files. You can read a long PDF in parts with from_page and to_page. If the extraction status is send_to_markitdown (scanned PDF, Word/Excel file, very large file, or a PDF of more than 100 pages), no text is returned and the file should be converted with the MarkItDown tool instead. If the status is no_file_to_download (for example a Link record), there is no file to read. Text is never guessed. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: get_document_file(client, args),
        name="get_document_file",
        title="Download one FYI document as a file",
        description="Downloads one document from FYI by its id (from find_client_documents), of any file type (PDF, Word, Excel, email, image, and so on). Returns the file name, extension, mime type and size. Set include_base64 to true only when the file must be passed to a Power Automate flow; the file contents are then returned as base64 text (files up to 10 MB). Link records have no file and return no_file_to_download. Never guess contents. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: find_all_client_documents(client, args),
        name="find_all_client_documents",
        title="Find FYI documents using saved index",
        description="Searches the permanently saved FYI document index. Includes documents with and without jobs, including emails, letters, PDFs, spreadsheets and other files. Filter by client ID, year, type or cabinet. Results include document IDs for downloading. The index updates automatically every 15 minutes while the server is running. Coverage may be incomplete if the full scan reached its page limit.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: refresh_document_index(client, args),
        name="refresh_document_index",
        title="Refresh saved FYI document index",
        description="Starts a quick update or full rebuild of the saved FYI document index. Quick checks the newest 10 pages. Full scans up to 800 pages. The operation runs in the background.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )

    return server


def create_mcp_server_with_client(client: FyiClient) -> FastMCP:
    """Create MCP server with a pre-configured client (for testing)."""
    server = FastMCP(name=SERVER_NAME)

    server.add_tool(
        lambda args: search_documents(client, args),
        name="search_documents",
        title="Search FYI documents",
        description="Search and list documents in FYI Docs. Supports name query and filters by entity (client), cabinet, job, and status. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: search_clients(client, args),
        name="search_clients",
        title="Search FYI clients",
        description="Search and list clients in FYI. Clients are entities on the /entity endpoint. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: list_jobs(client, args),
        name="list_jobs",
        title="List FYI jobs",
        description="List jobs in FYI with optional name, entity, and status filters. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: list_tasks(client, args),
        name="list_tasks",
        title="List FYI tasks",
        description="List tasks in FYI with optional name, entity, job, and status filters. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: list_cabinets(client, args),
        name="list_cabinets",
        title="List FYI cabinets",
        description="List filing cabinets in FYI. Cabinets organise documents and control access. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: check_fyi_connection(client, args),
        name="check_fyi_connection",
        title="Check FYI connection",
        description="Verify FYI API credentials and regional base URL by listing a single cabinet. Does not return secrets.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: fyi_raw_list(client, args),
        name="fyi_raw_list",
        title="FYI raw list",
        description="Low-level read-only list against any FYI External API resource (POST list action). Use when a specialised tool is not enough. Results are summarised; secrets redacted.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: find_client_documents(client, args),
        name="find_client_documents",
        title="Find all documents for a client (or its client group)",
        description="Lists every document filed under the jobs of ONE client (emails, workpapers, returns, statements), with cabinet, job and year. Give entity_id (a client id). By default only that client is searched. To include every client in the same client group, set this_client_only to false, or give group_id. Optionally give a year such as 2026 to return only documents with that year set; documents with no year set are listed separately and are never guessed. Documents not filed under any job are not included. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: get_document_content(client, args),
        name="get_document_content",
        title="Read the contents of one FYI document",
        description="Downloads one document from FYI by its id (from find_client_documents) and returns its details plus its text. Reads PDFs that contain real text, and plain text files. You can read a long PDF in parts with from_page and to_page. If the extraction status is send_to_markitdown (scanned PDF, Word/Excel file, very large file, or a PDF of more than 100 pages), no text is returned and the file should be converted with the MarkItDown tool instead. If the status is no_file_to_download (for example a Link record), there is no file to read. Text is never guessed. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: get_document_file(client, args),
        name="get_document_file",
        title="Download one FYI document as a file",
        description="Downloads one document from FYI by its id (from find_client_documents), of any file type (PDF, Word, Excel, email, image, and so on). Returns the file name, extension, mime type and size. Set include_base64 to true only when the file must be passed to a Power Automate flow; the file contents are then returned as base64 text (files up to 10 MB). Link records have no file and return no_file_to_download. Never guess contents. Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: find_all_client_documents(client, args),
        name="find_all_client_documents",
        title="Find FYI documents using saved index",
        description="Searches the permanently saved FYI document index. Includes documents with and without jobs, including emails, letters, PDFs, spreadsheets and other files. Filter by client ID, year, type or cabinet. Results include document IDs for downloading. The index updates automatically every 15 minutes while the server is running. Coverage may be incomplete if the full scan reached its page limit.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )

    server.add_tool(
        lambda args: refresh_document_index(client, args),
        name="refresh_document_index",
        title="Refresh saved FYI document index",
        description="Starts a quick update or full rebuild of the saved FYI document index. Quick checks the newest 10 pages. Full scans up to 800 pages. The operation runs in the background.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )

    return server
