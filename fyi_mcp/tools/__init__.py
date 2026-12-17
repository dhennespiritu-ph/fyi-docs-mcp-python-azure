"""FYI MCP Tools package."""
from .documents import register_document_tools
from .clients import register_client_tools
from .jobs import register_job_tools
from .tasks import register_task_tools
from .cabinets import register_cabinet_tools
from .connection import register_connection_tools
from .client_documents import register_client_document_tools
from .document_content import register_document_content_tools
from .document_file import register_document_file_tools
from .document_index import register_document_index_tools

__all__ = [
    "register_document_tools",
    "register_client_tools",
    "register_job_tools",
    "register_task_tools",
    "register_cabinet_tools",
    "register_connection_tools",
    "register_client_document_tools",
    "register_document_content_tools",
    "register_document_file_tools",
    "register_document_index_tools",
]