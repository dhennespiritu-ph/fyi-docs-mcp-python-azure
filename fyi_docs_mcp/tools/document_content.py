"""Get document content tool for FYI Docs."""

from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import tool_error, tool_success

# FYI category that holds the year
YEAR_CATEGORY_ID = 201539
MAX_FILE_BYTES = 100 * 1024 * 1024  # 100 MB
LARGE_PDF_PAGES = 100
DEFAULT_MAX_CHARS = 40_000
HARD_MAX_CHARS = 200_000

MARKITDOWN = "send_to_markitdown"
NO_FILE = "no_file_to_download"


class GetDocumentContentInput(BaseModel):
    """Input schema for get_document_content tool."""
    document_id: str = Field(..., description="Document id (a GUID) from find_client_documents")
    from_page: int | None = Field(default=None, ge=1, description="First PDF page to read (default 1)")
    to_page: int | None = Field(default=None, ge=1, description="Last PDF page to read (default: last page)")
    max_chars: int | None = Field(default=None, ge=1000, le=HARD_MAX_CHARS, description=f"Maximum characters of text to return (default {DEFAULT_MAX_CHARS})")
    include_text: bool = Field(default=True, description="Set false to get only the details and extraction status, without the text")


def _fyi_headers(client: FyiClient) -> dict[str, str]:
    """Get FYI headers from client."""
    return client._headers()


async def _fyi_post(client: FyiClient, action: str, id: str):
    """POST to FYI document endpoint."""
    import httpx
    async with httpx.AsyncClient(timeout=60.0) as http:
        return await http.post(
            f"{client.base_url}/document",
            headers=_fyi_headers(client),
            json={"metadata": {"action": {"value": action}, "data": {"id": id}}},
        )


def year_of(doc: dict[str, Any]) -> str | None:
    """Extract year from document categories."""
    cats = doc.get("categories", []) if isinstance(doc.get("categories"), list) else []
    c = next((x for x in cats if x.get("category_id") == YEAR_CATEGORY_ID), None)
    return str(c["name"]) if c and c.get("name") is not None else None


def sniff(bytes_data: bytes) -> str:
    """Detect file type from bytes."""
    head = bytes_data[:5]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        return "zip"  # docx / xlsx / pptx
    if len(bytes_data) >= 4 and bytes_data[0] == 0xd0 and bytes_data[1] == 0xcf and bytes_data[2] == 0x11 and bytes_data[3] == 0xe0:
        return "ole"  # old .xls / .doc
    sample = bytes_data[:2000]
    if len(sample) == 0:
        return "unknown"
    printable = sum(1 for b in sample if b == 9 or b == 10 or b == 13 or (32 <= b < 127) or b >= 128)
    return "text" if printable / len(sample) > 0.95 else "unknown"


def result(
    file_info: dict[str, Any],
    status: str,
    next_step: str,
    extra: dict[str, Any] = None,
    text: str | None = None,
) -> dict[str, Any]:
    """Build a standardized result."""
    return {
        "file": file_info,
        "extraction": {"status": status, **(extra or {})},
        "next_step": next_step,
        "text": text,
    }


