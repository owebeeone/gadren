"""Parse every C++ adapter regardless of the current build target."""

from __future__ import annotations

from pathlib import Path

import tree_sitter_cpp
from tree_sitter import Language, Parser


def test_braces() -> None:
    parser = Parser(Language(tree_sitter_cpp.language()))
    for path in Path("native").rglob("*"):
        if path.suffix not in {".cpp", ".h"}:
            continue
        source = path.read_bytes()
        # The GIL macros expand to a scope, and PyMODINIT_FUNC is a return type.
        for before, after in (
            (b"Py_BEGIN_ALLOW_THREADS", b"{"),
            (b"Py_END_ALLOW_THREADS", b"}"),
            (b"PyMODINIT_FUNC", b"PyObject*"),
        ):
            source = source.replace(before, after)
        nodes = [parser.parse(source).root_node]
        while nodes:
            node = nodes.pop()
            assert not node.is_error and not node.is_missing, (path, node)
            assert node.type not in ("preproc_if", "preproc_ifdef"), (
                "select whole adapters in CMake"
            )
            if node.type in (
                "for_statement",
                "for_range_loop",
                "while_statement",
                "do_statement",
                "if_statement",
            ):
                body = node.child_by_field_name(
                    "consequence" if node.type == "if_statement" else "body"
                )
                assert body is not None
                assert body.type == "compound_statement", (path, body.start_point)
            elif node.type == "else_clause":
                assert node.named_children[-1].type in (
                    "compound_statement",
                    "if_statement",
                )
            nodes.extend(node.children)
