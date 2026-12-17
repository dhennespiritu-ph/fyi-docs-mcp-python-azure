"""FYI Document File tool - download original document files."""
import json
import hashlib
from typing import Any
from pydantic import BaseModel, Field

from ..client import FyiClient
from ..response import tool_error, tool_success


YEAR_CATEGORY_ID = 201539

MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024
MAX_BASE64_BYTES = 10 * 1024 * 1024
REQUEST_TIMEOUT_MS = 120_000

# Known file extensions and MIME types
KNOWN: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "doc": "application/msword",
    "docm": "application/vnd.ms-word.document.macroenabled.12",
    "dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "dotm": "application/vnd.ms-word.template.macroenabled.12",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "xlsm": "application/vnd.ms-excel.sheet.macroenabled.12",
    "xlsb": "application/vnd.ms-excel.sheet.binary.macroenabled.12",
    "xltx": "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
    "xltm": "application/vnd.ms-excel.template.macroenabled.12",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ppt": "application/vnd.ms-powerpoint",
    "pptm": "application/vnd.ms-powerpoint.presentation.macroenabled.12",
    "ppsx": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "msg": "application/vnd.ms-outlook",
    "eml": "message/rfc822",
    "csv": "text/csv",
    "txt": "text/plain",
    "html": "text/html",
    "htm": "text/html",
    "xml": "application/xml",
    "json": "application/json",
    "rtf": "application/rtf",
    "md": "text/markdown",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
    "webp": "image/webp",
    "svg": "image/svg+xml",
    "heic": "image/heic",
    "zip": "application/zip",
    "rar": "application/vnd.rar",
    "7z": "application/x-7z-compressed",
    "gz": "application/gzip",
    "odt": "application/vnd.oasis.opendocument.text",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "bin": "application/octet-stream",
}

WEAK_TYPES = {"zip", "ole", "txt", "bin"}

OFFICE_FAMILIES: dict[str, list[str]] = {
    "docx": ["docx", "docm", "dotx", "dotm"],
    "xlsx": ["xlsx", "xlsm", "xlsb", "xltx", "xltm"],
    "pptx": ["pptx", "pptm", "ppsx"],
}

MIME_TO_EXT = {
    mime.lower(): ext
    for ext, mime in KNOWN.items()
    if ext not in ("jpeg", "tiff", "htm", "bin")
}


class GetDocumentFileInput(BaseModel):
    """Input schema for get_document_file tool."""

    document_id: str = Field(
        description="FYI document GUID returned by a document search."
    )
    include_base64: bool = Field(
        default=False,
        description="True returns base64 file contents up to 10 MB. False returns file details after checking the original file."
    )


def _as_record(value: Any) -> dict[str, Any]:
    """Convert value to dict if possible."""
    if value is None or not isinstance(value, dict):
        return {}
    return value


def _clean_content_type(value: str | None) -> str | None:
    """Clean content type header."""
    if not value:
        return None
    return value.split(";")[0].strip().lower()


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


def _name_from_disposition(header: str | None) -> str | None:
    """Extract filename from Content-Disposition header."""
    if not header:
        return None

    import re

    # RFC 5987 extended format
    extended = re.search(r'filename\*\s*=\s*UTF-8\'[^\']*\'([^;]+)', header, re.IGNORECASE)
    if extended:
        value = extended.group(1).strip().strip('"')
        try:
            from urllib.parse import unquote
            return unquote(value)
        except Exception:
            return value

    # Quoted filename
    quoted = re.search(r'filename\s*=\s*"((?:\\.|[^"])*)"', header, re.IGNORECASE)
    if quoted:
        return quoted.group(1).replace("\\", "").strip()

    # Plain filename
    plain = re.search(r'filename\s*=\s*([^;]+)', header, re.IGNORECASE)
    return plain.group(1).strip() if plain else None


def _ext_from_name(name: Any) -> str | None:
    """Extract extension from filename."""
    if not isinstance(name, str):
        return None
    import re
    match = re.search(r'\.([A-Za-z0-9]{1,12})$', name.strip())
    return match.group(1).lower() if match else None


