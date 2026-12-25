"""Canvas folder/file tree construction."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t\x00-\x1f]', "_", name)
    cleaned = cleaned.strip(" .")
    return cleaned or "attachment"


@dataclass(slots=True)
class TreeNode:
    id: int
    name: str
    parent_id: int | None = None
    size: int | None = None
    locked: bool = False
    parent: TreeNode | None = None
    children: list[TreeNode] = field(default_factory=list)
    is_dir: bool = False

    @property
    def is_root(self) -> bool:
        return self.parent_id is None

    @property
    def path(self) -> str:
        names: list[str] = []
        node: TreeNode | None = self
        while node is not None:
            names.append(node.name)
            node = node.parent
        return "/".join(reversed(names))


def build_file_tree(folders: Iterable[Any], files: Iterable[Any]) -> list[TreeNode]:
    roots: list[TreeNode] = []
    nodes: dict[int, TreeNode] = {}
    folder_list = list(folders)

    for folder in folder_list:
        nodes[folder.id] = TreeNode(
            id=folder.id,
            name=folder.name,
            parent_id=folder.parent_folder_id,
            is_dir=True,
        )
    for folder in folder_list:
        parent_id = folder.parent_folder_id
        if parent_id not in nodes:
            roots.append(nodes[folder.id])
        else:
            parent = nodes[parent_id]
            parent.children.append(nodes[folder.id])
            nodes[folder.id].parent = parent

    for file_obj in files:
        node = TreeNode(
            id=file_obj.id,
            name=file_obj.display_name,
            parent_id=file_obj.folder_id,
            size=file_obj.size,
            locked=bool(getattr(file_obj, "locked_for_user", False)),
        )
        parent = nodes.get(node.parent_id) if node.parent_id is not None else None
        if parent is None:
            roots.append(node)
        else:
            parent.children.append(node)
            node.parent = parent
    return roots
