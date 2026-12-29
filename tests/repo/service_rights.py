"""What each service does in assist-db against what the migrations let its role do.

Both sides are read from the sources: the rights from the `GRANT` and `REVOKE` of the
migrations in their order, the needs from the SQL of the store methods (`app/db`) that
the code of a service calls. Nothing is run, so a path no test takes counts as well.
"""

from __future__ import annotations

import ast
import functools
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from papaia_kit.audit.outbox import OutboxStatements

from app.db.audit_outbox import _statement

SRC = Path(__file__).resolve().parents[2] / "src"
DB = SRC / "app" / "db"
MIGRATIONS = DB / "migrations"
MAIN = "app.services.main"
# The functions of `main` that open stores with the role of a service.
# `test_service_rights` holds that none is missing.
OPENED_IN = {
    "assist_core": ("person_gate", "_worker", "_core"),
    "assist_gate": ("_gate", "_gate_stopped"),
    "assist_api": (
        "stop_settings",
        "installation_from_env",
        "room_settings",
        "reminder_settings",
        "personal_area_settings",
        "build",
        "with_audit_delivery",
    ),
    "assist_timer": (),
}
# Opened by every service with a database: the audit rows outside a transaction.
SHARED = ("audit_store",)
# One-shot steps with the role of the owner, which has every right.
OWNER = ("migrate_from_env", "erasure_replay_from_env", "post_restore_from_env")
MODULES = {"assist_timer": "app.timer.main"}

_VERB = re.compile(r"\s*(SELECT|INSERT|UPDATE|DELETE|WITH|TABLE)\b", re.IGNORECASE)
_WORD = re.compile(r"[a-z_][a-z0-9_]*")


# -- the rights -----------------------------------------------------------------------


@dataclass
class Rights:
    """The rights after every migration: table-wide, per column, and on functions."""

    columns: dict[str, set[str]] = field(default_factory=dict)
    tables: set[tuple[str, str, str]] = field(default_factory=set)  # role, right, table
    parts: set[tuple[str, str, str, str]] = field(default_factory=set)  # and the column
    functions: dict[str, set[str]] = field(default_factory=dict)  # name -> roles

    def lacks(self, role: str, need: Need) -> bool:
        if need.right == "EXECUTE":
            return not {role, "public"} & self.functions.get(need.target, set())
        if (role, need.right, need.target) in self.tables:
            return False
        own = {c for r, k, t, c in self.parts if (r, k, t) == (role, need.right, need.target)}
        return not own or not need.columns <= own


@dataclass(frozen=True)
class Need:
    right: str
    target: str
    columns: frozenset[str] = frozenset()


