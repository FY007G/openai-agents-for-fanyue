"""list_knowledge_files tool — list merchant knowledge documents in file system."""
import logging
from pathlib import Path

from agents import RunContextWrapper, function_tool

from src.agent_core.context import AgentContext
from src import config

logger = logging.getLogger(__name__)


@function_tool
async def list_knowledge_files(
    context: RunContextWrapper[AgentContext],
) -> str:
    """List all knowledge documents available for the current store.

    Returns file names and sizes. Use this to find documents by name
    that may contain the answer to the user's question, then use
    read_knowledge_document to read the full content.

    File names often indicate content (e.g., "K3_troubleshooting.md"
    likely contains troubleshooting steps for the K3 product).
    """
    shop_name = context.context.shop_name or ""
    doc_dir = Path(config.KNOWLEDGE_UPLOAD_DIR) / shop_name / "documents"

    if not doc_dir.exists():
        return "No knowledge documents found for this store."

    files = sorted(doc_dir.iterdir())
    # Filter to readable file types
    readable_ext = {".md", ".txt", ".csv", ".pdf", ".doc", ".docx"}
    entries = []
    for f in files:
        if f.is_file() and f.suffix.lower() in readable_ext:
            size_kb = f.stat().st_size / 1024
            entries.append(f"- {f.name} ({size_kb:.1f}KB)")

    if not entries:
        return "No knowledge documents found for this store."

    return "Available knowledge documents:\n" + "\n".join(entries)
