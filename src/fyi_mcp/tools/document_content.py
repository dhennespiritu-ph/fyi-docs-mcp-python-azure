"""FYI Document Content tool - extract text from documents."""
import json
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import tool_error, tool_success

try:
    from unpdf import get_document_proxy
    UNPDF_AVAILABLE = True
except ImportError:
    UNPDF_AVAILABLE = False


YEAR_CATEGORY_ID = 201539

MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_DIRECT_PDF_BYTES = 25 * 1024 * 1024
LARGE_PDF_PAGES = 100
MAX_PAGES_PER_REQUEST = 25
DEFAULT_MAX_CHARS = 40_000
HARD_MAX_CHARS = 200_000
MIN_PAGE_TEXT_CHARS = 50
REQUEST_TIMEOUT_MS = 120_000

MARKITDOWN = "send_to_markitdown"
NO_FILE = "no_file_to_download"


class GetDocumentContentInput(BaseModel):
    """Input schema for get_document_content tool."""

    document_id: str = Field(
        description="FYI document GUID returned by a document search."
    )
    from_page: int | None = Field(
        default=None,
        ge=1,
        description="First PDF page to read."
    )
    to_page: int | None = Field(
        default=None,
        ge=1,
        description="Last PDF page to read, inclusive."
    )
    max_chars: int = Field(
        default=DEFAULT_MAX_CHARS,
        ge=1000,
        le=HARD_MAX_CHARS,
        description="Maximum number of text characters to return."
    )
    char_offset: int = Field(
        default=0,
        ge=0,
        description="Continue from next_char_offset using the same page range."
    )
    include_text: bool = Field(
        default=True,
        description="False returns extraction details without document text."
    )


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _year_of(doc: dict[str, Any]) -> str | None:
    """Extract year category from document."""
    categories = doc.get("categories")
    if not isinstance(categories, list):
        return None

    for cat in categories:
        cat_dict = _as_record(cat)
        if cat_dict.get("category_id") == YEAR_CATEGORY_ID:
            name = cat_dict.get("name")
            return str(name) if name is not None else None
    return None


def _clean_content_type(value: str | None) -> str | None:
    """Clean content type header."""
    if not value:
        return None
    return value.split(";")[0].strip().lower()


def _fyi_headers(client: FyiClient) -> dict[str, str]:
    """Get FYI headers from client."""
    return client._headers()


async def _fyi_post(
    client: FyiClient,
    action: str,
    doc_id: str,
) -> Any:
    """Make a POST request to FYI document endpoint."""
    import httpx
    base_url = client.base_url.rstrip("/")
    url = f"{base_url}/document"

    body = json.dumps({
        "metadata": {
            "action": {"value": action},
            "data": {"id": doc_id},
        },
    })

    http_client = await client._get_client()
    response = await http_client.post(
        url,
        headers={**_fyi_headers(client), "Content-Type": "application/json"},
        content=body,
        timeout=REQUEST_TIMEOUT_MS / 1000,
    )

    return response


class FileTooLargeError(Exception):
    """File size limit exceeded."""

    def __init__(self, bytes: int, limit: int):
        self.bytes = bytes
        self.limit = limit
        super().__init__(f"File exceeds the {limit}-byte limit.")


async def _read_limited(response: Any, max_bytes: int) -> bytes:
    """Read response body with size limit."""
    if not hasattr(response, "aiter_bytes"):
        return b""

    chunks: list[bytes] = []
    total_bytes = 0

    async for chunk in response.aiter_bytes():
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise FileTooLargeError(total_bytes, max_bytes)
        chunks.append(chunk)

    return b"".join(chunks)


