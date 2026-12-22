from app.agent.checker import check_project
from app.agent.workspace import PathError, extract_imports, normalize_path
from app.config import Settings

S = Settings(_env_file=None, database_url="sqlite+aiosqlite://")
OK_APP = "export default function App() { return null }"


def test_ok_project():
    files = {
        "/App.tsx": 'import { Card } from "./components/Card";\nimport { Plus } from "lucide-react";\n'
        "import React, { useState } from 'react';\nimport './styles.css';\nexport default function App() {}",
        "/components/Card.tsx": "export const Card = () => null",
        "/styles.css": "body{}",
    }
    assert check_project(files, S).ok


def test_missing_entry_and_default_export():
    assert "missing" in check_project({"/Other.tsx": "x"}, S).issues[0]
    assert "export default" in check_project({"/App.tsx": "const a = 1"}, S).issues[0]


def test_disallowed_and_missing_imports():
    files = {
        "/App.tsx": 'import axios from "axios";\nimport { x } from "./missing";\n'
        'import { format } from "date-fns/locale";\nimport "@scope/pkg/sub";\nexport default 1',
    }
    issues = check_project(files, S).issues
    assert any("'axios'" in i for i in issues)
    assert any("'./missing'" in i for i in issues)
    assert any("@scope/pkg/sub" in i for i in issues)
    assert not any("'date-fns/locale'" in i for i in issues)  # sub-path of allowed package


def test_limits():
    big = {"/App.tsx": OK_APP, "/big.ts": "x" * (S.max_file_bytes + 1)}
    assert any("too large" in i for i in check_project(big, S).issues)
    many = {"/App.tsx": OK_APP, **{f"/f{i}.ts": "1" for i in range(S.max_files)}}
    assert any("Too many files" in i for i in check_project(many, S).issues)


def test_extract_imports_multiline_and_dynamic():
    src = 'import {\n  a,\n  b,\n} from "./x";\nexport * from "./y";\nconst z = await import("./z");\nexport const k = "not an import";'
    assert extract_imports(src) == ["./x", "./y", "./z"]


def test_normalize_path():
    assert normalize_path("App.tsx") == "/App.tsx"
    assert normalize_path("/a//b/./c.ts") == "/a/b/c.ts"
    for bad in [
        "../etc/passwd.ts",
        "/components/../x.ts",
        "/index.tsx",
        "/package.json",
        "/public/index.html",
        "/a.py",
        "",
        "/",
    ]:
        try:
            normalize_path(bad)
        except PathError:
            continue
        raise AssertionError(f"{bad!r} should be rejected")
