"""Get document file tool for FYI Docs."""

import base64
from typing import Any

from pydantic import BaseModel, Field

from ..client import FyiClient
from ..utils.response import tool_error, tool_success

# FYI category that holds the year
YEAR_CATEGORY_ID = 201539
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_BASE64_BYTES = 10 * 1024 * 1024  # 10 MB

KNOWN: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "doc": "application/msword",
    "xls": "application/vnd.ms-excel",
    "ppt": "application/vnd.ms-powerpoint",
    "msg": "application/vnd.ms-outlook",
    "eml": "message/rfc822",
    "csv": "text/csv",
    "txt": "text/plain",
    "html": "text/html",
    "htm": "text/html",
    "xml": "application/xml",
    "json": "application/json",
    "rtf": "application/rtf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "zip": "application/zip",
}

WEAK = {"zip", "ole", "txt"}


class GetDocumentFileInput(BaseModel):
    """Input schema for get_document_file tool."""
    document_id: str = Field(..., description="Document id (a GUID) from find_client_documents")
    include_base64: bool = Field(default=False, description="true = also return the file contents as base64 text (up to 10 MB). Leave false to get only the details.")


def _fyi_headers(client: FyiClient) -> dict[str, str]:
    """Get FYI headers from client."""
    return client._headers()


def year_of(doc: dict[str, Any]) -> str | None:
    """Extract year from document categories."""
    cats = doc.get("categories", []) if isinstance(doc.get("categories"), list) else []
    c = next((x for x in cats if x.get("category_id") == YEAR_CATEGORY_ID), None)
    return str(c["name"]) if c and c.get("name") is not None else None


def name_from_disposition(h: str | None) -> str | None:
    """Extract filename from Content-Disposition header."""
    if not h:
        return None
    import re
    star = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", h)
    if star:
        try:
            from urllib.parse import unquote
            return unquote(star.group(1).strip())
        except Exception:
            return star.group(1).strip()
    plain = re.search(r'filename\s*=\s*"?([^";]+)"?', h, re.IGNORECASE)
    return plain.group(1).strip() if plain else None


def ext_from_name(name: Any) -> str | None:
    """Extract known extension from a filename."""
    if not isinstance(name, str):
        return None
    import re
    m = re.search(r"\.([A-Za-z0-9]{1,5})$", name.strip())
    if not m:
        return None
    e = m.group(1).lower()
    return e if e in KNOWN else None


def sniff(buf: bytes) -> str | None:
    """Detect file type from file contents."""
    if len(buf) == 0:
        return None
    s4 = buf[:4]
    if s4 == b"%PDF":
        return "pdf"
    if s4[0] == 0x89 and s4[1:4] == b"PNG":
        return "png"
    if buf[0] == 0xff and buf[1] == 0xd8 and buf[2] == 0xff:
        return "jpg"
    if s4 == b"GIF8":
        return "gif"
    if (buf[0] == 0x49 and buf[1] == 0x49 and buf[2] == 0x2a and buf[3] == 0) or \
       (buf[0] == 0x4d and buf[1] == 0x4d and buf[2] == 0 and buf[3] == 0x2a):
        return "tif"
    if buf[:5] == b"{\\rtf":
        return "rtf"

    if buf[0] == 0x50 and buf[1] == 0x4b:  # zip container
        content = buf.decode("latin1", errors="ignore")
        if "word/" in content:
            return "docx"
        if "xl/" in content:
            return "xlsx"
        if "ppt/" in content:
            return "pptx"
        return "zip"

    if buf[0] == 0xd0 and buf[1] == 0xcf and buf[2] == 0x11 and buf[3] == 0xe0:
        # old Office container
        content = buf.decode("utf-16le", errors="ignore")
        if "__substg1.0_" in content:
            return "msg"
        if "WordDocument" in content:
            return "doc"
        if "Workbook" in content:
            return "xls"
        if "PowerPoint Document" in content:
            return "ppt"
        return "ole"

    sample = buf[:4000]
    printable = sum(1 for b in sample if b == 9 or b == 10 or b == 13 or (32 <= b < 127) or b >= 128)
    if printable / len(sample) > 0.95:
        text = sample.decode("utf-8", errors="ignore")
        if text.lstrip().startswith(("<!doctype html", "<html")):
            return "html"
        if text.lstrip().startswith("<?xml"):
            return "xml"
        if any(text.startswith(h + ":") for h in ("Received", "Return-Path", "MIME-Version", "From", "Date", "Message-ID")) and "Subject:" in text:
            return "eml"
        return "txt"
    return None