def _plain(sql: str) -> str:
    """The statements alone: no comment, no function body, no text in quotes."""
    sql = re.sub(r"--[^\n]*", "", sql)
    sql = re.sub(r"(\$[a-z]*\$).*?\1", "$$", sql, flags=re.DOTALL)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def _split(text: str) -> list[str]:
    """At the commas outside parentheses."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            out.append(text[start:i])
            start = i + 1
    return [*out, text[start:]]


def _name(text: str) -> str:
    return text.strip().split("(")[0].strip().removeprefix("assist.").lower()


def _create(rights: Rights, statement: str) -> None:
    found = re.match(r"create table (?:if not exists )?assist\.(\w+) \((.*)\)", statement)
    if found:
        first = (part.split()[0] for part in _split(found[2]) if part.split())
        no_column = {"primary", "unique", "check", "foreign", "constraint", "exclude"}
        rights.columns[found[1]] = {c for c in first if c not in no_column}
    found = re.match(r"alter table (?:only )?assist\.(\w+) (.*)", statement)
    if found:
        added = re.findall(r"add column (?:if not exists )?(\w+)", found[2])
        rights.columns.setdefault(found[1], set()).update(added)
    found = re.match(r"create (or replace )?function assist\.(\w+)", statement)
    if found:
        # PostgreSQL lets everybody call a new function; replacing one keeps its rights.
        rights.functions.setdefault(found[2], {"public"})
    found = re.match(r"drop function (?:if exists )?(.*)", statement)
    for name in _split(found[1]) if found else ():
        rights.functions.pop(_name(name), None)


def _grant(rights: Rights, statement: str) -> None:
    found = re.match(r"(grant|revoke) (.*?) on (.*) (?:to|from) (.*)", statement)
    if not found:
        return
    give, what, target, roles = found[1] == "grant", found[2], found[3], _split(found[4])
    roles = [r.strip() for r in roles]
    if target.startswith("function "):
        for name in _split(target.removeprefix("function ")):
            held = rights.functions.setdefault(_name(name), {"public"})
            held.update(roles) if give else held.difference_update(roles)
        return
    if target.startswith(("schema ", "database ", "all ", "sequence ")):
        return
    tables = [_name(t.strip().removeprefix("table ")) for t in _split(target)]
    for part in _split(what):
        right, _, cols = part.strip().partition("(")
        names = [c.strip() for c in cols.rstrip(") ").split(",") if c.strip()]
        every = right.strip() in ("all", "all privileges")
        for right_ in ("select", "insert", "update", "delete") if every else (right.strip(),):
            for role in roles:
                for table in tables:
                    wide = (role, right_.upper(), table)
                    new = {(*wide, c) for c in names}
                    if give:
                        rights.parts |= new
                        rights.tables |= set() if names else {wide}
                    elif names:
                        rights.parts -= new
                    else:
                        # Taking a right from a table takes it from its columns too.
                        rights.tables -= {wide}
                        rights.parts = {p for p in rights.parts if p[:3] != wide}


def rights_of(without: Iterable[str] = ()) -> Rights:
    """The rights after the migrations; `without` leaves out the GRANTs of some of them."""
    rights = Rights()
    left_out = tuple(without)
    for path in sorted(MIGRATIONS.glob("*.sql")):
        for raw in _plain(path.read_text(encoding="utf-8")).split(";"):
            statement = " ".join(raw.split()).lower()
            _create(rights, statement)
            if not path.name.startswith(left_out or ("-",)):
                _grant(rights, statement)
    return rights


# -- the needs ------------------------------------------------------------------------


def _columns(sql: str, table: str, rights: Rights) -> frozenset[str]:
    known = rights.columns.get(table, set())
    if re.search(r"(?:select|returning|,|\w+\.)\s*\*", sql):
        return frozenset(known)
    return frozenset(known & set(_WORD.findall(sql)))


def needs_of(sql: str, rights: Rights) -> set[Need]:
    """The rights one statement needs, with those of its conditions and conflicts."""
    text = " ".join(_plain(sql).split()).lower()
    out: set[Need] = set()

    def need(right: str, table: str, columns: frozenset[str]) -> None:
        if table in rights.columns:
            out.add(Need(right, table, columns))

    for name in re.findall(r"\bassist\.(\w+)\s*\(", text):
        if name not in rights.columns:
            out.add(Need("EXECUTE", name))
    end = r"(?=\bwhere\b|\breturning\b|$)"
    for m in re.finditer(r"\binsert into assist\.(\w+)(?: as \w+)? ?\(([^)]*)\)", text):
        # Up to the next statement of a WITH.
        table, rest = m[1], text[m.end() :].split(" insert into ")[0]
        need("INSERT", table, _columns(m[2], table, rights))
        conflict = re.search(r"\bon conflict\b(?: ?\(([^)]*)\))?(.*)", rest)
        if conflict and conflict[1]:
            need("SELECT", table, _columns(conflict[1], table, rights))
        if conflict and " do update set " in conflict[2]:
            body = conflict[2].split(" do update set ")[1]
            sets = re.split(r"\bwhere\b|\breturning\b", body)[0]
            targets = " ".join(part.split("=")[0] for part in _split(sets))
            need("UPDATE", table, _columns(targets, table, rights))
        back = re.search(r"\breturning (.*)", rest)
        if back:
            need("SELECT", table, _columns("returning " + back[1], table, rights))
    for m in re.finditer(rf"\bupdate assist\.(\w+)(?: (?:as )?\w+)? set (.*?){end}", text):
        table = m[1]
        targets = " ".join(part.split("=")[0] for part in _split(m[2]))
        need("UPDATE", table, _columns(targets, table, rights))
        values = " ".join(part.partition("=")[2] for part in _split(m[2]))
        read = _columns(values + " " + text[m.end() :], table, rights)
        if read:
            need("SELECT", table, read)
    for m in re.finditer(r"\bdelete from assist\.(\w+)(.*)", text):
        need("DELETE", m[1], frozenset())
        if re.search(r"\bwhere\b|\breturning\b", m[2]):
            need("SELECT", m[1], _columns(m[2], m[1], rights))
    for m in re.finditer(r"(\bdelete )?\b(?:from|join|using) assist\.(\w+)\b(?! ?\()", text):
        if not m[1]:
            need("SELECT", m[2], _columns(text, m[2], rights))
            if re.search(r"\bfor (?:no key )?update\b", text):
                need("UPDATE", m[2], frozenset())
    return out


@functools.cache
def _tree(module: str) -> ast.Module | None:
    base = SRC.joinpath(*module.split("."))
    path = base.with_suffix(".py") if base.with_suffix(".py").is_file() else base / "__init__.py"
    return ast.parse(path.read_text(encoding="utf-8")) if path.is_file() else None


def _imports(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            yield from (f"{node.module}.{a.name}" for a in node.names)


def _reached(roots: Iterable[ast.AST]) -> dict[str, ast.AST]:
    """The modules of the application the roots import, those of `app.db` aside."""
    out: dict[str, ast.AST] = {}
    waiting = [name for root in roots for name in _imports(root)]
    while waiting:
        name = waiting.pop()
        if name in out or not name.startswith("app.") or name.startswith("app.db"):
            continue
        # `main` holds every service; only its functions of this one count.
        if name == MAIN or (tree := _tree(name)) is None:
            continue
        out[name] = tree
        waiting.extend(_imports(tree))
    return out


def _functions(tree: ast.AST) -> dict[str, ast.AST]:
    return {
        n.name: n
        for n in ast.iter_child_nodes(tree)
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def _names(tree: ast.AST) -> set[str]:
    """Every name and attribute the code mentions."""
    return {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
    }


def _db_modules() -> dict[str, ast.Module]:
    out = {}
    for path in sorted(DB.glob("*.py")):
        tree = _tree(f"app.db.{path.stem}")
        if tree is not None:
            out[path.stem] = tree
    return out


def _text(node: ast.AST, constants: dict[str, str]) -> str | None:
    """The text of a string expression as far as the sources tell it."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = (
            _text(v.value if isinstance(v, ast.FormattedValue) else v, constants)
            for v in node.values
        )
        return "".join(p if p is not None else "?" for p in parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left, constants), _text(node.right, constants)
        return None if left is None and right is None else (left or "?") + (right or "?")
    return None