def _sniff(
    buffer: bytes,
    document_type: Any,
    content_type: str | None,
) -> str:
    """Detect file type from buffer."""
    if len(buffer) == 0:
        return "unknown"

    if b"%PDF-" in buffer[:1024]:
        return "pdf"

    fyi_type = str(document_type or "").lower()

    if fyi_type == "email" or content_type in (
        "message/rfc822",
        "application/vnd.ms-outlook",
    ):
        return "email"

    # Image formats
    if buffer[:8] == b"\x89PNG\r\n\x1a\n":
        return "image"
    if buffer[:3] == b"\xff\xd8\xff":
        return "image"
    if buffer[:4] in (b"GIF8", b"GIF87a", b"GIF89a"):
        return "image"
    if content_type and content_type.startswith("image/"):
        return "image"

    # ZIP-based modern Office files
    if buffer[:2] == b"PK":
        buffer_str = buffer.decode("latin1", errors="ignore")
        if "[Content_Types].xml" in buffer_str:
            if "word/document.xml" in buffer_str:
                return "office"
            if "xl/workbook.xml" in buffer_str or "xl/workbook.bin" in buffer_str:
                return "office"
            if "ppt/presentation.xml" in buffer_str:
                return "office"
        if "application/vnd.oasis.opendocument" in buffer_str:
            return "office"
        return "zip"

    # Legacy Office files
    if buffer[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "ole"

    # Respect known Office MIME types
    if content_type and any(x in content_type for x in [
        "officedocument", "msword", "ms-excel",
        "ms-powerpoint", "macroenabled", "opendocument", "rtf"
    ]):
        return "office"

    # Try to decode as text
    text = _decode_text(buffer)
    if text is None:
        return "unknown"
    if len(text) == 0:
        return "text"

    # Check for email headers
    email_headers = [
        r"^From:", r"^To:", r"^Subject:", r"^Date:",
        r"^MIME-Version:", r"^Message-ID:", r"^Received:",
    ]
    header_count = sum(
        1 for pattern in email_headers
        if __import__("re").search(pattern, text[:4000], __import__("re").MULTILINE)
    )
    if header_count >= 3:
        return "email"

    return "text"


def _decode_text(buffer: bytes) -> str | None:
    """Decode bytes to text with encoding detection."""
    try:
        # UTF-16 LE BOM
        if buffer[:2] == b"\xff\xfe":
            return buffer.decode("utf-16le")
        # UTF-16 BE BOM
        if buffer[:2] == b"\xfe\xff":
            return buffer.decode("utf-16be")
        # UTF-8
        return buffer.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _text_window(
    text: str,
    max_chars: int,
    offset: int,
    include_text: bool,
) -> dict[str, Any]:
    """Extract a window of text with metadata."""
    actual_offset = min(offset, len(text))
    end = min(actual_offset + max_chars, len(text))

    # Avoid splitting surrogate pairs
    if end > actual_offset and end < len(text):
        prev_code = ord(text[end - 1])
        next_code = ord(text[end])
        if 0xD800 <= prev_code <= 0xDBFF and 0xDC00 <= next_code <= 0xDFFF:
            end -= 1

    returned_text = text[actual_offset:end] if include_text else None
    truncated = include_text and end < len(text)

    return {
        "text": returned_text,
        "details": {
            "characters_found": len(text),
            "characters_returned": len(returned_text) if returned_text else 0,
            "char_offset": actual_offset,
            "truncated": truncated,
            "next_char_offset": end if include_text and end < len(text) else None,
        },
    }


async def _read_pdf_page(pdf: Any, page_number: int) -> str:
    """Extract text from a single PDF page."""
    page = await pdf.get_page(page_number)
    try:
        content = await page.get_text_content()
        pieces: list[str] = []
        for item in content.items:
            if not hasattr(item, "str") or not isinstance(item.str, str):
                continue
            pieces.append(item.str)
            if getattr(item, "hasEOL", False):
                pieces.append("\n")
            else:
                pieces.append(" ")
        return "".join(pieces).replace(" \n", "\n").strip()
    finally:
        page.cleanup()


async def get_document_content(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Extract readable text from an FYI document."""
    try:
        args = GetDocumentContentInput(**arguments)

        if (
            args.from_page is not None
            and args.to_page is not None
            and args.from_page > args.to_page
        ):
            return tool_error(ValueError("from_page cannot exceed to_page.")).to_dict()

        # 1. Verify document metadata
        meta_response = await _fyi_post(client, "get", args.document_id)

        if not meta_response.is_success:
            return tool_error(Exception(
                f"FYI could not retrieve document metadata (HTTP {meta_response.status_code})."
            )).to_dict()

        meta_json = meta_response.json()
        doc = _as_record(meta_json.get("data"))

        if not isinstance(doc.get("id"), str) or doc["id"].lower() != args.document_id.lower():
            return tool_error(ValueError("FYI did not return the requested document.")).to_dict()

        if doc.get("is_deleted") is True:
            return tool_error(ValueError("The FYI document has been deleted.")).to_dict()

        entity = _as_record(doc.get("entity"))
        job = _as_record(doc.get("job"))
        cabinet = _as_record(doc.get("cabinet"))

        document = {
            "id": args.document_id,
            "name": doc.get("name"),
            "document_type": doc.get("document_type"),
            "cabinet": cabinet.get("name"),
            "job_name": job.get("name"),
            "client_id": entity.get("id"),
            "year": _year_of(doc),
            "created_on": doc.get("created_on"),
            "last_modified_on": doc.get("last_modified_on"),
            "version_id": doc.get("version_id"),
            "thread_id": doc.get("thread_id"),
        }

        def _result(file: dict, status: str, next_step: str, extra: dict = None, text: str = None):
            return tool_success({
                "document": document,
                "file": file,
                "extraction": {"status": status, **(extra or {})},
                "next_step": next_step,
                "text": text,
            }).to_dict()

        def _recommend_markitdown(file: dict, reason: str, explanation: str, extra: dict = None):
            return _result(
                file,
                MARKITDOWN,
                explanation + " Retrieve the original FYI file through an authorised "
                "file-transfer route, then pass it to MarkItDown. "
                "No file has been transferred by this tool.",
                {"reason": reason, "transferred_to_markitdown": False, **(extra or {})},
            )

        # 2. Handle link records
        if str(doc.get("document_type", "")).lower() == "link":
            return _result(
                {"bytes": 0, "content_type": None, "detected_type": "none"},
                NO_FILE,
                "Treat this FYI Link as a reference. The linked destination has not been accessed.",
                {"reason": "link_record"},
            )

        # 3. Request the original file
        file_response = await _fyi_post(client, "download", args.document_id)

        if not file_response.is_success:
            if file_response.status_code == 404:
                return _result(
                    {"bytes": 0, "content_type": None, "detected_type": "none"},
                    NO_FILE,
                    "FYI did not return a downloadable file.",
                    {"reason": "download_not_found", "fyi_status": 404},
                )
            return tool_error(Exception(
                f"FYI could not download the document (HTTP {file_response.status_code})."
            )).to_dict()

        content_type = _clean_content_type(file_response.headers.get("content-type"))
        disposition = file_response.headers.get("content-disposition")
        declared_bytes = file_response.headers.get("content-length")
        declared_bytes = int(declared_bytes) if declared_bytes and declared_bytes.isdigit() else None

        # Overall download safety limit
        if declared_bytes and declared_bytes > MAX_FILE_BYTES:
            return _recommend_markitdown(
                {"bytes": declared_bytes, "content_type": content_type, "detected_type": "not_read"},
                "file_too_large",
                "The file exceeds the 100 MB download safety limit.",
            )

        # Smaller limit for direct extraction
        if declared_bytes and declared_bytes > MAX_DIRECT_PDF_BYTES:
            return _recommend_markitdown(
                {"bytes": declared_bytes, "content_type": content_type, "detected_type": "not_read"},
                "large_file",
                "The file exceeds the 25 MB direct extraction limit.",
            )

        # Read the file
        try:
            buffer = await _read_limited(file_response, MAX_DIRECT_PDF_BYTES)
        except FileTooLargeError as err:
            return _recommend_markitdown(
                {"bytes_at_least": err.bytes, "content_type": content_type, "detected_type": "not_read"},
                "large_file",
                "The download was stopped after reaching the direct extraction size limit.",
            )

        if len(buffer) == 0:
            return _result(
                {"bytes": 0, "content_type": content_type, "detected_type": "none"},
                "empty",
                "FYI returned an empty file.",
            )

        # Check for unexpected JSON error responses
        if content_type == "application/json" and not disposition:
            try:
                possible_error = json.loads(buffer.decode("utf-8"))
                if possible_error.get("error") or possible_error.get("success") is False or possible_error.get("ok") is False:
                    return tool_error(Exception(
                        "FYI returned an error-style response instead of the expected file."
                    )).to_dict()
            except json.JSONDecodeError:
                pass

        kind = _sniff(buffer, doc.get("document_type"), content_type)

        file_info = {
            "bytes": len(buffer),
            "content_type": content_type,
            "detected_type": kind,
        }

        # 4. PDF extraction
        if kind == "pdf":
            if not UNPDF_AVAILABLE:
                return _recommend_markitdown(
                    file_info,
                    "pdf_read_failed",
                    "PDF extraction library not available.",
                )

            pdf = None
            try:
                pdf = await get_document_proxy(buffer)
                total_pages = pdf.num_pages

                if not isinstance(total_pages, int) or total_pages < 1:
                    return _recommend_markitdown(
                        file_info,
                        "invalid_pdf",
                        "The PDF page count could not be determined.",
                    )

                wants_range = args.from_page is not None or args.to_page is not None

                if total_pages > LARGE_PDF_PAGES and not wants_range:
                    return _recommend_markitdown(
                        file_info,
                        "large_pdf",
                        f"The PDF contains {total_pages} pages. Use MarkItDown or request an explicit page range.",
                        {"pages_total": total_pages, "pages": total_pages},
                    )

                from_page = args.from_page or 1
                requested_to = args.to_page or total_pages

                if from_page > total_pages or requested_to > total_pages or from_page > requested_to:
                    return tool_error(ValueError(
                        f"Page range {from_page}-{requested_to} is invalid. The PDF contains {total_pages} pages."
                    )).to_dict()

                # Limit extraction work
                to_page = min(requested_to, from_page + MAX_PAGES_PER_REQUEST - 1)

                page_texts: list[str] = []
                sparse_pages: list[int] = []
                unreadable_pages: list[int] = []
                empty_pages: list[int] = []
                readable_pages = 0

                for page_num in range(from_page, to_page + 1):
                    try:
                        text = await _read_pdf_page(pdf, page_num)
                        if len(text) == 0:
                            empty_pages.append(page_num)

                        char_count = len(text.replace(" ", "").replace("\n", "").replace("\t", ""))

                        if char_count < MIN_PAGE_TEXT_CHARS:
                            sparse_pages.append(page_num)
                        else:
                            readable_pages += 1

                        page_texts.append(
                            f"--- Page {page_num} ---\n"
                            f"{text or '[No extractable text on this page]'}"
                        )

                    except Exception:
                        unreadable_pages.append(page_num)
                        page_texts.append(
                            f"--- Page {page_num} ---\n[Page extraction failed]"
                        )

                pages_read = to_page - from_page + 1
                next_from_page = to_page + 1 if to_page < requested_to else None
                more_document_pages = to_page < total_pages

                extraction_details = {
                    "pages_total": total_pages,
                    "pages_read": f"{from_page}-{to_page}",
                    "page_count_read": pages_read,
                    "requested_pages": f"{from_page}-{requested_to}",
                    "readable_pages": readable_pages,
                    "sparse_pages": sparse_pages,
                    "empty_pages": empty_pages,
                    "unreadable_pages": unreadable_pages,
                    "next_from_page": next_from_page,
                    "more_document_pages": more_document_pages,
                    "layout_verified": False,
                }

                # Check for sparse/unreadable pages
                if sparse_pages or unreadable_pages:
                    return _recommend_markitdown(
                        file_info,
                        "scanned_or_sparse_pdf" if readable_pages == 0 else "partially_scanned_or_sparse_pdf",
                        "One or more requested PDF pages contain little, no or unreadable text. "
                        "Use MarkItDown with OCR or verify the original pages before relying on the document.",
                        {
                            **extraction_details,
                            "likely_scanned": readable_pages == 0,
                            "extraction_complete": False,
                        },
                    )

                text = "\n\n".join(page_texts)
                window = _text_window(text, args.max_chars, args.char_offset, args.include_text)

                next_step = (
                    "Requested pages extracted. Financial tables and page layout have not "
                    "been independently verified."
                )

                if window["details"]["truncated"]:
                    next_step = (
                        "More text remains in this page range. "
                        "Repeat the same page range using next_char_offset."
                    )
                elif next_from_page is not None:
                    next_step = (
                        f"More requested pages remain. Continue from page {next_from_page}. "
                        "Reset char_offset to zero."
                    )

                return _result(
                    file_info,
                    "text_extracted",
                    next_step,
                    {
                        **extraction_details,
                        **window["details"],
                        "extraction_complete": from_page == 1 and to_page == total_pages,
                        "response_complete": args.include_text and not window["details"]["truncated"] and args.char_offset == 0,
                    },
                    window["text"],
                )

            except Exception as err:
                return _recommend_markitdown(
                    file_info,
                    "pdf_read_failed",
                    "The PDF could not be reliably extracted.",
                )
            finally:
                if pdf:
                    if hasattr(pdf, "destroy"):
                        try:
                            await pdf.destroy()
                        except Exception:
                            pass
                    elif hasattr(pdf, "cleanup"):
                        try:
                            await pdf.cleanup()
                        except Exception:
                            pass

        # 5. Email handling
        if kind == "email":
            return _recommend_markitdown(
                file_info,
                "email_file",
                "This is an email document. Its message headers, body, encoded content and attachments may require "
                "a dedicated email conversion process.",
            )

        # 6. Office documents
        if kind in ("office", "ole"):
            return _recommend_markitdown(
                file_info,
                "office_file",
                "This is a modern or legacy Office document. Use MarkItDown or another converter that supports "
                "the original file format.",
            )

        # 7. Image handling
        if kind == "image":
            return _recommend_markitdown(
                file_info,
                "image_file",
                "This image may require OCR or image analysis.",
            )

        # 8. Archive handling
        if kind == "zip":
            return _result(
                file_info,
                "archive_requires_processing",
                "This is a ZIP archive. Download it through an authorised file-transfer route and inspect its "
                "contents before converting supported files.",
                {"reason": "zip_archive", "archive_extracted": False},
            )

        # 9. Valid text extraction
        if kind == "text":
            if args.from_page is not None or args.to_page is not None:
                return tool_error(ValueError("Page ranges apply to PDF files only.")).to_dict()

            decoded = _decode_text(buffer)
            if decoded is None:
                return _recommend_markitdown(
                    file_info,
                    "unsupported_text_encoding",
                    "The file's text encoding could not be decoded reliably.",
                )

            text = decoded.strip()
            if len(text) == 0:
                return _result(file_info, "empty", "The document contains no readable text.")

            window = _text_window(text, args.max_chars, args.char_offset, args.include_text)

            return _result(
                file_info,
                "text_extracted",
                "Continue reading using next_char_offset." if window["details"]["truncated"] else "Text extraction completed.",
                {
                    **window["details"],
                    "extraction_complete": True,
                    "response_complete": args.include_text and not window["details"]["truncated"] and args.char_offset == 0,
                },
                window["text"],
            )

        # 10. Unknown file types
        return _recommend_markitdown(
            file_info,
            "unknown_type",
            "The file format could not be reliably identified. Check whether MarkItDown supports the original format.",
        )

    except Exception as err:
        import logging
        logger = logging.getLogger(__name__)

        if isinstance(err, (TimeoutError, asyncio.TimeoutError)):
            return tool_error(Exception(
                "FYI did not complete the request within the configured timeout."
            )).to_dict()

        logger.exception("Document content extraction failed")
        return tool_error(err).to_dict()


# Import asyncio at module level
import asyncio


def register_document_content_tools(server: Any, client: FyiClient) -> None:
    """Register document content tools with the MCP server."""

    @server.tool(
        name="get_document_content",
        description=(
            "Use this tool when the user wants to read, inspect, summarise or analyse the contents of an FYI document, "
            "rather than download its original file. Directly extracts readable text from supported PDFs and valid text "
            "files, including supported CSV files. For PDFs, supports page-range extraction with a maximum of 25 pages "
            "per request. For truncated text, continue using next_char_offset with the same page range. Follow "
            "next_from_page when additional requested pages remain. This tool does not return the original file bytes. "
            "If the user requests an actual file, use get_document_file instead. For Word, Excel, email, image, scanned "
            "PDF, partially scanned PDF, large PDF and other documents that cannot be reliably extracted directly, the "
            "tool may return send_to_markitdown. The send_to_markitdown status is a conversion recommendation only. It "
            "does not mean that the file has already been transferred or converted. Where conversion is required, retrieve "
            "the original file through an authorised file-transfer workflow and pass it to the MarkItDown MCP where "
            "supported. For financial statements, tax returns and workpapers containing tables, prefer structured "
            "Markdown conversion when preserving table relationships, amounts and financial context is important. "
            "Successful direct extraction does not guarantee accurate page layout, table structure or financial figures. "
            "ZIP archives require separate archive processing. Link records are references, not readable files. Do not "
            "invent missing document contents. This tool is read-only and does not modify FYI."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _get_document_content(arguments: dict[str, Any]) -> dict[str, Any]:
        return await get_document_content(client, arguments)