async def get_document_content(client: FyiClient, args: GetDocumentContentInput) -> Any:
    """Download one document from FYI by its id and return its details plus its text."""
    try:
        id = args.document_id
        max_chars = args.max_chars or DEFAULT_MAX_CHARS
        wants_range = args.from_page is not None or args.to_page is not None

        # 1. Document details and the file itself, at the same time
        import httpx
        async with httpx.AsyncClient(timeout=60.0) as http:
            meta_res, file_res = await asyncio.gather(
                http.post(
                    f"{client.base_url}/document",
                    headers=_fyi_headers(client),
                    json={"metadata": {"action": {"value": "get"}, "data": {"id": id}}},
                ),
                http.post(
                    f"{client.base_url}/document",
                    headers=_fyi_headers(client),
                    json={"metadata": {"action": {"value": "download"}, "data": {"id": id}}},
                ),
            )

        doc: dict[str, Any] = {}
        if meta_res.is_success:
            json_data = meta_res.json()
            doc = (json_data.get("data") or {}) if isinstance(json_data, dict) else {}

        details = doc.get("details")
        if isinstance(details, str):
            details = details[:300]

        document = {
            "id": id,
            "name": doc.get("name"),
            "document_type": doc.get("document_type"),
            "cabinet": (doc.get("cabinet") or {}).get("name"),
            "job_name": (doc.get("job") or {}).get("name"),
            "client_id": (doc.get("entity") or {}).get("id"),
            "year": year_of(doc),
            "created_on": doc.get("created_on"),
            "link_id": doc.get("link_id"),
            "details": details,
        }

        # 2. No downloadable file (for example a Link record)
        if not file_res.is_success:
            if file_res.status_code == 404:
                is_link = document.get("document_type") == "Link"
                return tool_success(result(
                    file={"bytes": 0, "content_type": None, "detected_type": "none"},
                    status=NO_FILE,
                    next_step=(
                        "This is a Link record, not an uploaded file, so there is nothing to download. Do not guess its contents."
                        if is_link
                        else "FYI has no downloadable file for this document (status 404). Do not guess its contents."
                    ),
                    extra={"reason": "link_record" if is_link else "not_found", "fyi_status": 404},
                ))
            return tool_error(Exception(f"FYI could not download this document (status {file_res.status_code})."))

        # 3. Very large files are not downloaded here
        declared = int(file_res.headers.get("content-length", 0))
        content_type = file_res.headers.get("content-type")
        if declared > MAX_FILE_BYTES:
            return tool_success(result(
                file={"bytes": declared, "content_type": content_type, "detected_type": "not downloaded"},
                status=MARKITDOWN,
                next_step="This file is over 100 MB, so it was not downloaded here. Convert it with the MarkItDown tool.",
                extra={"reason": "file_too_large"},
            ))

        bytes_data = file_res.content
        if len(bytes_data) > MAX_FILE_BYTES:
            return tool_success(result(
                file={"bytes": len(bytes_data), "content_type": content_type, "detected_type": "not read"},
                status=MARKITDOWN,
                next_step="This file is over 100 MB, so it was not read here. Convert it with the MarkItDown tool.",
                extra={"reason": "file_too_large"},
            ))

        kind = sniff(bytes_data)
        file_info = {"bytes": len(bytes_data), "content_type": content_type, "detected_type": kind}

        # 4. Read the text where we can
        if kind == "pdf":
            try:
                from unpdf import extract_text, get_document_proxy
                pdf = await get_document_proxy(bytes_data)
                out = await extract_text(pdf, merge_pages=False)
                page_texts = out.text if isinstance(out.text, list) else []
            except Exception as err:
                return tool_success(result(
                    file_info,
                    MARKITDOWN,
                    "This PDF could not be read here. Convert it with the MarkItDown tool.",
                    {"reason": "pdf_read_failed", "detail": str(err)},
                ))

            total_pages = len(page_texts)
            all_text = "".join(page_texts).strip()
            per_page = all_text.length / total_pages if total_pages > 0 else 0

            if all_text.length == 0 or per_page < 50:
                return tool_success(result(
                    file_info,
                    MARKITDOWN,
                    "This PDF looks scanned, so it has little or no readable text. Convert it with the MarkItDown tool (it uses OCR). No text was guessed.",
                    {"reason": "scanned_pdf", "pages": total_pages, "likely_scanned": True},
                ))

            if total_pages > LARGE_PDF_PAGES and not wants_range:
                return tool_success(result(
                    file_info,
                    MARKITDOWN,
                    f"This PDF has {total_pages} pages. Either convert it with the MarkItDown tool, or ask again with from_page and to_page to read part of it.",
                    {"reason": "large_pdf", "pages": total_pages},
                ))

            from_page = max(1, args.from_page or 1)
            to_page = min(total_pages, args.to_page or total_pages)
            if from_page > to_page:
                return tool_error(ValueError(f"Page range {from_page}-{to_page} is not valid. This PDF has {total_pages} pages."))

            text = "\n\n".join(
                f"--- Page {from_page + i} ---\n{page_texts[from_page - 1 + i].strip()}"
                for i in range(to_page - from_page + 1)
            )
            truncated = len(text) > max_chars
            returned = (args.include_text and text[:max_chars]) or None

            return tool_success(result(
                file_info,
                "text_extracted",
                "The text was cut at max_chars. Ask again with a later from_page to read the rest." if truncated else "Done.",
                {
                    "pages_total": total_pages,
                    "pages_read": f"{from_page}-{to_page}",
                    "characters_found": len(text),
                    "characters_returned": len(returned) if returned else 0,
                    "truncated": truncated if args.include_text else None,
                },
                returned,
            ))

        if kind == "text":
            text = bytes_data.decode("utf-8", errors="replace").strip()
            if not text:
                return tool_success(result(file_info, "empty", "The file has no content.", {}))
            truncated = len(text) > max_chars
            return tool_success(result(
                file_info,
                "text_extracted",
                "The text was cut at max_chars." if truncated else "Done.",
                {
                    "characters_found": len(text),
                    "characters_returned": min(len(text), max_chars) if args.include_text else 0,
                    "truncated": truncated if args.include_text else None,
                },
                (args.include_text and text[:max_chars]) or None,
            ))

        if kind in ("zip", "ole"):
            return tool_success(result(
                file_info,
                MARKITDOWN,
                "This is an Office file (Word, Excel or similar). Convert it with the MarkItDown tool.",
                {"reason": "office_file"},
            ))

        return tool_success(result(
            file_info,
            MARKITDOWN,
            "File type not recognised, so it was not read here. Try the MarkItDown tool.",
            {"reason": "unknown_type"},
        ))

    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
GET_DOCUMENT_CONTENT_TOOL = {
    "name": "get_document_content",
    "title": "Read the contents of one FYI document",
    "description": (
        "Downloads one document from FYI by its id (from find_client_documents) and returns its details plus its text. "
        "Reads PDFs that contain real text, and plain text files. You can read a long PDF in parts with from_page and to_page. "
        "If the extraction status is send_to_markitdown (scanned PDF, Word/Excel file, very large file, or a PDF of more than 100 pages), "
        "no text is returned and the file should be converted with the MarkItDown tool instead. "
        "If the status is no_file_to_download (for example a Link record), there is no file to read. Text is never guessed. Read-only."
    ),
    "inputSchema": GetDocumentContentInput.model_json_schema(),
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "handler": get_document_content,
}
