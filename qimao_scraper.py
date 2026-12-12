# -*- coding: utf-8 -*-
"""七猫榜单采集内核（站点端使用）v1.0.0

只抓 https://www.qimao.com/paihang/ 的公开榜单页，纯标准库，无第三方依赖。
输出与番茄采集器同构的书目字典，便于合并进同一份 today.json。

用法：
    from qimao_scraper import collect_all
    books = collect_all(sleep_sec=1.0)
"""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.request
from html import unescape

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

BASE = "https://www.qimao.com/paihang"
GENDERS = [("boy", "男频"), ("girl", "女频")]
RANKS = [
    ("hot", "大热榜", "date"),
    ("new", "新书榜", "date"),
    ("over", "完结榜", "date"),
    ("collect", "收藏榜", "date"),
    ("update", "更新榜", "date"),
    ("hot", "大热月榜", "month"),
]

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def _fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://www.qimao.com/paihang/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def _clean(s: str) -> str:
    return WS_RE.sub(" ", unescape(TAG_RE.sub("", s))).strip()


def _to_int(text: str):
    """'948.95万字' → 9489500；'111.9万' → 1119000；'1.2亿' → 120000000"""
    if not text:
        return None
    m = re.search(r"([\d.]+)\s*(亿|万)?", text.replace(",", ""))
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2)
    if unit == "亿":
        v *= 100_000_000
    elif unit == "万":
        v *= 10_000
    return int(round(v))


def parse_list(html: str, channel: str, rank_type: str) -> list[dict]:
    """把一个榜单页的 li 块切成书目字典列表。"""
    chunks = html.split('class="rank-list-item"')[1:]
    books: list[dict] = []
    for i, ch in enumerate(chunks, start=1):
        ch = ch.split("</li>")[0]
        m_title = re.search(r'class="s-book-title"[^>]*>(.*?)</a>', ch, re.S)
        if not m_title:
            continue
        title = _clean(m_title.group(1))
        m_url = re.search(r'href="(https://www\.qimao\.com/shuku/(\d+)/?)"', ch)
        book_url = m_url.group(1) if m_url else ""
        bid = m_url.group(2) if m_url else ""
        if not bid:
            m_id = re.search(r"/shuku/(\d+)", ch)
            bid = m_id.group(1) if m_id else f"{channel}-{rank_type}-{i}"

        m_author = re.search(r'/zuozhe/[^"]*"[^>]*>(.*?)</a>', ch, re.S)
        author = _clean(m_author.group(1)) if m_author else ""

        cats = re.findall(r'href="https://www\.qimao\.com/shuku/(a-[^"]+)"[^>]*>(.*?)</a>', ch, re.S)
        cat_names = [_clean(t) for _, t in cats]
        big_cat = cat_names[0] if cat_names else ""
        sub_cat = cat_names[1] if len(cat_names) > 1 else big_cat

        m_status = re.search(r"<em[^>]*>(连载中|已完结|完结)</em>", ch)
        status = m_status.group(1) if m_status else ""

        m_words = re.search(r"<em[^>]*>([\d.]+\s*万字)</em>", ch)
        words = _to_int(m_words.group(1)) if m_words else None

        m_intro = re.search(r'class="s-book-intro"[^>]*>(.*?)</span>', ch, re.S)
        intro = _clean(m_intro.group(1)) if m_intro else ""

        m_chap = re.search(r'class="mr20"[^>]*>(.*?)</a>', ch, re.S)
        last_chapter = _clean(m_chap.group(1)) if m_chap else ""
        last_chapter = re.sub(r"^最近更新\s*", "", last_chapter)

        m_time = re.search(r"(\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}", ch)
        last_update = m_time.group(1) if m_time else ""

        heat = None
        m_heat = re.search(r'class="rank-change-num"[^>]*>(.*?)</span>', ch, re.S)
        if m_heat:
            heat = _to_int(_clean(m_heat.group(1)))

        m_tag = re.search(r'class="rank-tag"[^>]*>(.*?)</div>', ch, re.S)
        rank_tag = _clean(m_tag.group(1)) if m_tag else ""

        tags: list[str] = []
        for t in (sub_cat, big_cat):
            if t and t not in tags:
                tags.append(t)

        books.append({
            "platform": "七猫",
            "id": f"qm-{bid}",
            "book_id": bid,
            "metric": "热度" if heat else "",
            "title": title,
            "author": author,
            "channel": channel,
            "rank_type": rank_type,
            "category": sub_cat,
            "big_category": big_cat,
            "rank": i,
            "words": words,
            "reads": heat,
            "reads_text": (f"{heat / 10000:.1f}万热度" if heat else ""),
            "score": None,
            "favorites": None,
            "publish_date": None,
            "last_update": last_update,
            "last_chapter": last_chapter,
            "status": status,
            "rank_tag": rank_tag,
            "tags": tags[:4],
            "intro": intro,
            "url": book_url or (f"https://www.qimao.com/shuku/{bid}/" if bid else ""),
            "cover": "",
        })
    return books


def collect_all(sleep_sec: float = 1.0, retries: int = 2) -> list[dict]:
    """抓全站 12 个榜（男/女 × 6 个榜，每榜 20 本）。"""
    books: list[dict] = []
    seen: set[str] = set()
    for gkey, gname in GENDERS:
        for rkey, rname, period in RANKS:
            url = f"{BASE}/{gkey}/{rkey}/{period}/"
            html = ""
            for attempt in range(1, retries + 1):
                try:
                    html = _fetch(url)
                    break
                except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
                    if attempt == retries:
                        print(f"  x 七猫 {gname}·{rname} 失败：{exc}")
                    else:
                        time.sleep(2)
            if not html:
                continue
            batch = parse_list(html, gname, rname)
            for b in batch:
                key = f"{b['id']}|{b['rank_type']}"
                if key in seen:
                    continue
                seen.add(key)
                books.append(b)
            print(f"  七猫 {gname}·{rname}：{len(batch)} 本")
            time.sleep(sleep_sec)
    return books
