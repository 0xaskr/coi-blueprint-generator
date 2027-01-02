"""Check local inline links and reachability from README.md."""
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
required = {"README.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONTRIBUTING.md", "ARCHITECTURE.md",
            "docs/index.md", "docs/REQUIREMENTS.md", "docs/ARCHITECTURE.md", "docs/HANDOFF.md",
            "docs/VALIDATION.md", "docs/design-docs/index.md", "docs/development-docs/index.md",
            "docs/exec-plans/index.md", "docs/templates/design.md", "docs/templates/plan.md",
            ".github/ISSUE_TEMPLATE/feature_request.md", ".github/ISSUE_TEMPLATE/bug_report.md",
            ".github/pull_request_template.md", ".agents/skills/distill-knowledge/SKILL.md"}
pages = set(ROOT.glob("*.md"))
for folder in ("docs", ".github", ".agents/skills"):
    pages.update((ROOT / folder).rglob("*.md"))
content = {page: page.read_text(encoding="utf-8") for page in pages}
headings = {
    page: {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
           for title in re.findall(r"^#{1,6} +(.+)$", body, re.M)}
    for page, body in content.items()
}
errors = []
for name in sorted(required):
    if ROOT / name not in pages:
        errors.append(f"Missing {name}")

for page in (ROOT / ".agents/skills").glob("*/SKILL.md"):
    header = content[page].split("---", 2)
    fields = dict(re.findall(r"^(name|description): +(.+)$", header[1], re.M)) if len(header) == 3 else {}
    if fields.get("name") != page.parent.name or not fields.get("description", "").strip():
        errors.append(f"Invalid skill metadata: {page.relative_to(ROOT)}")
    for index in ("AGENTS.md", "docs/index.md"):
        if page.relative_to(ROOT).as_posix() not in content.get(ROOT / index, ""):
            errors.append(f"{index}: missing skill {page.parent.name}")

pending = [ROOT / "README.md"]
seen = set()
while pending:
    page = pending.pop()
    if page in seen or page not in pages:
        continue
    seen.add(page)
    for number, line in enumerate(content[page].splitlines(), 1):
        for link in re.findall(r"\]\(([^)]+)\)", line):
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            target = (page.parent / unquote(url.path)).resolve() if url.path else page
            if ROOT not in target.parents or not target.exists():
                errors.append(f"{page.relative_to(ROOT)}:{number}: invalid link {link}")
            elif target in pages:
                pending.append(target)
                if url.fragment and unquote(url.fragment) not in headings[target]:
                    errors.append(f"{page.relative_to(ROOT)}:{number}: invalid anchor {link}")

for page in sorted(pages - seen):
    errors.append(f"Unreachable from README.md: {page.relative_to(ROOT)}")
if errors:
    raise SystemExit("\n".join(errors))
print(f"Checked {len(seen)} Markdown pages")
