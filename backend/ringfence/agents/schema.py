"""A small JSON-schema subset: validates model output and converts to Gemini's responseSchema.

Supported keys: type (object/array/string/number/integer/boolean), properties, required, enum,
items, nullable, minimum, maximum, maxLength, maxItems, description. Kept tiny on purpose:
every model output is validated against it before any tool sees it.
"""

from __future__ import annotations

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "number": (int, float),
    "integer": int,
    "boolean": bool,
}


def validate(value, schema: dict, path: str = "$") -> list[str]:
    errs: list[str] = []
    if value is None:
        return [] if schema.get("nullable") else [f"{path}: null not allowed"]
    t = schema.get("type")
    if t:
        py = _TYPES[t]
        if isinstance(value, bool) and t in ("number", "integer"):
            return [f"{path}: expected {t}, got boolean"]
        if not isinstance(value, py):
            return [f"{path}: expected {t}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, str) and "maxLength" in schema and len(value) > schema["maxLength"]:
        errs.append(f"{path}: longer than {schema['maxLength']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: above {schema['maximum']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}.{k}: missing")
        for k, v in value.items():
            if k not in props:
                errs.append(f"{path}.{k}: unexpected field")
            else:
                errs += validate(v, props[k], f"{path}.{k}")
    if isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errs.append(f"{path}: more than {schema['maxItems']} items")
        for i, v in enumerate(value):
            errs += validate(v, schema.get("items", {}), f"{path}[{i}]")
    return errs


def to_gemini(schema: dict) -> dict:
    """Gemini responseSchema uses an OpenAPI subset with upper-case types (verify against docs)."""
    out: dict = {}
    for k, v in schema.items():
        if k == "type":
            out["type"] = v.upper()
        elif k == "properties":
            out["properties"] = {pk: to_gemini(pv) for pk, pv in v.items()}
            out["propertyOrdering"] = list(v)
        elif k == "items":
            out["items"] = to_gemini(v)
        elif k in ("required", "enum", "nullable", "description", "minimum", "maximum", "maxItems"):
            out[k] = v
    return out
