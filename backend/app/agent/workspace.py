"""Path rules and import analysis for generated projects."""

import posixpath
import re

ALLOWED_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js", ".css", ".json", ".svg")
CODE_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js")

# Provided by the preview runtime (Sandpack); the model must not write them.
RESERVED_PATHS = frozenset({"/index.tsx", "/index.ts", "/package.json", "/tsconfig.json"})
RESERVED_PREFIXES = ("/public/", "/node_modules/")

ENTRY = "/App.tsx"


class PathError(ValueError):
    pass


class ReservedPathError(PathError):
    """A file the preview runtime already provides. Harmless, so the UI does not show it as a warning."""


def normalize_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise PathError("path must be a non-empty string")
    path = raw.strip().replace("\\", "/")
    if not path.startswith("/"):
        path = "/" + path
    norm = posixpath.normpath(path)
    if ".." in path.split("/") or not norm.startswith("/") or norm == "/":
        raise PathError(f"invalid path: {raw!r}")
    if norm in RESERVED_PATHS or norm.startswith(RESERVED_PREFIXES):
        raise ReservedPathError(f"{norm} is provided by the sandbox and cannot be written")
    if not norm.endswith(ALLOWED_EXTENSIONS):
        raise PathError(f"unsupported file type: {norm} (allowed: {', '.join(ALLOWED_EXTENSIONS)})")
    return norm


_IMPORT_RE = re.compile(
    r"""(?:^|[\s;{}])(?:import|export)\s+(?:type\s+)?(?:[^'"`;]*?\sfrom\s*)?['"]([^'"\n]+)['"]"""
    r"""|\bimport\s*\(\s*['"]([^'"\n]+)['"]\s*\)"""
    r"""|\brequire\s*\(\s*['"]([^'"\n]+)['"]\s*\)""",
    re.MULTILINE,
)


def extract_imports(source: str) -> list[str]:
    return [next(g for g in m.groups() if g) for m in _IMPORT_RE.finditer(source)]


def package_name(specifier: str) -> str:
    parts = specifier.split("/")
    return "/".join(parts[:2]) if specifier.startswith("@") else parts[0]


_RESOLVE_SUFFIXES = ("", ".tsx", ".ts", ".jsx", ".js", ".css", ".json", ".svg")
_INDEX_FILES = ("/index.tsx", "/index.ts", "/index.jsx", "/index.js")


def resolve_relative(importer: str, specifier: str, files: set[str]) -> str | None:
    base = posixpath.normpath(posixpath.join(posixpath.dirname(importer), specifier))
    for suffix in _RESOLVE_SUFFIXES:
        if base + suffix in files:
            return base + suffix
    for index in _INDEX_FILES:
        if base + index in files:
            return base + index
    return None
