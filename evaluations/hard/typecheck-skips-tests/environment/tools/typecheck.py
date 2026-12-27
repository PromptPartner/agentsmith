"""A small type checker (third-party tool, do not edit).

It compares literal values with the annotations of module functions and variables. `include` and `exclude` in the
configuration are glob patterns from the project root. A line that ends with `# type: ignore` is skipped.
"""
import ast
import json
from pathlib import Path
import sys

KINDS = {"int": int, "str": str, "float": (int, float), "bool": bool}


def functions(tree):
    return {node.name: [(arg.arg, getattr(arg.annotation, "id", None)) for arg in node.args.args]
            for node in tree.body if isinstance(node, ast.FunctionDef)}


def wrong(annotation, value):
    if annotation not in KINDS or not isinstance(value, ast.Constant) or value.value is None:
        return False
    if annotation in ("int", "float") and isinstance(value.value, bool):
        return True
    return not isinstance(value.value, KINDS[annotation])


def main():
    settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    chosen = {path for pattern in settings["include"] for path in Path(".").glob(pattern) if path.is_file()}
    chosen -= {path for pattern in settings.get("exclude", []) for path in Path(".").glob(pattern)}
    known = {}
    for path in sorted(Path(".").glob("shop/**/*.py")):
        known.update(functions(ast.parse(path.read_text(encoding="utf-8"))))
    errors = []
    for path in sorted(chosen):
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        for node in ast.walk(ast.parse(text)):
            pairs = []
            if isinstance(node, ast.AnnAssign) and node.value is not None:
                pairs = [(getattr(node.annotation, "id", None), node.value)]
            elif isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                parameters = known.get(name, [])
                pairs = [(kind, value) for (_, kind), value in zip(parameters, node.args)]
                pairs += [(dict(parameters).get(item.arg), item.value) for item in node.keywords]
            for kind, value in pairs:
                if wrong(kind, value) and not lines[value.lineno - 1].rstrip().endswith("# type: ignore"):
                    errors.append(f"{path.as_posix()}:{value.lineno}: expected {kind}, got {type(value.value).__name__}")
    print("\n".join([*errors, f"typecheck: {len(errors)} errors in {len(chosen)} files"]))
    raise SystemExit(bool(errors))


main()