def _constants(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, text = node.targets[0], _text(node.value, out)
            if isinstance(target, ast.Name) and text is not None:
                out[target.id] = text
    return out


@dataclass
class Code:
    """One function or method of `app.db`: its SQL and the names it mentions."""

    sql: list[str]
    names: set[str]


@functools.cache
def _database_code() -> tuple[dict[str, dict[str, Code]], dict[str, Code]]:
    """(class -> method -> code, function of a module -> code) of `app.db`."""
    constants: dict[str, str] = {}
    for tree in _db_modules().values():
        constants.update(_constants(tree))
    classes: dict[str, dict[str, Code]] = {}
    functions: dict[str, Code] = {}

    def code(node: ast.AST) -> Code:
        texts = (_text(n, constants) for n in ast.walk(node))
        return Code([t for t in texts if t and _VERB.match(t)], _names(node))

    bases: dict[str, list[str]] = {}
    for tree in _db_modules().values():
        functions.update({n: code(f) for n, f in _functions(tree).items()})
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                classes[node.name] = {n: code(f) for n, f in _functions(node).items()}
                bases[node.name] = [b.id for b in node.bases if isinstance(b, ast.Name)]
    for name, above in bases.items():
        for base in above:
            classes[name] = {**classes.get(base, {}), **classes[name]}
    return classes, functions


def _roots(role: str) -> list[ast.AST]:
    """The code the service starts with: its functions of `main`, with those they call and
    the modules `main` imports for them, or its own module."""
    tree = _tree(MODULES.get(role, MAIN))
    assert tree is not None
    if role in MODULES:
        return [tree]
    functions = _functions(tree)
    others = {f for r, names in OPENED_IN.items() if r != role for f in names} | set(OWNER)
    out: dict[str, ast.AST] = {}
    waiting = [*OPENED_IN[role], *SHARED]
    while waiting:
        name = waiting.pop()
        if name not in out and name in functions and name not in others:
            out[name] = functions[name]
            waiting.extend(_names(functions[name]))
    used = set().union(*map(_names, out.values()))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            taken = [a for a in node.names if (a.asname or a.name) in used]
            if taken:
                out[f"import {node.module}"] = ast.ImportFrom(node.module, taken, 0)
    return list(out.values())


def statements_of(role: str) -> dict[str, list[str]]:
    """`Store.method` -> its statements, for every method the service's code calls.

    A method counts when the service opens its store and its code, in any module it
    imports, mentions the name of the method. That may be one too many, never one less.
    """
    classes, functions = _database_code()
    roots = _roots(role)
    called = set().union(*map(_names, [*roots, *_reached(roots).values()]))
    opened = set().union(*map(_names, roots)) & set(classes)
    out: dict[str, list[str]] = {}
    waiting = [(c, m) for c in opened for m in classes[c] if m in called or m.startswith("__")]
    waiting += [("", f) for f in functions if f in set().union(*map(_names, roots))]
    if {"Outbox", "AuditQueue"} & opened:
        # The rows of the audit: the statements are the kit's.
        kit = OutboxStatements.for_dialect("postgres")
        out["Outbox.append"] = [_statement(kit.next_seq), _statement(kit.insert)]
    seen: set[tuple[str, str]] = set()
    while waiting:
        owner, name = waiting.pop()
        if (owner, name) in seen:
            continue
        seen.add((owner, name))
        code = classes[owner][name] if owner else functions[name]
        if code.sql:
            out[f"{owner}.{name}".lstrip(".")] = code.sql
        if owner:
            waiting += [(owner, m) for m in classes[owner] if m in code.names]
        waiting += [("", f) for f in functions if f in code.names]
        # A helper object of `app.db` (rows under a lock) is used by whoever got it.
        for helper in set(classes) & code.names:
            waiting += [(helper, m) for m in classes[helper] if m in called | code.names]
    return out


def missing(role: str, rights: Rights) -> set[tuple[str, str, str]]:
    """(method, right, table or function) of every right the service lacks."""
    return {
        (method, need.right, need.target)
        for method, statements in statements_of(role).items()
        for sql in statements
        for need in needs_of(sql, rights)
        if rights.lacks(role, need)
    }


def openers() -> set[str]:
    """The functions of `main` that open a store of `app.db`."""
    main = _tree(MAIN)
    assert main is not None
    stores = set(_database_code()[0])
    return {n for n, f in _functions(main).items() if stores & _names(f)}
