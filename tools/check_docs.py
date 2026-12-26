"""Check local inline links and reachability from README.md."""
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
required = {"README.md", "AGENTS.md", "docs/REQUIREMENTS.md", "docs/ARCHITECTURE.md",
            "docs/HANDOFF.md", "docs/VALIDATION.md"}
pages = set(ROOT.glob("*.md")) | set((ROOT / "docs").rglob("*.md"))
errors = []
for name in sorted(required):
    if ROOT / name not in pages:
        errors.append(f"Missing {name}")

pending = [ROOT / "README.md"]
seen = set()
while pending:
    page = pending.pop()
    if page in seen or page not in pages:
        continue
    seen.add(page)
    for number, line in enumerate(page.read_text(encoding="utf-8").splitlines(), 1):
        for link in re.findall(r"\]\(([^)]+)\)", line):
            url = urlsplit(link)
            if url.scheme or url.netloc or not url.path:
                continue
            target = (page.parent / unquote(url.path)).resolve()
            if ROOT not in target.parents or not target.exists():
                errors.append(f"{page.relative_to(ROOT)}:{number}: invalid link {link}")
            elif target in pages:
                pending.append(target)

for page in sorted(pages - seen):
    errors.append(f"Unreachable from README.md: {page.relative_to(ROOT)}")
if errors:
    raise SystemExit("\n".join(errors))
print(f"Checked {len(seen)} Markdown pages")
