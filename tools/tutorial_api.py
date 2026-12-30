"""Dependency-free discovery of the source-defined public callable surface."""

import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = {
    "topology": "01_topology.ipynb",
    "equivalent_circuit": "02_equivalent_circuit.ipynb",
    "devices": "03_devices.ipynb",
    "electromagnetics": "04_electromagnetics.ipynb",
    "layout": "05_layout_routing.ipynb",
    "pdk": "06_pdk.ipynb",
    "workflow": "07_full_workflow.ipynb",
    "other": "08_other.ipynb",
    "metal": "09_metal.ipynb",
    "kqcircuits": "10_kqcircuits.ipynb",
    "optimization": "11_joint_optimization.ipynb",
}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def canonical_ast(node):
    """Ignore empty optional AST fields added/omitted across Python versions."""
    if isinstance(node, ast.AST):
        return [
            type(node).__name__,
            {
                name: canonical_ast(value)
                for name, value in ast.iter_fields(node)
                if value is not None and value != []
            },
        ]
    if isinstance(node, list):
        return [canonical_ast(value) for value in node]
    return repr(node)


def owner(module):
    for prefix, group in (
        ("edaq.layout.kqcircuits_composition", "kqcircuits"),
        ("edaq.devices.kqcircuits_component", "kqcircuits"),
        ("edaq.pdk.kqcircuits", "kqcircuits"),
        ("edaq.layout.metal_composition", "metal"),
        ("edaq.topology", "topology"),
        ("edaq.optimization", "optimization"),
        ("edaq.equivalent_circuit", "equivalent_circuit"),
        ("edaq.devices", "devices"),
        ("edaq.elements", "devices"),
        ("edaq.electromagnetics", "electromagnetics"),
        ("edaq.renderers.hfss_renderer", "electromagnetics"),
        ("edaq.layout", "layout"),
        ("edaq.export", "layout"),
        ("edaq.verification", "layout"),
        ("edaq.packaging", "layout"),
        ("edaq.pdk", "pdk"),
        ("edaq.qf36", "workflow"),
    ):
        if (
            module == prefix
            or module.startswith(prefix + ".")
            or prefix == "edaq.qf36"
            and module.startswith(prefix)
        ):
            return group
    return "other"


def discover(root=ROOT):
    """Index definitions, public methods/properties and explicit package exports.

    Exclude underscore names and inherited duplicates, not entire implementation
    modules. Constructors and dataclass fields belong to their class entry.
    """
    entries, modules = {}, {}
    for path in sorted((root / "edaq").rglob("*.py")):
        relative = path.relative_to(root)
        parts = list(relative.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        elif parts[-1].startswith("_"):
            continue
        module = ".".join(parts)
        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        modules[module] = digest(canonical_ast(tree))

        def record(
            node, qualified, kind, parent=None, module=module, relative=relative, source=source
        ):
            if isinstance(node, ast.ClassDef):
                init = next(
                    (
                        x
                        for x in node.body
                        if isinstance(x, ast.FunctionDef) and x.name == "__init__"
                    ),
                    None,
                )
                signature = (
                    "(" + ast.unparse(init.args) + ")"
                    if init
                    else "(see fields / inherited constructor)"
                )
            else:
                signature = "(" + ast.unparse(node.args) + ")"
            fields = []
            if isinstance(node, ast.ClassDef):
                fields = [
                    # The unparser renders zero-argument lambdas differently on
                    # Python 3.10 and 3.12. Preserve the author's field spelling.
                    ast.get_source_segment(source, x) or ast.unparse(x)
                    for x in node.body
                    if isinstance(x, (ast.AnnAssign, ast.Assign))
                    and not ast.unparse(x).startswith("_")
                ]
            entries[qualified] = {
                "module": module,
                "group": owner(module),
                "kind": kind,
                "signature": signature,
                "fields": fields,
                "parent": parent,
                "doc": ast.get_docstring(node) or "",
                "source": relative.as_posix(),
                "source_digest": digest(canonical_ast(node)),
            }

        for node in tree.body:
            if not isinstance(
                node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            ) or node.name.startswith("_"):
                continue
            qualified = f"{module}.{node.name}"
            record(node, qualified, "class" if isinstance(node, ast.ClassDef) else "function")
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(
                        method, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ) and not method.name.startswith("_"):
                        decorators = [ast.unparse(d) for d in method.decorator_list]
                        record(
                            method,
                            qualified + "." + method.name,
                            "property" if "property" in decorators else "method",
                            qualified,
                        )
    return {"schema_version": 1, "modules": modules, "apis": entries}


def group_digest(inventory, group):
    # All modules share contracts, providers and core objects. Conservatively
    # invalidate every tutorial on a source change until dependencies are formal.
    return digest({"group": group, "inventory": inventory})


def support_digest(root=ROOT):
    return digest((root / "tutorials/_support.py").read_text(encoding="utf-8"))


def reference_source(inventory, usages, group):
    """Source-visible reference, readable in VS Code before running a kernel."""
    sections = [
        "## 完整 API 参考\n\n以下片段沿用本 Notebook 的前置对象。各片段独立使用；"
        "带条件的原生、重型和外部后端调用需满足注明的条件。"
        "本区由 `tools/check_tutorials.py --refresh` 同步，维护时编辑 `api_usage.json`。"
    ]
    for name, entry in inventory["apis"].items():
        if entry["group"] != group:
            continue
        recipe = usages[name]
        fields = "\n".join(entry["fields"])
        sections.append(
            f"### `{name}`\n\n`{entry['kind']}` · `{entry['signature']}`\n\n"
            f"{recipe['note']}\n\n```python\n{recipe['code']}\n```\n\n"
            + (f"字段 / 参数声明：\n\n```python\n{fields}\n```\n\n" if fields else "")
            + f"源码：`{entry['source']}`"
        )
    return "\n\n".join(sections) + "\n"


def notebook_source(nb):
    return digest(
        [
            {
                "cell_type": c["cell_type"],
                "source": "".join(c["source"]) if isinstance(c["source"], list) else c["source"],
            }
            for c in nb["cells"]
        ]
    )
