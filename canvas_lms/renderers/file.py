from __future__ import annotations

from ..core.file import TreeNode
from ..i18n import translate

DIR_ICON = "📂"
FILE_ICON = "📄"
LOCK_ICON = "🔒"


def _render_node(node: TreeNode, depth: int, language: str) -> list[str]:
    icon = DIR_ICON if node.is_dir else FILE_ICON
    lock = ""
    if node.locked:
        lock = f" {LOCK_ICON}{translate(language, 'files.locked')}"
    indent = "  " * depth
    lines = [f"{indent}- {icon} {node.name}{lock}"]
    for child in node.children:
        lines.extend(_render_node(child, depth + 1, language))
    return lines


def render_file_tree(roots: list[TreeNode], language: str) -> str:
    lines: list[str] = []
    for node in roots:
        lines.extend(_render_node(node, 0, language))
    return "\n".join(lines)
