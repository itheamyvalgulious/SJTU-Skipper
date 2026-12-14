"""Host-side installation and versioning; never imports Manim/generated code."""

from pathlib import Path

from .storage import digest, read, write


def component_context(project):
    project = Path(project)
    code = read(project / "components/lecture_layout.py")
    api = read(project / "prompts/layout-api.md")
    return {"version": digest({"code": code, "api": api}), "api": api}


def install_component(destination, project):
    write(
        Path(destination) / "lecture_layout.py",
        read(Path(project) / "components/lecture_layout.py"),
    )


def check_setup(tree):
    """Enforce the entry point without rewriting generated code."""
    import ast

    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    construct = next(
        (
            n
            for n in cls.body
            if isinstance(n, ast.FunctionDef) and n.name == "construct"
        ),
        None,
    )
    if construct is None or not construct.body:
        raise ValueError(
            "Layout harness requires construct starting with setup(self, font=...)"
        )
    first = construct.body[0]
    if (
        not isinstance(first, ast.Expr)
        or not isinstance(first.value, ast.Call)
        or not isinstance(first.value.func, ast.Name)
        or first.value.func.id != "setup"
        or not first.value.args
        or not isinstance(first.value.args[0], ast.Name)
        or first.value.args[0].id != "self"
    ):
        raise ValueError(
            "First construct statement must be setup(self, font=actual_font) from lecture_layout"
        )
    imports = [n for n in tree.body if isinstance(n, ast.ImportFrom)]
    if not any(
        n.module == "lecture_layout" and any(a.name == "setup" for a in n.names)
        for n in imports
    ):
        raise ValueError("Import setup from lecture_layout after importing manim")
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and node.attr in ("background_color", "frame_width", "frame_height")
        ):
            raise ValueError("Keep the shared harness background and frame dimensions")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            import re

            if re.fullmatch(r"#[0-9a-fA-F]{6}", node.value):
                raise ValueError(
                    "Use shared palette constants instead of per-scene hexadecimal colors"
                )
