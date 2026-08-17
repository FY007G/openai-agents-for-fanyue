"""read_knowledge_document tool — read complete content of a merchant knowledge document."""
import logging
from pathlib import Path

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src import config

logger = logging.getLogger(__name__)

_MAX_CONTENT_CHARS = 20000


@function_tool
async def read_knowledge_document(
    context: RunContextWrapper[AgentContext],
    file_name: str,
) -> str:
    """Read the complete content of a knowledge document.

    Use this when knowledge_search returns an insufficient chunk, or when
    you identified a relevant file from list_knowledge_files. For
    multi-step processes, full specs, or troubleshooting flows, reading
    the full document provides better context than RAG chunks.

    Args:
        file_name: The document file name (from knowledge_search results
                   or list_knowledge_files).
    """
    shop_name = context.context.shop_name or ""
    doc_dir = Path(config.KNOWLEDGE_UPLOAD_DIR) / shop_name / "documents"

    # Security: resolve and ensure path stays within the shop's document directory
    file_path = (doc_dir / file_name).resolve()
    if not str(file_path).startswith(str(doc_dir.resolve())):
        logger.warning(f"[read_knowledge_document] Path traversal blocked: {file_name}")
        return "Access denied: invalid file path."

    if not file_path.exists():
        return f"Document not found: {file_name}. Use list_knowledge_files to see available documents."

    if not file_path.is_file():
        return f"Not a file: {file_name}"

    # Read based on file type
    suffix = file_path.suffix.lower()

    try:
        if suffix in (".md", ".txt", ".csv"):
            content = file_path.read_text(encoding="utf-8", errors="replace")
        elif suffix == ".pdf":
            content = _read_pdf(file_path)
        elif suffix in (".doc", ".docx"):
            content = _read_docx(file_path)
        else:
            return f"Unsupported file type: {suffix}"

        if not content.strip():
            return f"Document '{file_name}' appears to be empty."

        # Truncate very large documents
        if len(content) > _MAX_CONTENT_CHARS:
            truncated = content[:_MAX_CONTENT_CHARS]
            return (
                f"Document: {file_name}\n\n"
                f"{truncated}\n\n"
                f"[Document truncated at {_MAX_CONTENT_CHARS} characters. "
                f"The full document is {len(content)} characters.]"
            )

        return f"Document: {file_name}\n\n{content}"

    except Exception as e:
        logger.error(f"[read_knowledge_document] Error reading {file_name}: {e}")
        return f"Failed to read document '{file_name}': {str(e)[:200]}"


def _read_pdf(path: Path) -> str:
    """Extract text from a PDF file."""
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            pages = []
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    pages.append(text)
            return "\n\n".join(pages)
    except ImportError:
        return "[PDF reading requires pdfplumber. Install with: pip install pdfplumber]"
    except Exception as e:
        return f"[PDF read error: {str(e)[:200]}]"


def _read_docx(path: Path) -> str:
    """Extract text from a DOCX file."""
    try:
        from docx import Document
        doc = Document(str(path))
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        return "\n".join(paragraphs)
    except ImportError:
        return "[DOCX reading requires python-docx. Install with: pip install python-docx]"
    except Exception as e:
        return f"[DOCX read error: {str(e)[:200]}]"
