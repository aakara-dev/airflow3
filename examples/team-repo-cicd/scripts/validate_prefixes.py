#!/usr/bin/env python3
"""Static tenant-prefix checks for a team repository (runs before upload).

  python scripts/validate_prefixes.py --tenant lion_dev --dags dags --config config/dev

The platform enforces the same rules again at parse time (cluster policies),
in the api-server (the team API user may only touch its own prefixes) and at
write time (DB guard); this gives the team fast feedback in CI.

Checks
  * dag_id literals must not claim another tenant (unprefixed ids are fine: the
    platform prefixes them automatically)
  * *conn_id=, pool=, Variable.get, Connection.get, BaseHook.get_connection
    literals must start with "{tenant}_" (pool may be "default_pool_{tenant}")
  * Jinja references {{ var.value.X }}, {{ var.json.X }}, {{ conn.X }} likewise
  * config YAML keys (variables, connections, pools) must be prefixed;
    connection passwords only as ${CI_VARIABLE} placeholders, never inline
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

import yaml

ENVS = ("dev", "uat", "intg", "prod")
TENANT_RE = re.compile(rf"^[a-z][a-z0-9]{{1,14}}_(?:{'|'.join(ENVS)})$")
CLAIM_RE = re.compile(rf"^([a-z][a-z0-9]{{1,14}}_(?:{'|'.join(ENVS)}))_")
PLACEHOLDER_RE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
TEMPLATE_REFS = (
    ("variable", re.compile(r"\bvar\.(?:value|json)\.(?:get\(\s*['\"])?([A-Za-z_][A-Za-z0-9_]*)")),
    ("connection", re.compile(r"\bconn\.(?:get\(\s*['\"])?([A-Za-z_][A-Za-z0-9_]*)")),
)
LOOKUPS = {
    ("Variable", "get"): "variable",
    ("Connection", "get"): "connection",
    ("BaseHook", "get_connection"): "connection",
}


def _owned(value: str, tenant: str) -> bool:
    return value.startswith(f"{tenant}_")


def _literal(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def check_python(path: Path, tenant: str) -> list[str]:
    errors: list[str] = []

    def err(node: ast.AST, msg: str) -> None:
        errors.append(f"{path}:{getattr(node, 'lineno', 0)}: {msg}")

    def need(node: ast.AST, value: str, kind: str) -> None:
        if not _owned(value, tenant):
            err(node, f"{kind} {value!r} must start with '{tenant}_'")

    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                name = ""

            if name in ("DAG", "dag"):
                dag_id = _literal(node.args[0]) if node.args else None
                for kw in node.keywords:
                    if kw.arg == "dag_id":
                        dag_id = _literal(kw.value)
                claim = CLAIM_RE.match(dag_id or "")
                if claim and claim.group(1) != tenant:
                    err(node, f"dag_id {dag_id!r} claims tenant {claim.group(1)!r}")

            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                kind = LOOKUPS.get((func.value.id, func.attr))
                if kind:
                    key = _literal(node.args[0]) if node.args else None
                    for kw in node.keywords:
                        if kw.arg in ("key", "conn_id"):
                            key = _literal(kw.value)
                    if key is not None:
                        need(node, key, kind)

            for kw in node.keywords:
                value = _literal(kw.value)
                if value is None or kw.arg is None:
                    continue
                if kw.arg.endswith("conn_id"):
                    need(kw.value, value, kw.arg)
                elif kw.arg == "pool" and value != f"default_pool_{tenant}":
                    need(kw.value, value, "pool")

        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for kind, pattern in TEMPLATE_REFS:
                for ref in pattern.findall(node.value):
                    need(node, ref, f"templated {kind}")
    return errors


def check_config(path: Path, tenant: str) -> list[str]:
    errors: list[str] = []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return [f"{path}: must be a mapping of key -> definition"]
    for key, spec in data.items():
        if not _owned(str(key), tenant):
            errors.append(f"{path}: key {key!r} must start with '{tenant}_'")
        password = spec.get("password") if isinstance(spec, dict) else None
        if password is not None and not PLACEHOLDER_RE.fullmatch(str(password)):
            errors.append(
                f"{path}: {key!r} has an inline password; use a ${{CI_VARIABLE}} placeholder "
                "(masked, protected GitLab CI variable)"
            )
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tenant", required=True, help="{team}_{env}, e.g. lion_dev")
    ap.add_argument("--dags", type=Path, default=Path("dags"))
    ap.add_argument("--config", type=Path, help="directory with variables/connections/pools.yaml")
    args = ap.parse_args(argv)

    if not TENANT_RE.match(args.tenant):
        print(f"invalid tenant {args.tenant!r}")
        return 2

    errors: list[str] = []
    for f in sorted(args.dags.rglob("*.py")):
        try:
            errors += check_python(f, args.tenant)
        except SyntaxError as exc:
            errors.append(f"{f}:{exc.lineno}: syntax error: {exc.msg}")
    if args.config:
        for name in ("variables.yaml", "connections.yaml", "pools.yaml"):
            if (args.config / name).exists():
                errors += check_config(args.config / name, args.tenant)

    for e in errors:
        print(e)
    print(f"{len(errors)} prefix violation(s) for tenant {args.tenant}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
