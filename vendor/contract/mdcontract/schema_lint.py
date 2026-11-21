"""Checks on the JSON Schema of the model output shape (T-CON 2).

The schema sent to the provider must have:

* every object: ``additionalProperties`` exactly ``false`` and every property required;
* no recursion: the ``$ref`` graph has no cycle;
* no numeric range: no ``minimum``, ``maximum``, ``exclusiveMinimum``,
  ``exclusiveMaximum``, ``multipleOf``;
* no string length or form: no ``pattern``, ``minLength``, ``maxLength``, ``format``.

So that no subschema can admit an arbitrary object, the checker also requires:

* every subschema states what it admits: ``type``, ``$ref``, ``anyOf``, ``enum`` or
  ``const`` (an empty schema ``{}`` admits anything);
* every array has an ``items`` schema;
* no boolean schema (``true``/``false``) in a schema position;
* only known keywords: ``$defs``, ``$ref``, ``additionalProperties``, ``anyOf``,
  ``const``, ``description``, ``enum``, ``items``, ``properties``, ``required``,
  ``title``, ``type``. Anything else (``oneOf``, ``patternProperties``,
  ``propertyNames``, ``minItems``, ``$dynamicRef``, ``default``, ...) is a violation.

``model_output_violations`` walks every subschema, including ``$defs``, ``anyOf``,
``items`` and nested ``properties``.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence

FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "pattern",
    "minLength",
    "maxLength",
    "format",
)

ALLOWED_KEYWORDS: frozenset[str] = frozenset(
    {
        "$defs",
        "$ref",
        "additionalProperties",
        "anyOf",
        "const",
        "description",
        "enum",
        "items",
        "properties",
        "required",
        "title",
        "type",
    }
)

TYPING_KEYWORDS: frozenset[str] = frozenset({"type", "$ref", "anyOf", "enum", "const"})

# Where subschemas live. Unknown keywords are reported, and their subschemas are still
# walked so a nested violation is not hidden.
_SUBSCHEMA_MAPS = ("properties", "$defs", "definitions", "patternProperties", "dependentSchemas")
_SUBSCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")
_SUBSCHEMA_SINGLE = (
    "items",
    "not",
    "if",
    "then",
    "else",
    "contains",
    "propertyNames",
    "additionalItems",
    "unevaluatedProperties",
    "unevaluatedItems",
)

Node = Mapping[str, object] | bool


def _children(node: Mapping[str, object], path: str) -> Iterator[tuple[str, Node]]:
    for key in _SUBSCHEMA_MAPS:
        value = node.get(key)
        if isinstance(value, Mapping):
            for name, sub in value.items():
                if isinstance(sub, Mapping | bool):
                    yield f"{path}/{key}/{name}", sub
    for key in _SUBSCHEMA_LISTS:
        value = node.get(key)
        if isinstance(value, Sequence) and not isinstance(value, str):
            for index, sub in enumerate(value):
                if isinstance(sub, Mapping | bool):
                    yield f"{path}/{key}/{index}", sub
    for key in _SUBSCHEMA_SINGLE:
        value = node.get(key)
        if isinstance(value, Mapping | bool):
            yield f"{path}/{key}", value
    key = "additionalProperties"
    extra = node.get(key)
    if isinstance(extra, Mapping):
        yield f"{path}/{key}", extra


def _walk(node: Node, path: str) -> Iterator[tuple[str, Node]]:
    yield path, node
    if isinstance(node, Mapping):
        for child_path, child in _children(node, path):
            yield from _walk(child, child_path)


def _is_object(node: Mapping[str, object]) -> bool:
    kind = node.get("type")
    if kind == "object":
        return True
    if isinstance(kind, Sequence) and not isinstance(kind, str) and "object" in kind:
        return True
    return any(k in node for k in ("properties", "additionalProperties", "patternProperties"))


def _is_array(node: Mapping[str, object]) -> bool:
    kind = node.get("type")
    if kind == "array":
        return True
    return isinstance(kind, Sequence) and not isinstance(kind, str) and "array" in kind


def _refs(node: Node) -> Iterator[str]:
    for _, sub in _walk(node, ""):
        if isinstance(sub, Mapping):
            ref = sub.get("$ref")
            if isinstance(ref, str):
                yield ref


def _def_name(ref: str) -> str | None:
    for prefix in ("#/$defs/", "#/definitions/"):
        if ref.startswith(prefix):
            return ref[len(prefix) :]
    return None


def _definitions(schema: Mapping[str, object]) -> dict[str, Node]:
    defs: dict[str, Node] = {}
    for key in ("$defs", "definitions"):
        value = schema.get(key)
        if isinstance(value, Mapping):
            for name, sub in value.items():
                if isinstance(sub, Mapping | bool):
                    defs[name] = sub
    return defs


def _cycle_violations(schema: Mapping[str, object]) -> list[str]:
    defs = _definitions(schema)
    problems: list[str] = []
    graph: dict[str, set[str]] = {}
    for name, sub in defs.items():
        targets: set[str] = set()
        for ref in _refs(sub):
            if ref == "#":
                targets.add("#")
                continue
            target = _def_name(ref)
            if target is None:
                problems.append(f"$defs/{name}: non-local $ref {ref!r}")
            elif target not in defs:
                problems.append(f"$defs/{name}: dangling $ref {ref!r}")
            else:
                targets.add(target)
        graph[name] = targets
    root_only = {k: v for k, v in schema.items() if k not in ("$defs", "definitions")}
    for ref in _refs(root_only):
        if ref == "#":
            problems.append("root refers to itself ($ref '#')")
            continue
        target = _def_name(ref)
        if target is None:
            problems.append(f"root: non-local $ref {ref!r}")
        elif target not in defs:
            problems.append(f"root: dangling $ref {ref!r}")
    for name, targets in graph.items():
        if "#" in targets:
            problems.append(f"$defs/{name} refers back to the root ($ref '#')")

    white, grey, black = 0, 1, 2
    color = dict.fromkeys(graph, white)

    def visit(name: str, trail: list[str]) -> None:
        color[name] = grey
        for target in sorted(graph[name] - {"#"}):
            if color[target] == grey:
                cycle = [*trail[trail.index(target) :], target] if target in trail else [target]
                problems.append("recursive $ref cycle: " + " -> ".join(cycle))
            elif color[target] == white:
                visit(target, [*trail, target])
        color[name] = black

    for name in sorted(graph):
        if color[name] == white:
            visit(name, [name])
    return problems


def _node_violations(path: str, node: Node) -> list[str]:
    if isinstance(node, bool):
        return [f"{path}: boolean schema {str(node).lower()}"]
    problems: list[str] = []
    for keyword in node:
        if keyword in FORBIDDEN_KEYWORDS:
            problems.append(f"{path}: forbidden keyword {keyword!r}")
        elif keyword not in ALLOWED_KEYWORDS:
            problems.append(f"{path}: unknown keyword {keyword!r}")
    if not any(k in node for k in TYPING_KEYWORDS):
        problems.append(f"{path}: subschema without type, $ref, anyOf, enum or const")
    if _is_array(node) and not isinstance(node.get("items"), Mapping):
        problems.append(f"{path}: array without an items schema")
    if _is_object(node) and "$ref" not in node:
        if node.get("additionalProperties") is not False:
            problems.append(f"{path}: object without additionalProperties: false")
        properties = node.get("properties", {})
        names = set(properties) if isinstance(properties, Mapping) else set()
        required_raw = node.get("required", [])
        required = (
            set(required_raw)
            if isinstance(required_raw, Sequence) and not isinstance(required_raw, str)
            else set()
        )
        for missing in sorted(names - required):
            problems.append(f"{path}: property {missing!r} is not required")
        for unknown in sorted(required - names):
            problems.append(f"{path}: required {unknown!r} is not a property")
    return problems


def model_output_violations(schema: Mapping[str, object]) -> list[str]:
    """Return every T-CON 2 violation in ``schema`` (empty list when it complies)."""
    problems: list[str] = []
    for path, node in _walk(schema, "#"):
        problems.extend(_node_violations(path, node))
    problems.extend(_cycle_violations(schema))
    return problems
