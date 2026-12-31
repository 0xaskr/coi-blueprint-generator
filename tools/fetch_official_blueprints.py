"""冻结官网公开目录和修订。版本由本机 SDK 逐张核验，不按标题或文件夹名推断。"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re
import subprocess
import time
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "local-data/benchmark/official-0.8.9"
SITE = "https://coigame.com"
# 早于 0.8.8 上线。逐页核对修订日期，避免仅按作品创建时间筛选时漏掉更新。
SINCE = date(2026, 11, 1)


def read(path, url, offline):
    if not path.is_file():
        if offline:
            raise FileNotFoundError(path)
        path.parent.mkdir(exist_ok=True, parents=True)
        temp = path.with_suffix(path.suffix + ".part")
        subprocess.run(["curl", "-fsS", "--compressed", "--max-time", "60", "--retry", "4",
                        "--retry-all-errors", "--retry-delay", "5", "-o", str(temp), url], check=True)
        temp.replace(path)
        time.sleep(0.85)
    return path.read_text(encoding="utf-8")


def field(pattern, page):
    match = re.search(pattern, page, re.S)
    if not match:
        raise ValueError(f"官网页面缺少 {pattern}")
    return unescape(match[1].strip())


def works(root, offline):
    source = root / "source"
    index = read(source / "sitemap.xml", SITE + "/sitemap.xml", offline)
    urls = [e.text for e in ElementTree.fromstring(index).iterfind(".//{*}loc")
            if re.fullmatch(r"https://coigame\.com/sitemap-blueprints-\d+\.xml", e.text)]
    listing = read(source / "count.html", SITE + "/Blueprints?includeMode=everything", offline)
    count = int(field(r'id="compat-everything".*?class="text-body-tertiary">([\d,]+)<', listing).replace(",", ""))
    pages = {}
    for i, url in enumerate(urls, 1):
        name = "blueprints.xml" if i == 1 else f"blueprints-{i}.xml"
        for entry in ElementTree.fromstring(read(source / name, url, offline)):
            link = entry.findtext("{*}loc")
            key = field(r"^https://coigame\.com/Blueprint/(\d+)(?:/|$)", link)
            if key in pages:
                raise ValueError(f"重复的作品 {key}")
            pages[key] = link
    if not pages or len(pages) != count:
        raise ValueError(f"站点地图 {len(pages)} 与 Everything {count} 不符")
    return pages


def revisions(page):
    current = field(r'data-version-id="(\d+)"', page)
    count = int(field(r'href="#tab-versions".*?class="badge">(\d+)<', page))
    table = page.split('id="tab-versions"', 1)[1].split("</table>", 1)[0]
    rows = []
    for row in re.findall("<tr[^>]*>(.*?)</tr>", table, re.S):
        if "<td" not in row:
            continue
        version = field(r'data-version-id="(\d+)"', row)
        created = field(r'data-utc-date="([^"]+)"', row)
        rows.append(dict(version=version, date=created, current=version == current))
    if len(rows) != count or sum(r["current"] for r in rows) != 1:
        raise ValueError(f"修订不完整 {current}")
    return rows


def crawl(root, offline, since=SINCE):
    pages = works(root, offline)

    def visit(key):
        url = pages[key]
        page = read(root / "pages" / f"{key}.html", url, offline)
        try:
            rows = revisions(page)
        except (IndexError, ValueError) as exc:
            raise ValueError(f"{url} 解析失败") from exc
        for row in rows:
            row.update(id=key, url=url)
            if since and date.fromisoformat(row["date"][:10]) < since:
                continue
            version = row["version"]
            raw = f"{SITE}/Blueprint/RawString/{version}"
            code = read(root / "raw" / f"{version}.txt", raw, offline).strip()
            header, data = code.split(":", 1)
            if header[0] not in "BF" or int(header[1:]) != len(data):
                raise ValueError(f"修订 {version} 未完整下载")
            row.update(title=field(r"<h1[^>]*>(.*?)</h1>", page),
                       author=field(r'by <a href="/User/[^>]*>(.*?)</a>', page),
                       raw=raw, kind=header[0], sha256=sha256(code.encode()).hexdigest())
        return rows

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = [row for work in pool.map(visit, pages) for row in work]
    if len({r["version"] for r in rows}) != len(rows):
        raise ValueError("修订编号重复")
    codes = {v: (root / "raw" / f"{v}.txt").read_text(encoding="utf-8").strip()
             for v in sorted(r["version"] for r in rows if "sha256" in r)}
    (root / "revisions.json").write_text(json.dumps(codes), encoding="utf-8")
    manifest = dict(works=len(pages), since=since.isoformat() if since else None, downloaded=len(codes), revisions=rows)
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"共 {len(pages)} 件作品，{len(rows)} 个修订，{len(codes)} 份待 SDK 核验")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE, help="新快照请使用空目录，默认断点续传")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--since", type=date.fromisoformat, default=SINCE, help="下载此日期及之后的修订原文，按 UTC 日期")
    scope.add_argument("--all-revisions", action="store_true", help="不按发布日期截断，逐份核验历史版本")
    parser.add_argument("--offline", action="store_true", help="只复核本地缓存")
    args = parser.parse_args()
    crawl(args.archive, args.offline, None if args.all_revisions else args.since)