def decide_type(buf: bytes, name_hint: str | None) -> tuple[str, str]:
    """Decide file type from contents and name hint."""
    sniffed = sniff(buf)
    if sniffed and sniffed not in WEAK:
        return sniffed, "file contents"
    if name_hint:
        return name_hint, "file name"
    if sniffed and sniffed != "ole":
        return sniffed, "file contents"
    return "", "unknown"


def safe_name(base: str, ext: str) -> str:
    """Create a safe filename."""
    import re
    n = re.sub(r'[\\/:*?"<>|\r\n]+', "_", base).strip()[:150] or "document"
    if ext and not n.lower().endswith("." + ext):
        n += "." + ext
    return n


async def get_document_file(client: FyiClient, args: GetDocumentFileInput) -> Any:
    """Download one document from FYI by its id, of any file type."""
    try:
        id = args.document_id

        # 1. Document details and the file, at the same time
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

        document = {
            "id": id,
            "name": doc.get("name"),
            "document_type": doc.get("document_type"),
            "cabinet": (doc.get("cabinet") or {}).get("name"),
            "job_name": (doc.get("job") or {}).get("name"),
            "client_id": (doc.get("entity") or {}).get("id"),
            "year": year_of(doc),
            "created_on": doc.get("created_on"),
            "thread_id": doc.get("thread_id"),
        }

        # 2. No file behind this document (for example a Link record)
        if not file_res.is_success:
            if file_res.status_code == 404:
                is_link = document.get("document_type") == "Link"
                return tool_success({
                    "status": "no_file_to_download",
                    "document": document,
                    "link_address": (is_link and isinstance(doc.get("details"), str) and doc["details"][:300]) or None,
                    "note": (is_link
                        and "This is a Link record, not an uploaded file. There is nothing to download.")
                        or "FYI has no downloadable file for this document (status 404).",
                })
            return tool_error(Exception(f"FYI could not download this document (status {file_res.status_code})."))

        disposition = file_res.headers.get("content-disposition")
        fyi_content_type = file_res.headers.get("content-type")

        # 3. Too big to download here
        declared = int(file_res.headers.get("content-length", 0))
        if declared > MAX_DOWNLOAD_BYTES:
            return tool_success({
                "status": "too_large",
                "document": document,
                "file": {"bytes": declared, "fyi_content_type": fyi_content_type},
                "note": "This file is over 100 MB, so it was not downloaded.",
            })

        buf = file_res.content
        if len(buf) > MAX_DOWNLOAD_BYTES:
            return tool_success({
                "status": "too_large",
                "document": document,
                "file": {"bytes": len(buf), "fyi_content_type": fyi_content_type},
                "note": "This file is over 100 MB, so it was not returned.",
            })

        # 4. Work out the file type and a proper file name
        disposition_name = name_from_disposition(disposition)
        original_name = doc.get("original_filename") if isinstance(doc.get("original_filename"), str) else None
        name_hint = ext_from_name(disposition_name) or ext_from_name(original_name) or ext_from_name(doc.get("name"))
        ext, by = decide_type(buf, name_hint)
        base_name = disposition_name or original_name or (doc.get("name") if isinstance(doc.get("name"), str) else id)

        file_info = {
            "filename": safe_name(base_name, ext),
            "extension": "." + ext if ext else "",
            "mime_type": KNOWN.get(ext, "application/octet-stream") if ext else "application/octet-stream",
            "bytes": len(buf),
            "detected_by": by,
            "fyi_content_type": fyi_content_type,
        }

        # 5. Return the details, and the file itself only if asked and small enough
        if not args.include_base64:
            return tool_success({
                "status": "metadata_only",
                "document": document,
                "file": file_info,
                "note": "File contents were not included. Set include_base64 to true to get them (files up to 10 MB).",
            })

        if len(buf) > MAX_BASE64_BYTES:
            return tool_success({
                "status": "too_large_for_base64",
                "document": document,
                "file": file_info,
                "note": "This file is over 10 MB, so it was not returned as base64. Use the download link route for large files.",
            })

        return tool_success({
            "status": "ok",
            "document": document,
            "file": file_info,
            "content_base64": base64.b64encode(buf).decode("ascii"),
        })

    except Exception as err:
        return tool_error(err)


# Tool definition for MCP registration
GET_DOCUMENT_FILE_TOOL = {
    "name": "get_document_file",
    "title": "Download one FYI document as a file",
    "description": (
        "Downloads one document from FYI by its id (from find_client_documents), of any file type "
        "(PDF, Word, Excel, email, image, and so on). Returns the file name, extension, mime type and size. "
        "Set include_base64 to true only when the file must be passed to a Power Automate flow; "
        "the file contents are then returned as base64 text (files up to 10 MB). "
        "Link records have no file and return no_file_to_download. Never guess contents. Read-only."
    ),
    "inputSchema": GetDocumentFileInput.model_json_schema(),
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "handler": get_document_file,
}
