from dataclasses import dataclass, field

from app.agent.types import RunContext
from app.agent.workspace import (
    CODE_EXTENSIONS,
    ENTRY,
    extract_imports,
    package_name,
    resolve_relative,
)
from app.config import Settings


@dataclass
class CheckResult:
    issues: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def check_project(files: dict[str, str], settings: Settings) -> CheckResult:
    """Static validation of a generated project. Pure function: easy to unit test and extend."""
    issues: list[str] = []

    if ENTRY not in files:
        issues.append(
            f"Entry file {ENTRY} is missing. It must exist and `export default` the root component."
        )
    elif "export default" not in files[ENTRY]:
        issues.append(f"{ENTRY} must `export default` the root React component.")

    if len(files) > settings.max_files:
        issues.append(
            f"Too many files: {len(files)} (max {settings.max_files}). Merge small modules."
        )

    total = 0
    for path, content in files.items():
        size = len(content.encode("utf-8"))
        total += size
        if size > settings.max_file_bytes:
            issues.append(
                f"{path} is too large ({size} bytes, max {settings.max_file_bytes}). Split it into modules."
            )
    if total > settings.max_total_bytes:
        issues.append(f"Project is too large ({total} bytes, max {settings.max_total_bytes}).")

    known = set(files)
    allowed = settings.dependency_whitelist
    for path, content in sorted(files.items()):
        if not path.endswith(CODE_EXTENSIONS):
            continue
        for spec in dict.fromkeys(extract_imports(content)):
            if spec.startswith("."):
                if resolve_relative(path, spec, known) is None:
                    issues.append(f"{path} imports '{spec}' but that file does not exist.")
            elif spec.startswith("/"):
                issues.append(f"{path} uses absolute import '{spec}'; use relative imports.")
            elif package_name(spec) not in allowed:
                issues.append(
                    f"{path} imports '{spec}' which is not allowed. "
                    f"Allowed packages: {', '.join(sorted(allowed))}."
                )

    return CheckResult(issues)


class CheckerStep:
    name = "checker"

    async def run(self, ctx: RunContext) -> CheckResult:
        await ctx.emit("step.started", step=self.name, label="Checking generated code")
        result = check_project(ctx.files, ctx.settings)
        await ctx.emit("checker.result", ok=result.ok, issues=result.issues)
        return result
