# -*- coding: utf-8 -*-
"""SHH 番茄扫榜 · 云端每日采集（GitHub Actions 专用）v1.1.0

与本地 `采集脚本/fanqie_collect.py` 同一套口径，但**不依赖本地任何目录**：
只读番茄公开榜单页，产出站点用的 today.json，并把上一份轮转为 yesterday.json。

用法：
    python collect.py --data . --limit 10 --sleep 1   # 站点根目录（GitHub Actions 用法）
    python collect.py --data data --limit 10          # 数据放 data 子目录
    python collect.py --dry-run                       # 只验证连通性，不写文件
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from fanqie_radar_scraper import (  # noqa: E402  开源采集内核（MIT，见 LICENSE-fanqie-radar.txt）
    _extract_books,
    _extract_categories,
    _fetch,
    _parse_state,
    decode_text,
)

TZ = timezone(timedelta(hours=8))
VERSION = "1.1.0"
SCHEMA_VERSION = "1.0.0"

RANK_CONFIGS = [
    {"gender": 1, "type": 2, "channel": "男频", "rank_type": "阅读榜", "prefix": "male_read", "entry_cat": "1141"},
    {"gender": 1, "type": 1, "channel": "男频", "rank_type": "新书榜", "prefix": "male_new", "entry_cat": "1141"},
    {"gender": 0, "type": 2, "channel": "女频", "rank_type": "阅读榜", "prefix": "female_read", "entry_cat": "1139"},
    {"gender": 0, "type": 1, "channel": "女频", "rank_type": "新书榜", "prefix": "female_new", "entry_cat": "1139"},
]
STATUS_MAP = {"0": "已完结", "1": "连载中"}
CHANNELS = ["全部频道", "短篇", "女频", "男频"]


def _int(value, default=0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _dec(value) -> str:
    return decode_text(str(value or "")).strip()


def fmt_reads(n: int) -> str:
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    return str(n)


def intro_tags(intro: str, limit: int = 5) -> list[str]:
    tags: list[str] = []
    for raw in re.findall(r"【([^【】]{1,24})】", intro or ""):
        for token in re.split(r"[×+/、,，\s]+", raw):
            token = token.strip()
            if 1 < len(token) <= 12 and token not in tags:
                tags.append(token)
    return tags[:limit]


def normalize(raw: dict, channel: str, rank_type: str, category: str, pos: int) -> dict:
    intro = _dec(raw.get("abstract") or raw.get("intro")).replace("\n", " ")
    book_id = str(raw.get("bookId") or raw.get("book_id") or "").strip()
    reads = _int(raw.get("read_count") or raw.get("readCount") or raw.get("reading_count"))
    words = _int(raw.get("wordNumber") or raw.get("word_number"))
    plat_diff = raw.get("rankPosDiff")
    return {
        "id": book_id,
        "title": _dec(raw.get("bookName") or raw.get("book_name")),
        "author": _dec(raw.get("author")),
        "channel": channel,
        "rank_type": rank_type,
        "category": category,
        "rank": _int(raw.get("currentPos"), 0) or pos,
        "platform_rank_diff": _int(plat_diff, 0) if plat_diff is not None else None,
        "words": words,
        "reads": reads,
        "reads_text": fmt_reads(reads),
        "score": None,
        "favorites": None,
        "publish_date": None,
        "last_update": "",
        "last_chapter": _dec(raw.get("lastChapterTitle")),
        "status": STATUS_MAP.get(str(raw.get("creationStatus") or ""), ""),
        "tags": intro_tags(intro),
        "intro": intro,
        "url": f"https://fanqienovel.com/page/{book_id}" if book_id else "",
        "cover": str(raw.get("thumbUri") or ""),
    }


def fetch_page(url: str, retries: int = 3):
    html = ""
    for attempt in range(1, retries + 1):
        try:
            html = _fetch(url)
            break
        except Exception as exc:  # noqa: BLE001
            if attempt == retries:
                print(f"  x 访问失败：{url} · {exc}")
                return [], ""
            time.sleep(2)
    return _extract_books(_parse_state(html)), html


def collect_rank(cfg: dict, limit: int, sleep_sec: float) -> list[dict]:
    gender, rtype = cfg["gender"], cfg["type"]
    label = f"{cfg['channel']}{cfg['rank_type']}"
    init_url = f"https://fanqienovel.com/rank/{gender}_{rtype}_{cfg['entry_cat']}"
    books_raw, html = fetch_page(init_url)
    if not books_raw:
        print(f"  x {label} 首页无书目")
        return []

    categories = _extract_categories(_parse_state(html), gender, rtype)
    if not categories:
        seen: dict[str, str] = {}
        for cid, cname in re.findall(rf'href="/rank/{gender}_{rtype}_(\d+)"[^>]*>([^<]{{1,20}})</a>', html):
            if cname.strip() and cid not in seen:
                seen[cid] = cname.strip()
        categories = [{"name": n, "id": c} for c, n in seen.items()]
    if not categories:
        categories = [{"name": "全部", "id": str(cfg["entry_cat"])}]

    out: list[dict] = []
    for idx, cat in enumerate(categories, 1):
        if idx == 1:
            raw_list = books_raw
        else:
            raw_list, _ = fetch_page(f"https://fanqienovel.com/rank/{gender}_{rtype}_{cat['id']}")
            time.sleep(sleep_sec)
        if not raw_list:
            continue
        out.extend(normalize(b, cfg["channel"], cfg["rank_type"], cat["name"], i + 1)
                   for i, b in enumerate(raw_list[:limit]))
    print(f"  ok {label}: {len(categories)} 分类 / {len(out)} 本")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=f"云端每日采集 v{VERSION}")
    ap.add_argument("--data", default="data", help="输出目录（默认 data）")
    ap.add_argument("--limit", type=int, default=10, help="每分类上限（榜单页一页 10 本）")
    ap.add_argument("--sleep", type=float, default=1.0, help="分类间延迟")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    data_dir = Path(args.data)
    date_str = datetime.now(TZ).strftime("%Y%m%d")
    print(f"SHH 云端采集 v{VERSION}｜{len(RANK_CONFIGS)} 个榜｜每分类 {args.limit} 本")

    books: list[dict] = []
    for cfg in RANK_CONFIGS:
        books.extend(collect_rank(cfg, args.limit, args.sleep))

    if args.dry_run:
        print(f"[dry-run] 共 {len(books)} 本，未写文件")
        return
    if not books:
        print("x 没抓到数据，保留现有 data 不覆盖")
        return

    data_dir.mkdir(parents=True, exist_ok=True)
    today_path = data_dir / "today.json"
    if today_path.exists():
        shutil.copy2(today_path, data_dir / "yesterday.json")
        print("已把上一份 today.json 轮转为 yesterday.json")

    doc = {
        "schema_version": SCHEMA_VERSION,
        "tool_version": VERSION,
        "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "date": date_str,
        "source": "fanqienovel.com 公开排行榜页（仅榜单元数据，不含正文）",
        "channels": CHANNELS,
        "stats": {
            "books": len(books),
            "by_channel": {ch: sum(1 for b in books if b["channel"] == ch) for ch in ("女频", "男频")},
            "by_rank_type": {rt: sum(1 for b in books if b["rank_type"] == rt) for rt in ("阅读榜", "新书榜")},
        },
        "books": books,
    }
    today_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"ok 已写入 {today_path}（{len(books)} 本）")


if __name__ == "__main__":
    main()