def _safe_name(base: str, extension: str) -> str:
    """Create a safe filename."""
    # Remove directory paths
    parts = base.replace("\\", "/").split("/")
    name = parts[-1] or "document"

    # Remove invalid Windows characters
    name = name.replace("<", "_").replace(">", "_").replace(":", "_").replace('"', "_")
    name = name.replace("/", "_").replace("\\", "_").replace("|", "_").replace("?", "_").replace("*", "_")
    name = "".join(c for c in name if ord(c) >= 32 and ord(c) != 127)
    name = name.rstrip(". ")

    if not name or name in (".", ".."):
        name = "document"

    # Avoid reserved Windows device names
    import re
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name, re.IGNORECASE):
        name = "_" + name

    current_ext = _ext_from_name(name)

    if extension:
        if current_ext and current_ext != extension and current_ext in KNOWN:
            name = name[:-(len(current_ext) + 1)]
        if not name.lower().endswith("." + extension.lower()):
            name += "." + extension

    # Preserve extension when shortening
    if len(name) > 180:
        suffix = "." + extension if extension else ""
        stem = name[:-len(suffix)] if suffix and name.lower().endswith(suffix.lower()) else name
        name = stem[:180 - len(suffix)] + suffix

    return name


def _sniff(buffer: bytes) -> str | None:
    """Detect file type from buffer."""
    if len(buffer) == 0:
        return None

    first4 = buffer[:4].decode("latin1", errors="ignore")

    # PDF
    if b"%PDF-" in buffer[:1024]:
        return "pdf"

    # PNG
    if buffer[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"

    # JPEG
    if buffer[:3] == b"\xff\xd8\xff":
        return "jpg"

    if first4 == "GIF8":
        return "gif"

    # BMP
    if buffer[:2] == b"BM":
        return "bmp"

    # TIFF
    if (buffer[0] == 0x49 and buffer[1] == 0x49 and buffer[2] == 0x2a and buffer[3] == 0) or \
       (buffer[0] == 0x4d and buffer[1] == 0x4d and buffer[2] == 0 and buffer[3] == 0x2a):
        return "tif"

    # WebP
    if first4 == "RIFF" and buffer[8:12].decode("latin1", errors="ignore") == "WEBP":
        return "webp"

    # RTF
    if buffer[:5].decode("latin1", errors="ignore") == "{\\rtf":
        return "rtf"

    # RAR
    if buffer[:6] == b"Rar!\x1a\x07":
        return "rar"

    # 7-Zip
    if buffer[:6] == b"7z\xbc\xaf'\x1c":
        return "7z"

    # GZIP
    if buffer[:2] == b"\x1f\x8b":
        return "gz"

    # ZIP-based modern Office files
    if buffer[:2] == b"PK":
        buffer_str = buffer.decode("latin1", errors="ignore")
        if "application/vnd.oasis.opendocument.text" in buffer_str:
            return "odt"
        if "application/vnd.oasis.opendocument.spreadsheet" in buffer_str:
            return "ods"
        if "application/vnd.oasis.opendocument.presentation" in buffer_str:
            return "odp"
        if "[Content_Types].xml" in buffer_str:
            if "word/document.xml" in buffer_str:
                return "docx"
            if "xl/workbook.bin" in buffer_str:
                return "xlsb"
            if "xl/workbook.xml" in buffer_str:
                return "xlsx"
            if "ppt/presentation.xml" in buffer_str:
                return "pptx"
        return "zip"

    # Legacy Office and Outlook MSG files
    ole_signature = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    if buffer[:8] == ole_signature:
        def has(text: str) -> bool:
            return text.encode("utf-16le") in buffer

        if has("__substg1.0_"):
            return "msg"
        if has("WordDocument"):
            return "doc"
        if has("Workbook") or has("Book"):
            return "xls"
        if has("PowerPoint Document"):
            return "ppt"
        return "ole"

    # Text-based formats
    sample = buffer[:4000]
    printable = sum(
        1 for b in sample
        if b in (9, 10, 13) or (32 <= b < 127) or b >= 128
    )

    if printable / len(sample) > 0.95:
        text = sample.decode("utf-8", errors="ignore").lstrip("﻿")

        email_headers = [
            r"^From:", r"^To:", r"^Subject:", r"^Date:",
            r"^MIME-Version:", r"^Message-ID:", r"^Received:",
        ]
        header_count = sum(
            1 for pattern in email_headers
            if __import__("re").search(pattern, text, __import__("re").MULTILINE)
        )
        if header_count >= 3:
            return "eml"

        if __import__("re").match(r"^\s*(<!doctype html|<html)", text, __import__("re").IGNORECASE):
            return "html"

        if __import__("re").match(r"^\s*(?:<\?xml[^>]*>\s*)?<svg(?:\s|>)", text, __import__("re").IGNORECASE):
            return "svg"

        if __import__("re").match(r"^\s*<\?xml", text):
            return "xml"

        return "txt"

    return None


def _decide_type(
    buffer: bytes,
    name_hint: str | None,
    fyi_content_type: str | None,
) -> dict[str, Any]:
    """Determine best file type."""
    detected = _sniff(buffer)
    mime_hint = MIME_TO_EXT.get(fyi_content_type.lower()) if fyi_content_type else None
    hint = name_hint or mime_hint

    # Preserve Office variants when compatible
    if detected and hint and hint in OFFICE_FAMILIES.get(detected, []):
        return {
            "ext": hint,
            "by": "file contents and file metadata",
            "warning": None,
        }

    # Normalize equivalent extensions
    if (detected == "jpg" and hint == "jpeg") or (detected == "tif" and hint == "tiff"):
        return {
            "ext": hint,
            "by": "file contents and file metadata",
            "warning": None,
        }

    # Strong file signatures take priority
    if detected and detected not in WEAK_TYPES:
        return {
            "ext": detected,
            "by": "file contents",
            "warning": (
                f"File extension hint .{hint} differs from detected type .{detected}."
                if hint and hint != detected else None
            ),
        }

    # Generic ZIP containers
    if detected == "zip" and hint:
        zip_compatible = [
            "zip", "docx", "docm", "dotx", "dotm",
            "xlsx", "xlsm", "xlsb", "xltx", "xltm",
            "pptx", "pptm", "ppsx",
            "odt", "ods", "odp",
        ]
        if hint in zip_compatible:
            return {
                "ext": hint,
                "by": "file metadata",
                "warning": "ZIP container subtype was not independently verified.",
            }
        return {
            "ext": "zip",
            "by": "file contents",
            "warning": f"File extension hint .{hint} differs from ZIP contents.",
        }

    # Generic legacy Office containers
    if detected == "ole":
        compatible = ["doc", "xls", "ppt", "msg"]
        if hint and hint in compatible:
            return {
                "ext": hint,
                "by": "file metadata",
                "warning": "Legacy Office subtype was not independently verified.",
            }
        return {
            "ext": "bin",
            "by": "unknown legacy container",
            "warning": "Could not identify the legacy Office file subtype.",
        }

    # Text-based formats
    if detected == "txt":
        text_types = ["txt", "csv", "json", "xml", "html", "htm", "md", "eml", "svg"]
        if hint and hint in text_types:
            return {"ext": hint, "by": "file metadata", "warning": None}
        if hint:
            return {"ext": hint, "by": "file metadata", "warning": "File type could not be independently verified."}
        return {"ext": "txt", "by": "file contents", "warning": None}

    # Preserve uncommon original extensions
    if hint:
        return {
            "ext": hint,
            "by": "file metadata",
            "warning": "File type could not be independently verified.",
        }

    return {
        "ext": "bin",
        "by": "unknown",
        "warning": "File bytes were retrieved, but the format is unknown.",
    }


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


async def get_document_file(client: FyiClient, arguments: dict[str, Any]) -> dict[str, Any]:
    """Download original FYI document file."""
    try:
        args = GetDocumentFileInput(**arguments)
        doc_id = args.document_id

        # 1. Verify document metadata first
        import json as json_module
        meta_response = await client._fyi_post_raw("get", doc_id)

        if not meta_response.is_success:
            return tool_error(Exception(
                f"FYI could not retrieve document metadata (HTTP {meta_response.status_code})."
            )).to_dict()

        meta_json = meta_response.json()
        doc = _as_record(meta_json.get("data"))

        if not isinstance(doc.get("id"), str) or doc["id"].lower() != doc_id.lower():
            return tool_error(ValueError("FYI did not return the requested document.")).to_dict()

        if doc.get("is_deleted") is True:
            return tool_error(ValueError("The FYI document has been deleted.")).to_dict()

        entity = _as_record(doc.get("entity"))
        job = _as_record(doc.get("job"))
        cabinet = _as_record(doc.get("cabinet"))

        document = {
            "id": doc_id,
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

        # 2. Handle link records
        if str(doc.get("document_type", "")).lower() == "link":
            return tool_success({
                "status": "no_file_to_download",
                "document": document,
                "file": None,
                "reason": "link_record",
                "note": (
                    "This is an FYI Link record. Treat it as a reference, not a downloaded file. "
                    "The linked destination has not been accessed."
                ),
            }).to_dict()

        # 3. Request the original file
        file_response = await client._fyi_post_raw("download", doc_id)

        if not file_response.is_success:
            if file_response.status_code == 404:
                return tool_success({
                    "status": "no_file_to_download",
                    "document": document,
                    "file": None,
                    "fyi_status": 404,
                    "reason": "download_not_found",
                    "note": "FYI did not return a downloadable file.",
                }).to_dict()
            return tool_error(Exception(
                f"FYI could not download the document (HTTP {file_response.status_code})."
            )).to_dict()

        disposition = file_response.headers.get("content-disposition")
        fyi_content_type = _clean_content_type(file_response.headers.get("content-type"))
        declared_bytes = file_response.headers.get("content-length")
        declared_bytes = int(declared_bytes) if declared_bytes and declared_bytes.isdigit() else None

        # Reject unexpectedly large files
        if declared_bytes and declared_bytes > MAX_DOWNLOAD_BYTES:
            return tool_success({
                "status": "too_large",
                "document": document,
                "file": {"bytes": declared_bytes, "fyi_content_type": fyi_content_type},
                "limit_bytes": MAX_DOWNLOAD_BYTES,
                "note": (
                    "This file exceeds the 100 MB MCP download limit. "
                    "A separate authorised file-transfer route is required."
                ),
            }).to_dict()

        # Avoid buffering above 10 MB if base64 is requested
        if args.include_base64 and declared_bytes and declared_bytes > MAX_BASE64_BYTES:
            return tool_success({
                "status": "too_large_for_base64",
                "document": document,
                "file": {"bytes": declared_bytes, "fyi_content_type": fyi_content_type},
                "limit_bytes": MAX_BASE64_BYTES,
                "note": (
                    "This file exceeds the 10 MB base64 return limit. "
                    "Use a separate authorised file-transfer route."
                ),
            }).to_dict()

        # 4. Read the file with a hard size limit
        read_limit = MAX_BASE64_BYTES if args.include_base64 else MAX_DOWNLOAD_BYTES

        try:
            buffer = await _read_limited(file_response, read_limit)
        except FileTooLargeError as err:
            return tool_success({
                "status": "too_large_for_base64" if args.include_base64 else "too_large",
                "document": document,
                "file": {"bytes_at_least": err.bytes, "fyi_content_type": fyi_content_type},
                "limit_bytes": err.limit,
                "note": (
                    "The download was stopped because the file exceeded the permitted size. "
                    "No partial file has been returned."
                ),
            }).to_dict()

        if len(buffer) == 0:
            return tool_error(ValueError("FYI returned an empty file.")).to_dict()

        # 5. Check for unexpected API errors
        if fyi_content_type == "application/json" and not disposition:
            try:
                possible_error = json.loads(buffer.decode("utf-8"))
                if possible_error.get("error") or possible_error.get("success") is False or possible_error.get("ok") is False:
                    return tool_error(Exception(
                        "FYI returned an error-style JSON response instead of the expected file. "
                        "No file contents were returned."
                    )).to_dict()
            except json.JSONDecodeError:
                pass

        # 6. Identify the file
        disposition_name = _name_from_disposition(disposition)
        original_name = doc.get("original_filename") if isinstance(doc.get("original_filename"), str) else None
        title = doc.get("name") if isinstance(doc.get("name"), str) else doc_id

        name_hint = (
            _ext_from_name(disposition_name) or
            _ext_from_name(original_name) or
            _ext_from_name(title)
        )

        detected = _decide_type(buffer, name_hint, fyi_content_type)
        filename = _safe_name(disposition_name or original_name or title, detected["ext"])

        mime_type = KNOWN.get(detected["ext"], fyi_content_type or "application/octet-stream")

        # 7. Calculate SHA-256 checksum
        sha256 = hashlib.sha256(buffer).hexdigest()

        file_info = {
            "filename": filename,
            "extension": "." + detected["ext"],
            "mime_type": mime_type,
            "bytes": len(buffer),
            "sha256": sha256,
            "detected_by": detected["by"],
            "detection_warning": detected["warning"],
            "fyi_content_type": fyi_content_type,
        }

        # 8. Return metadata or original content
        if not args.include_base64:
            return tool_success({
                "status": "metadata_only",
                "document": document,
                "file": file_info,
                "note": (
                    "The original file was checked successfully. "
                    "Set include_base64=true to return file contents for files up to 10 MB."
                ),
            }).to_dict()

        return tool_success({
            "status": "ok",
            "document": document,
            "file": file_info,
            "content_encoding": "base64",
            "content_base64": buffer.decode("latin1"),  # base64 is ASCII-safe
        }).to_dict()

    except Exception as err:
        if isinstance(err, (TimeoutError, asyncio.TimeoutError)):
            return tool_error(Exception(
                "FYI did not complete the request within the configured 120-second timeout."
            )).to_dict()
        return tool_error(err).to_dict()


# Import asyncio at module level
import asyncio


# Add _fyi_post_raw method to FyiClient (monkey patch for this tool)
async def _fyi_post_raw(self: FyiClient, action: str, doc_id: str) -> Any:
    """Make a raw POST request to FYI document endpoint."""
    import httpx
    base_url = self.base_url.rstrip("/")
    url = f"{base_url}/document"

    body = json.dumps({
        "metadata": {
            "action": {"value": action},
            "data": {"id": doc_id},
        },
    })

    http_client = await self._get_client()
    response = await http_client.post(
        url,
        headers={**self._headers(), "Content-Type": "application/json"},
        content=body,
        timeout=REQUEST_TIMEOUT_MS / 1000,
    )
    return response


# Monkey patch the method
FyiClient._fyi_post_raw = _fyi_post_raw


def register_document_file_tools(server: Any, client: FyiClient) -> None:
    """Register document file tools with the MCP server."""

    @server.tool(
        name="get_document_file",
        description=(
            "Use this tool when the user wants to download, retrieve, collect, copy or transfer an original FYI document. "
            "Downloads the original file without converting, extracting, summarising or modifying its contents. "
            "Supports downloadable FYI file formats including PDF, Word, Excel, macro-enabled Excel, legacy Office files, "
            "emails, images, CSV, ZIP and other file types. Returns the filename, extension, MIME type, file size and "
            "SHA-256 checksum. Set include_base64=true only when an authorised workflow explicitly requires the original "
            "file bytes as base64, subject to the 10 MB return limit. Do not pass large base64 values through the AI model. "
            "Use an authorised file-transfer workflow instead. Files exceeding the supported limits require a separate "
            "file-transfer route. Do not use MarkItDown simply to download a file. MarkItDown is only required when the "
            "file contents need to be converted into readable Markdown. For quick direct text extraction from supported "
            "PDFs or text files, use get_document_content. For document analysis requiring structured Markdown, tables or "
            "OCR, retrieve the original file and transfer it to the MarkItDown workflow where supported. Link records are "
            "references, not downloadable files. Do not access their external destinations automatically. This tool is "
            "read-only and does not modify FYI."
        ),
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    async def _get_document_file(arguments: dict[str, Any]) -> dict[str, Any]:
        return await get_document_file(client, arguments)