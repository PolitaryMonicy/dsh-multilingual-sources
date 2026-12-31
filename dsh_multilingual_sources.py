#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dsh_multilingual_sources.py — 多语种参考源取文 CLI（DSH agent 用）

统一入口：从多语种百科、传记库、档案馆、古典地名库取回正文、题录与结构化事实。
它面向历史与人文研究，但不限于地理：任何需要可靠参考原文、书目事实或语种对照的
任务都可以用同一个命令取数，并把出处留给读者核对。

网络层用 curl_cffi 浏览器指纹（chrome），因此能过不少只做 UA/JA3 过滤的站点；
真正的 JS 挑战（Cloudflare 交互页、Anubis PoW）仍会失败——工具会明确报诊断，不静默吞掉。

子命令
------
  doctor                     各源可达性矩阵（有网就顺手体检）
  iranica   <slug|url>       Encyclopaedia Iranica 条目全文（自动跟进分节子页）
  iranica-index [--refresh]  从 sitemap 建/更新全部条目 slug 索引（供 search 用）
  iranica-search <关键词>     在本地 slug 索引里模糊查条目
  wiki      <title>          Wikipedia 正文（--lang 任意语种；--full 全文 / 默认摘要）
  wikidata  <QID|title>      Wikidata 实体精简事实 + 坐标
  grokipedia <title>         Grokipedia 正文
  pleiades  <id|name>        Pleiades 古典地名（坐标 + 类型 + 关联）
  wayback   <url>            Wayback 最早/最近快照取文
  britannica <title>         Britannica（已知被 Cloudflare 拦；给出诊断与替代）
  runivers  <url|slug|书号>   Руниверс 俄文百科/丛书文章全文（书页只有题录：扫描件）
  tol       <Slug/id>        Treasury of Lives 藏传人物传记（题录 + 正文；CF 挑战时退避/走快照）
  tol-sitemap [词]           查 13k 条 TOL 人物 slug（URL 索引，不是全文检索）
  bdrc      <ID>             云藏 BDRC 人物/作品资源（RDF-JSON，含师承/名号/世纪）
  bdrc-search <词>           BDRC 名称检索（BLMP 模板；Res_byName 已在服务端损坏）
  bdrc-templates [词]        列出 92 个查询模板
  bdrc-table <模板> k=v …    跑任意 BDRC 查询模板
  sahapedia <slug>           Sahapedia 南亚长文
  sahapedia-search [词]      查 Sahapedia 文章 slug
  nai       <itemId>         印度国家档案馆 Abhilekh Patal 题录（扫描件需网页阅读器）
  nai-search <词>            Abhilekh Patal 检索（只出题录链接）
  seadl     <url|路径|词>     SEADL（Turnstile 间歇挡，约 2/3 直连；其余走 Wayback）

  示例
  ----
  python dsh_multilingual_sources.py iranica bactria
  python dsh_multilingual_sources.py iranica bactria --format md --out bactria.md
  python dsh_multilingual_sources.py wiki "Bactria" --lang en --full
  python dsh_multilingual_sources.py wiki "Бактрия" --lang ru
  python dsh_multilingual_sources.py wikidata Q132646
  python dsh_multilingual_sources.py iranica-search balkh --limit 20
  python dsh_multilingual_sources.py runivers bolshaya-igra --pages 2
  python dsh_multilingual_sources.py runivers https://runivers.ru/articles/bolshaya-igra/malbruk-v-pokhod-poekhal-akh-budet-li-nazad--593910/
  python dsh_multilingual_sources.py tol Milarepa/3178
  python dsh_multilingual_sources.py tol-sitemap milarepa
  python dsh_multilingual_sources.py bdrc P1853
  python dsh_multilingual_sources.py bdrc-search marpa --limit 10
  python dsh_multilingual_sources.py sahapedia icons-of-love-and-devotion
  python dsh_multilingual_sources.py nai fa2d037a-f211-44ee-8044-db2f0f658626
  python dsh_multilingual_sources.py doctor

退出码：0 成功；1 抓取失败（详情在 stderr）；2 用法错误。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

try:
    from curl_cffi import requests as cffi
except ImportError:  # pragma: no cover
    cffi = None
import requests as _requests

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, ProcessingInstruction, Tag

# Windows 控制台默认 cp936（GBK），打印 ḵ/ā/Β 这类字符会抛 UnicodeEncodeError；
# 统一切到 UTF-8 并容错，任何终端都不会因为一个转写字符崩掉。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

__version__ = "0.1.0"
HERE = Path(__file__).resolve().parent
CACHE = Path(
    os.environ.get("DSH_MULTILINGUAL_SOURCES_CACHE")
    or os.environ.get("DSH_SOURCES_CACHE")
    or (HERE / "data")
)
CACHE.mkdir(parents=True, exist_ok=True)

BLOCK_TAGS = {"p", "div", "section", "article", "li", "tr", "blockquote",
              "h1", "h2", "h3", "h4", "h5", "h6", "br", "dd", "dt", "pre"}


# ────────────────────────────────────────────────────────────── 网络层

_last_hit: dict[str, float] = {}


def _throttle(url: str, delay: float) -> None:
    """同一 host 的最小请求间隔，尊重站点 Crawl-Delay。"""
    if delay <= 0:
        return
    host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
    last = _last_hit.get(host)
    if last is not None:
        gap = delay - (time.time() - last)
        if gap > 0:
            time.sleep(gap)
    _last_hit[host] = time.time()


def fetch(url: str, *, delay: float = 1.0, timeout: int = 60, tries: int = 3,
          headers: dict | None = None, allow_plain_fallback: bool = True,
          cf_backoff: float = 0.0) -> tuple[int, str, str]:
    """返回 (status, text, engine)。engine 为 'curl_cffi' / 'requests' / 'error:<msg>'。

    cf_backoff > 0 时，遇到 403 Cloudflare 托管挑战会先等 cf_backoff 秒再重试
    （Treasury of Lives 实测：连发几次后全站 403，静置 20 秒可恢复，
     但被激怒后能封十几分钟——所以默认只在调用方明确要求时退避）。
    """
    hdrs = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8,fa;q=0.7,ru;q=0.6",
        "Cache-Control": "no-cache",
    }
    if headers:
        hdrs.update(headers)

    engines = []
    if cffi is not None:
        engines.append(("curl_cffi", lambda u, h: cffi.get(u, impersonate="chrome", timeout=timeout, headers=h)))
    if allow_plain_fallback:
        engines.append(("requests", lambda u, h: _requests.get(u, timeout=timeout, headers=h)))

    last_err = "no-engine"
    for name, call in engines:
        for attempt in range(tries):
            _throttle(url, delay + attempt * 1.5)
            try:
                r = call(url, hdrs)
                status = r.status_code
                if status == 200:
                    return 200, r.text, name
                if status in (429, 503, 502, 504) and attempt + 1 < tries:
                    # 限流：指数退避。Wikipedia 对匿名客户端限 200 req/min，慢了就好。
                    time.sleep(4 * (attempt + 1))
                    continue
                if status == 403:
                    last_err = f"{name}:403"
                    body = r.text or ""
                    if "Just a moment" in body or "cf-challenge" in body.lower() or "__cf_chl" in body:
                        last_err = f"{name}:403-cloudflare-challenge"
                    elif "anubis" in body.lower() or "proof-of-work" in body.lower():
                        last_err = f"{name}:403-anubis-pow"
                    if cf_backoff and attempt + 1 < tries:
                        time.sleep(cf_backoff * (attempt + 1))
                        continue
                    break
                last_err = f"{name}:{status}"
                if status == 404:
                    return 404, r.text, name
                break
            except Exception as e:  # noqa: BLE001
                last_err = f"{name}:{type(e).__name__}:{e}"
                if attempt + 1 < tries:
                    time.sleep(1.5 * (attempt + 1))
    return 0, "", f"error:{last_err}"


def get_json(url: str, **kw) -> Any:
    st, text, eng = fetch(url, **kw)
    if st != 200:
        raise SystemExit(f"[dsh-multilingual-sources] HTTP 失败 {st} ({eng}) -> {url}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise SystemExit(f"[dsh-multilingual-sources] JSON 解析失败 ({eng}) -> {url}: {e}")


# ────────────────────────────────────────────────── HTML → 纯文本/Markdown

_INLINE_EM = re.compile(r"</?(em|i)>", re.I)


def _norm(s: str) -> str:
    s = s.replace("\u00a0", " ").replace("\u200b", "")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _inline_text(el: Tag) -> str:
    """行内元素取纯文本（用于 em/strong 包裹，避免下划线两侧夹空格）。"""
    parts = []
    for c in el.children:
        if isinstance(c, (Comment, Doctype, ProcessingInstruction)):
            continue
        if isinstance(c, NavigableString):
            parts.append(str(c))
        elif isinstance(c, Tag):
            if c.name.lower() in ("script", "style", "svg"):
                continue
            parts.append(_inline_text(c))
    return _norm("".join(parts)).replace("\n", " ")


def html_to_markdown(node: Tag, *, keep_links: bool = False) -> str:
    """朴素 HTML→Markdown：块级换行、em→_…_、strong→**…**、链接可保留。"""
    if node is None:
        return ""
    out: list[str] = []

    def walk(el: Any) -> None:
        if isinstance(el, (Comment, Doctype, ProcessingInstruction)):
            return
        if isinstance(el, NavigableString):
            out.append(str(el))
            return
        if not isinstance(el, Tag):
            return
        name = el.name.lower()
        if name in ("script", "style", "noscript", "svg", "nav", "form", "button"):
            return
        if name == "br":
            out.append("\n")
            return
        if name in ("em", "i", "strong", "b"):
            inner = _inline_text(el)
            if not inner:
                return
            mark = "_" if name in ("em", "i") else "**"
            out.append(f"{mark}{inner}{mark}")
            return
        if name == "a":
            href = el.get("href", "")
            inner = "".join(str(c) for c in el.children)
            txt = el.get_text(" ", strip=True)
            if keep_links and href.startswith("http") and txt:
                out.append(f"[{txt}]({href})")
            else:
                for c in el.children:
                    walk(c)
            return
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            out.append("\n\n" + "#" * min(level + 1, 6) + " ")
            for c in el.children:
                walk(c)
            out.append("\n\n")
            return
        if name == "li":
            out.append("\n- ")
            for c in el.children:
                walk(c)
            return
        if name == "td" or name == "th":
            for c in el.children:
                walk(c)
            out.append(" | ")
            return
        if name == "tr":
            out.append("\n")
            for c in el.children:
                walk(c)
            return
        if name in BLOCK_TAGS:
            out.append("\n\n" if name in ("p", "div", "blockquote", "pre", "section", "article") else "\n")
            for c in el.children:
                walk(c)
            if name in ("p", "blockquote", "pre"):
                out.append("\n")
            return
        for c in el.children:
            walk(c)

    walk(node)
    return _norm("".join(out))


def drop_noise(soup: BeautifulSoup, *, classes: bool = True) -> BeautifulSoup:
    for sel in ["nav", "header", "footer", "aside", "form", "script", "style",
                "noscript", "svg", "iframe", "button", "input", "select"]:
        for t in soup.select(sel):
            t.decompose()
    if not classes:
        return soup
    for t in soup.find_all(True, {"class": re.compile(
            r"(nav|menu|sidebar|footer|header|cookie|consent|subscribe|newsletter|share|social|breadcrumb|popup|modal)", re.I)}):
        if t.name not in ("article", "main"):
            t.decompose()
    return soup


def biggest_block(soup: BeautifulSoup, selectors: list[str]) -> Tag | None:
    best, best_len = None, 0
    for sel in selectors:
        for el in soup.select(sel):
            n = len(el.get_text(" ", strip=True))
            if n > best_len:
                best, best_len = el, n
    return best


# ──────────────────────────────────────────────────────────────── Iranica

IRANICA = "https://www.iranicaonline.org"


def iranica_slug(target: str) -> str:
    t = target.strip()
    if t.startswith("http"):
        m = re.search(r"/articles/([^/?#]+)", t)
        if m:
            return m.group(1)
    return re.sub(r"\s+", "-", t.strip("/")).lower()


SECTION_LABEL = re.compile(r"^\s*(?:[ivxl]{1,4})\.\s", re.I)


def _iranica_body(soup: BeautifulSoup) -> tuple[str, list[tuple[str, str]]]:
    """返回 (正文 markdown, [(子页标题, 子页 url)])。

    分节子页有两种 URL 形态：
      /articles/bactria/bactria-i-pre-islamic-period/   （父 slug 下再挂一层）
      /articles/balḵ-i-geography/                        （独立 slug，不挂在父页下）
    所以不能只按「父 slug 下二级路径」匹配，还要认「罗马数字 + 句点」的分节标签，
    否则 BALKH 这类条目会退化成只有目录。
    """
    body = soup.select_one("div.article-body")
    if body is None:
        return "", []
    subs: list[tuple[str, str]] = []
    for a in body.find_all("a", href=True):
        href = a["href"]
        label = a.get_text(" ", strip=True)
        if "/articles/" not in href or "generate_pdf" in href:
            continue
        if re.search(r"/articles/[^/]+/[^/]+", href) or SECTION_LABEL.match(label):
            url = href if href.startswith("http") else IRANICA + href
            subs.append((label, url))
    # 去重保序
    seen, uniq = set(), []
    for t, u in subs:
        key = u.rstrip("/")
        if key not in seen:
            seen.add(key)
            uniq.append((t, u))
    return html_to_markdown(body), uniq


def cmd_iranica(args) -> int:
    slug = iranica_slug(args.target)
    url = f"{IRANICA}/articles/{slug}/"
    st, html, eng = fetch(url, delay=args.delay)
    if st != 200:
        print(f"[iranica] 取不到 {url} ({eng})", file=sys.stderr)
        print("[iranica] 提示：确认 slug。可用 `iranica-search <关键词>` 在本地索引里找。", file=sys.stderr)
        return 1
    soup = BeautifulSoup(html, "lxml")
    title = (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else slug.upper())
    body_md, subs = _iranica_body(soup)

    parts = [f"# {title}", f"\n<{url}>\n"]
    if body_md:
        parts.append(body_md)

    follow_all = args.sub == "all"
    followed = 0
    if subs and (follow_all or body_md.strip() and len(body_md) < 500):
        for sub_title, sub_url in subs:
            if not follow_all and followed >= args.max_subs:
                break
            st2, html2, eng2 = fetch(sub_url, delay=args.delay)
            if st2 != 200:
                parts.append(f"\n## {sub_title}\n\n> (取不到子页 {sub_url} — {eng2})")
                continue
            s2 = BeautifulSoup(html2, "lxml")
            b2, _ = _iranica_body(s2)
            if b2:
                parts.append(f"\n## {sub_title}\n\n<{sub_url}>\n\n{b2}")
                followed += 1
    elif subs and not follow_all:
        parts.append("\n## 条目分节（未展开，用 --sub all 抓全文）\n")
        for t, u in subs:
            parts.append(f"- {t} — {u}")

    text = _norm("\n".join(parts))
    _emit(args, text, {"source": "iranica", "slug": slug, "url": url,
                       "title": title, "subpages": [u for _, u in subs],
                       "subpages_fetched": followed, "chars": len(text)})
    return 0


def _sitemap_urls() -> list[str]:
    st, xml, eng = fetch(f"{IRANICA}/sitemap_index.xml", delay=0.5)
    if st != 200:
        raise SystemExit(f"[iranica-index] sitemap_index 取不到 ({eng})")
    maps = [u for u in re.findall(r"<loc>(.*?)</loc>", xml) if "article" in u]
    urls: list[str] = []
    for m in maps:
        st, mx, eng = fetch(m, delay=1.5)
        if st != 200:
            print(f"[iranica-index] 跳过 {m} ({eng})", file=sys.stderr)
            continue
        urls.extend(re.findall(r"<loc>(.*?)</loc>", mx))
    return urls


def cmd_iranica_index(args) -> int:
    path = CACHE / "iranica_slugs.txt"
    if path.exists() and not args.refresh:
        lines = path.read_text(encoding="utf-8").splitlines()
        print(f"[iranica-index] 已存在 {path}（{len(lines)} 条）。--refresh 重建。")
        return 0
    print("[iranica-index] 从 sitemap 建索引（约需 1-2 分钟，尊重 Crawl-Delay）…", file=sys.stderr)
    urls = _sitemap_urls()
    slugs = sorted({re.sub(r"^.*/articles/([^/]+)/.*$", r"\1", u) for u in urls if "/articles/" in u})
    path.write_text("\n".join(slugs) + "\n", encoding="utf-8")
    print(f"[iranica-index] 写入 {path}：{len(slugs)} 个条目 slug")
    return 0


_DIGRAPH_MAP = str.maketrans({
    "ḡ": "gh", "Ḡ": "gh", "ḵ": "kh", "Ḵ": "kh", "č": "ch", "Č": "ch",
    "š": "sh", "Š": "sh", "ž": "zh", "Ž": "zh", "ǰ": "j", "Ǧ": "gh",
    "ʿ": "", "ʾ": "", "ʹ": "", "ʼ": "", "‘": "", "’": "",
})


def _fold(s: str) -> str:
    """Normalise a transliterated headword for matching.

    Iranica writes ḡ/ḵ/č/š/ž for gh/kh/ch/sh/zh, so expand the digraphs before
    stripping diacritics; otherwise 'Ḡazni' folds to 'gazni' and a user typing
    'ghazni' misses it.
    """
    s = s.translate(_DIGRAPH_MAP)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _skel(s: str) -> str:
    """Collapse Latin digraphs so ghazni/gazni and khorasan/korasan meet."""
    s = _fold(s)
    for a, b in (("gh", "g"), ("kh", "k"), ("ch", "c"), ("sh", "s"),
                 ("zh", "z"), ("th", "t"), ("dh", "d"), ("q", "k")):
        s = s.replace(a, b)
    return s


def _match_rank(q: str, cand: str) -> int | None:
    """0 exact, 1 prefix, 2 word-start, 3 substring; None = no match."""
    if cand == q:
        return 0
    if cand.startswith(q):
        return 1
    if any(part == q for part in cand.split("-")):
        return 2
    if q in cand:
        return 3
    return None


def _slug_display(slug: str) -> str:
    """Percent-encoded slugs (%e1%b8%a5 = ḥ) -> readable headword form."""
    try:
        return unquote(slug)
    except Exception:
        return slug


def cmd_iranica_search(args) -> int:
    path = CACHE / "iranica_slugs.txt"
    if not path.exists():
        print("[iranica-search] 还没有索引，先跑 `iranica-index`。", file=sys.stderr)
        return 1
    slugs = path.read_text(encoding="utf-8").splitlines()
    q = _fold(args.query)
    qs = _skel(args.query)
    scored = []
    for s in slugs:
        disp = _slug_display(s)
        best = None
        for cand in {_fold(s), _fold(disp), _skel(s), _skel(disp)}:
            for qq in (q, qs):
                r = _match_rank(qq, cand)
                if r is not None:
                    best = r if best is None else min(best, r)
        if best is not None:
            scored.append((best, s, disp))
    scored.sort(key=lambda x: (x[0], len(x[2])))
    hits = scored[: args.limit]
    if not hits:
        print(f"[iranica-search] 无匹配：{args.query}", file=sys.stderr)
        return 1
    w = max(len(h[2]) for h in hits)
    for rank, s, disp in hits:
        print(f"{disp:<{w}}  https://www.iranicaonline.org/articles/{s}/")
    print(f"\n{len(hits)} / {len(scored)} 条匹配（索引共 {len(slugs)} 条）", file=sys.stderr)
    return 0


# ────────────────────────────────────────────────────────────── Wikipedia

WIKI_LANGS = {
    "en": "en", "de": "de", "fr": "fr", "ru": "ru", "ja": "ja", "zh": "zh",
    "fa": "fa", "ar": "ar", "it": "it", "es": "es", "nl": "nl", "pl": "pl",
    "tr": "tr", "hi": "hi", "sa": "sa", "ur": "ur", "he": "he", "el": "el",
    "la": "la", "ka": "ka", "hy": "hy", "az": "az", "uz": "uz", "kk": "kk",
    "ta": "ta", "bn": "bn", "id": "id", "ko": "ko", "pt": "pt", "sv": "sv",
}


def _api(lang: str, params: dict) -> Any:
    from urllib.parse import urlencode
    params = {"format": "json", "formatversion": "2", **params}
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urlencode(params)
    return get_json(url, delay=0.3)


def cmd_wiki(args) -> int:
    lang = WIKI_LANGS.get(args.lang.lower(), args.lang.lower())
    title = args.title
    data = _api(lang, {
        "action": "query", "prop": "extracts|coordinates|pageimages|info",
        "inprop": "url", "redirects": "1", "explaintext": "1",
        **({"exintro": "1"} if not args.full else {}),
        "piprop": "thumbnail", "pithumbsize": "600",
        "titles": title, "colimit": "max",
    })
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing"):
        print(f"[wiki] {lang}.wikipedia 无此条目：{title}", file=sys.stderr)
        return 1
    p = pages[0]
    canon = p.get("title", title)
    extract = p.get("extract") or ""
    if not extract and not args.full:
        # REST 摘要兜底
        st, txt, eng = fetch(
            f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{canon.replace(' ', '_')}",
            delay=0.3)
        if st == 200:
            try:
                extract = json.loads(txt).get("extract", "")
            except json.JSONDecodeError:
                pass
    coords = (p.get("coordinates") or [{}])[0]
    head = [f"# {canon}", f"\n<{p.get('fullurl') or f'https://{lang}.wikipedia.org/wiki/' + canon.replace(' ', '_')}>",
            f"\nlang: {lang}"]
    if coords:
        head.append(f"coords: {coords.get('lat')}, {coords.get('lon')}")
    text = _norm("\n".join(head) + "\n\n" + extract)
    _emit(args, text, {"source": "wikipedia", "lang": lang, "title": canon,
                       "url": p.get("fullurl"), "coords": coords or None,
                       "chars": len(text)})
    return 0


# ────────────────────────────────────────────────────────────── Wikidata

def cmd_wikidata(args) -> int:
    qid = args.target.strip()
    if not re.fullmatch(r"Q\d+", qid, re.I):
        data = _api("en", {"action": "query", "prop": "pageprops",
                           "ppprop": "wikibase_item", "titles": qid,
                           "redirects": "1"})
        pages = data.get("query", {}).get("pages", [])
        if not pages:
            print(f"[wikidata] 找不到 {qid}", file=sys.stderr)
            return 1
        qid = pages[0].get("pageprops", {}).get("wikibase_item", "")
        if not qid:
            print(f"[wikidata] 「{args.target}」没有 Wikidata 项", file=sys.stderr)
            return 1
    url = f"https://www.wikidata.org/w/api.php?action=wbgetentities&ids={qid}&format=json&props=labels|descriptions|claims|sitelinks&languages=en|zh|de|fr|ru|fa|ja|ar"
    d = get_json(url, delay=0.3)
    ent = d.get("entities", {}).get(qid.upper())
    if not ent:
        print(f"[wikidata] 实体不存在：{qid}", file=sys.stderr)
        return 1
    labels = {k: v["value"] for k, v in (ent.get("labels") or {}).items()}
    descs = {k: v["value"] for k, v in (ent.get("descriptions") or {}).items()}
    claims = ent.get("claims") or {}

    def first_val(prop: str):
        for c in claims.get(prop, []):
            dv = c.get("mainsnak", {}).get("datavalue", {})
            if dv.get("type") == "globecoordinate":
                v = dv["value"]
                return f"{v['latitude']:.4f}, {v['longitude']:.4f}"
            if dv.get("type") == "wikibase-entityid":
                return dv["value"]["id"]
            if dv.get("type") == "time":
                return dv["value"]["time"]
            if dv.get("type") == "monolingualtext":
                return dv["value"]["text"]
            if dv.get("type") == "quantity":
                return dv["value"]["amount"]
            return dv.get("value")
        return None

    wanted = {
        "P31": "instance of", "P625": "coords", "P17": "country", "P131": "admin unit",
        "P2044": "elevation", "P1082": "population", "P571": "inception",
        "P576": "dissolved", "P1566": "geonames", "P1584": "pleiades id",
        "P402": "OSM relation", "P1343": "described by source", "P910": "topic",
    }
    facts = {name: first_val(pid) for pid, name in wanted.items()}
    facts = {k: v for k, v in facts.items() if v}

    sitelinks = {k[:-4]: v["title"] for k, v in (ent.get("sitelinks") or {}).items()
                 if k.endswith("wiki") and k[:-4] in WIKI_LANGS}

    # 把 facts 里的裸 QID 换成「标签 (QID)」，一次批量请求
    # 注意：MediaWiki 对重复参数只取最后一个，必须用 | 拼接
    ref_qids = sorted({v for v in facts.values() if isinstance(v, str) and re.fullmatch(r"Q\d+", v)})
    if ref_qids:
        try:
            lab = get_json("https://www.wikidata.org/w/api.php?action=wbgetentities&format=json"
                           "&props=labels&languages=en|zh|de|fr|ru|fa|ja|ar"
                           "&ids=" + "|".join(ref_qids),
                           delay=0.3)
            for q in ref_qids:
                e = lab.get("entities", {}).get(q, {})
                lb = None
                for want in ("en", "zh", "de", "fr", "ru", "fa", "ja", "ar"):
                    lb = (e.get("labels") or {}).get(want, {}).get("value")
                    if lb:
                        break
                if lb:
                    for k, v in list(facts.items()):
                        if v == q:
                            facts[k] = f"{lb} ({q})"
        except SystemExit:
            pass
    out = [f"# {labels.get('en') or qid}  ({qid})", f"\n<https://www.wikidata.org/wiki/{qid}>"]
    if descs.get("en"):
        out.append(f"\n{descs['en']}")
    if labels:
        out.append("\n## labels\n" + ", ".join(f"{k}={v}" for k, v in sorted(labels.items())))
    if facts:
        out.append("\n## facts\n" + "\n".join(f"- {k}: {v}" for k, v in facts.items()))
    if sitelinks:
        out.append("\n## sitelinks\n" + "\n".join(
            f"- {k}: https://{k}.wikipedia.org/wiki/{v.replace(' ', '_')}"
            for k, v in sorted(sitelinks.items())))
    text = _norm("\n".join(out))
    _emit(args, text, {"source": "wikidata", "qid": qid, "labels": labels,
                       "descriptions": descs, "facts": facts, "sitelinks": sitelinks})
    return 0


# ────────────────────────────────────────────────────────────── Grokipedia

def cmd_grokipedia(args) -> int:
    title = args.title.strip().replace(" ", "_")
    urls = [f"https://grokipedia.com/page/{title}",
            f"https://grokipedia.com/page/{title.replace('_', '%20')}"]
    last = ""
    for u in urls:
        st, html, eng = fetch(u, delay=args.delay)
        if st == 200:
            soup = BeautifulSoup(html, "lxml")
            title_txt = soup.title.get_text(strip=True) if soup.title else title
            drop_noise(soup)
            node = biggest_block(soup, ["article", "main div.prose", "div.prose",
                                        "main", "div#content", "body"])
            body = html_to_markdown(node) if node else ""
            text = _norm(f"# {title_txt}\n\n<{u}>\n\n{body}")
            _emit(args, text, {"source": "grokipedia", "url": u, "title": title_txt,
                               "chars": len(text)})
            return 0
        last = f"{st} ({eng})"
    print(f"[grokipedia] 取不到 {urls[0]} — {last}", file=sys.stderr)
    return 1


# ─────────────────────────────────────────────────────────────── Pleiades

def cmd_pleiades(args) -> int:
    t = args.target.strip()
    if re.fullmatch(r"\d+", t):
        cand = [f"https://pleiades.stoa.org/places/{t}/json"]
    else:
        cand = [f"https://pleiades.stoa.org/search?fq=title:{t.replace(' ', '+')}&format=json"]
    for u in cand:
        st, txt, eng = fetch(u, delay=args.delay, headers={"Accept": "application/json"})
        if st == 200 and txt.strip().startswith(("{", "[")):
            data = json.loads(txt)
            if isinstance(data, dict):
                feats = [data]
            else:
                feats = data if isinstance(data, list) else []
            if not feats:
                continue
            lines = []
            for f in feats[: args.limit]:
                props = f.get("properties") or f.get("_source") or f
                coords = f.get("geometry", {}).get("coordinates") if isinstance(f.get("geometry"), dict) else None
                lines.append(f"# {props.get('title') or props.get('name') or t}")
                if coords:
                    lines.append(f"\ncoords: {coords[1]}, {coords[0]}")
                for k in ("description", "placeType", "featureType", "subject", "uri",
                          "created", "provenance", "reprPoint", "maxDate", "minDate"):
                    if props.get(k):
                        lines.append(f"- {k}: {props[k]}")
                if props.get("uri") or props.get("id"):
                    lines.append(f"- url: {props.get('uri') or f'https://pleiades.stoa.org/places/' + str(props.get('id'))}")
                lines.append("")
            text = _norm("\n".join(lines))
            _emit(args, text, {"source": "pleiades", "url": u, "count": len(feats)})
            return 0
    print(f"[pleiades] 取不到 {t} — 站点可能有 Anubis 反爬挑战", file=sys.stderr)
    return 1


# ──────────────────────────────────────────────────────────────── Wayback

def cmd_wayback(args) -> int:
    av = get_json("http://archive.org/wayback/available?url=" + _requests.utils.quote(args.url, safe=""),
                  delay=0.5)
    snaps = av.get("archived_snapshots", {}).get("closest")
    if not snaps:
        print(f"[wayback] 没有快照：{args.url}", file=sys.stderr)
        return 1
    stamp = snaps["url"]
    if not args.meta_only:
        st, html, eng = fetch(stamp, delay=2.0)
        if st == 200:
            soup = BeautifulSoup(html, "lxml")
            drop_noise(soup)
            node = biggest_block(soup, ["article", "div.article-body", "main",
                                        "div#content", "body"])
            body = html_to_markdown(node) if node else ""
            text = _norm(f"# Wayback {snaps['timestamp']}\n\n<{stamp}>\n\n{body}")
            _emit(args, text, {"source": "wayback", "snapshot": stamp,
                               "timestamp": snaps["timestamp"], "chars": len(text)})
            return 0
        print(f"[wayback] 快照取不到 ({eng})：{stamp}", file=sys.stderr)
        return 1
    print(stamp)
    return 0


# ────────────────────────────────────────────────────────────── Britannica

def cmd_britannica(args) -> int:
    slug = re.sub(r"[^a-z0-9]+", "/", args.title.lower()).strip("/")
    urls = [f"https://www.britannica.com/topic/{slug}", f"https://www.britannica.com/place/{slug}"]
    diag = []
    for u in urls:
        st, html, eng = fetch(u, delay=args.delay, tries=1)
        diag.append(f"{u} -> {st} ({eng})")
        if st == 200 and "Just a moment" not in html:
            soup = BeautifulSoup(html, "lxml")
            drop_noise(soup)
            node = biggest_block(soup, ["div#ref1", "article", "main"])
            body = html_to_markdown(node) if node else ""
            text = _norm(f"# {args.title}\n\n<{u}>\n\n{body}")
            _emit(args, text, {"source": "britannica", "url": u, "chars": len(text)})
            return 0
    print("[britannica] 被 Cloudflare 拦（需要真浏览器 + 人工过验证，不适合批量）：", file=sys.stderr)
    for d in diag:
        print("  " + d, file=sys.stderr)
    print("  替代：`wiki <条目> --full`（各语种）、`grokipedia <条目>`、`iranica <slug>`。", file=sys.stderr)
    return 1


# ──────────────────────────────────────────────────────────────── SPARQL

SPARQL_EP = "https://query.wikidata.org/sparql"


def sparql(query: str) -> dict:
    from urllib.parse import urlencode
    url = SPARQL_EP + "?" + urlencode({"query": query, "format": "json"})
    d = get_json(url, delay=1.0, headers={"Accept": "application/sparql-results+json"})
    return d


def _render_bindings(d: dict) -> str:
    vars_ = d.get("head", {}).get("vars", [])
    rows = d.get("results", {}).get("bindings", [])
    if not rows:
        return "(无结果)"
    out = ["\t".join(vars_)]
    for r in rows:
        cells = []
        for v in vars_:
            cell = r.get(v, {}).get("value", "")
            if r.get(v, {}).get("type") == "uri" or cell.startswith("http"):
                cell = cell
            cells.append(str(cell))
        out.append("\t".join(cells))
    return "\n".join(out)


def cmd_sparql(args) -> int:
    query = args.query
    if args.file:
        query = Path(args.file).read_text(encoding="utf-8")
    if args.preset == "bbox":
        w, s, e, n = [float(x) for x in args.bbox.split(",")]
        type_filter = f"?item wdt:P31/wdt:P279* wd:{args.type} ." if args.type else ""
        query = f"""
SELECT ?item ?itemLabel ?coord (SAMPLE(?typeLbl) AS ?typeLbl) WHERE {{
  SERVICE wikibase:box {{
    ?item wdt:P625 ?coord .
    bd:serviceParam wikibase:cornerWest "Point({w} {s})"^^geo:wktLiteral .
    bd:serviceParam wikibase:cornerEast "Point({e} {n})"^^geo:wktLiteral .
  }}
  {type_filter}
  OPTIONAL {{ ?item wdt:P31 ?type . ?type rdfs:label ?typeLbl . FILTER(LANG(?typeLbl)="en") }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "{args.lang},en". }}
}}
GROUP BY ?item ?itemLabel ?coord
LIMIT {args.limit}
"""
    if not query:
        print("[sparql] 需要 --query / --file / --preset", file=sys.stderr)
        return 2
    d = sparql(query)
    text = _render_bindings(d)
    if args.format == "json":
        _emit(args, json.dumps(d, ensure_ascii=False, indent=2),
              {"source": "wikidata-sparql", "rows": len(d.get("results", {}).get("bindings", []))})
    else:
        _emit(args, text, {"source": "wikidata-sparql",
                           "rows": len(d.get("results", {}).get("bindings", []))})
    return 0


# ═══════════════════════════════════════ 2026-11 新增六源
# 每个函数的 docstring 记录当次实测结论（路径、容器、被墙方式），下次别重猜。

RUNIVERS = "https://runivers.ru"
TOL = "https://treasuryoflives.org"
BDRC = "https://purl.bdrc.io"
SAHAPEDIA = "https://www.sahapedia.org"
ABHILEKH = "https://www.abhilekh-patal.in"
SEADL = "https://sea.lib.niu.edu"


def html_soup(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return soup


def paragraph_run_block(soup: BeautifulSoup, min_ps: int = 3) -> Tag | None:
    """取「直接子 <p> 总字数最多」的 div。

    Sahapedia 是 Drupal：正文容器既无 class 也无 id，里面直接挂 122 个 <p>；
    所有按 class 的选择器都落空，只能按段落密度认。
    """
    best, best_n = None, 0
    for d in soup.find_all("div"):
        ps = d.find_all("p", recursive=False)
        if len(ps) < min_ps:
            continue
        n = sum(len(p.get_text()) for p in ps)
        if n > best_n:
            best, best_n = d, n
    return best


def cached_text(name: str, url: str, *, max_age_days: float = 7.0,
                refresh: bool = False, delay: float = 2.0) -> str:
    """sitemap 这类大文件落到 data/ 缓存，避免每次都下 3 MB。"""
    p = CACHE / name
    if p.exists() and not refresh:
        if (time.time() - p.stat().st_mtime) / 86400 < max_age_days:
            return p.read_text(encoding="utf-8")
    st, text, eng = fetch(url, delay=delay, tries=2)
    if st != 200:
        raise SystemExit(f"[dsh-multilingual-sources] sitemap 取不到 HTTP {st} ({eng}) -> {url}")
    p.write_text(text, encoding="utf-8")
    return text


def sitemap_locs(xml: str) -> list[str]:
    import html as _html
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", _html.unescape(xml))


def wayback_snapshot(url: str, *, delay: float = 1.5) -> tuple[str, str] | None:
    """Wayback 最近快照，返回 (可直接取文的 id_ URL, 时间戳)；无快照返回 None。"""
    q = "http://archive.org/wayback/available?url=" + quote(url, safe="")
    st, text, _ = fetch(q, delay=delay, tries=2)
    if st != 200:
        return None
    try:
        snap = (json.loads(text).get("archived_snapshots") or {}).get("closest") or {}
    except json.JSONDecodeError:
        return None
    if not (snap.get("available") and snap.get("url")):
        return None
    raw = re.sub(r"/web/(\d+)/", r"/web/\1id_/", snap["url"])
    return raw, str(snap.get("timestamp", ""))


def cdx_snapshot(url: str, *, delay: float = 1.0) -> tuple[str, str] | None:
    """CDX 里取最新一条 200 快照（availability 说没有、但 CDX 有时有）。"""
    q = ("http://web.archive.org/cdx/search/cdx?url=" + quote(url, safe="")
         + "&output=json&limit=-5&filter=statuscode:200")
    st, text, _ = fetch(q, delay=delay, tries=2)
    if st != 200 or not text.strip().startswith("["):
        return None
    try:
        rows = json.loads(text)
    except json.JSONDecodeError:
        return None
    if len(rows) < 2:          # 只有表头
        return None
    r = rows[-1]
    return f"https://web.archive.org/web/{r[1]}id_/{r[2]}", r[1]


# ─────────────────────────────────────────────────────────── Руниверс

def _runivers_url(target: str) -> str:
    """Руниверс 真实路径（/lib/ 是旧站，已 404）：
    /articles/<系列>/ 系列首页（卡片列表，分页 page-N）
    /articles/<系列>/<slug>--<id>/ 单篇文章（正文在 div.detail_text）
    /library/<数字>.html 书页（扫描件，只有书目信息）
    """
    t = target.strip()
    if t.startswith("http"):
        return t
    if re.fullmatch(r"\d+", t):
        return f"{RUNIVERS}/library/{t}.html"
    t = t.strip("/")
    if t.startswith(("articles/", "library/", "publications/")):
        return f"{RUNIVERS}/{t}/"
    return f"{RUNIVERS}/articles/{t}/"


def _runivers_cards(soup: BeautifulSoup) -> list[tuple[str, str]]:
    out = []
    for card in soup.select("div.article-card"):
        a = card.select_one("a[href]")
        txt = card.get_text(" ", strip=True)
        if a is not None and txt:
            out.append((txt[:160], a["href"]))
    return out


def cmd_runivers(args) -> int:
    url = _runivers_url(args.target)
    st, html, eng = fetch(url, delay=args.delay)
    if st != 200:
        print(f"[runivers] HTTP {st} ({eng}) -> {url}", file=sys.stderr)
        print("[runivers] 文章：/articles/<系列>[/<slug>--<id>]/；书：/library/<数字>.html"
              "（旧 /lib/ 已废弃）", file=sys.stderr)
        return 1
    # 注意：runivers 的整页正文包在 <nav class="header__nav menu"> 里（站点模板如此），
    # 任何按 nav/header 清理的逻辑都会连带删掉 div.detail_text —— 只做 html_soup，
    # 需要清理时只清正文容器内部。
    soup = html_soup(html)
    h1 = soup.select_one("h1")
    title = h1.get_text(" ", strip=True) if h1 is not None else ""

    detail = soup.select_one("div.detail_text")
    cards = soup.select_one("div.articles-cards")
    body = ""
    if detail is not None:
        kind = "article"
        for t in detail.select("aside, figure, script, style, noscript, iframe, form"):
            t.decompose()
        body = html_to_markdown(detail)
        if len(body.strip()) < 40:
            # 书页（/library/<n>.html）常有一个空的 detail_text：扫描件没有全文层
            kind = "scan"
            info = soup.select_one("div.content") or soup.select_one("main") or soup
            body = html_to_markdown(drop_noise(info))
            if title and not body.lstrip().startswith("#"):
                body = f"# {title}\n\n{body}"
            body += ("\n\n> 这是扫描书页，页面没有全文层。上面只是书目/卷次信息；"
                     "正文需下载扫描 PDF/图片后再做 OCR。")
    elif cards is not None:
        kind = "series"
        items = _runivers_cards(soup)
        pages = max(1, args.pages or 1)
        base = url.rstrip("/")
        for i in range(2, pages + 1):
            st2, h2, _ = fetch(f"{base}/page-{i}/", delay=args.delay)
            if st2 == 200:
                items += _runivers_cards(html_soup(h2))
        lines = [f"# {title or url}", "",
                 f"系列首页，共 {len(items)} 篇（每篇正文需单独取：`runivers <链接>`）：", ""]
        for t, href in items:
            full = href if href.startswith("http") else RUNIVERS + href
            lines.append(f"- [{t}]({full})")
        body = "\n".join(lines)
    else:
        kind = "page"
        content = soup.select_one("div.content") or soup.select_one("main") or soup
        body = html_to_markdown(drop_noise(content))
        if title:
            body = f"# {title}\n\n{body}"

    _emit(args, body, {"source": "runivers", "url": url, "kind": kind,
                       "title": title, "chars": len(body)})
    if kind == "page":
        print("[runivers] 没找到 div.detail_text：可能是新模板，已退化为整页正文",
              file=sys.stderr)
    elif kind == "scan":
        print("[runivers] 书页无全文层（扫描件）：只输出书目信息，正文需 OCR",
              file=sys.stderr)
    return 0


# ─────────────────────────────────────────────────── Treasury of Lives

_TOL_ESSAY_RE = re.compile(r"divBioDisplay['\"]\)\.load\(\s*['\"]([^'\"]+)['\"]")


def _tol_url(target: str) -> str:
    t = target.strip()
    if t.startswith("http"):
        return t
    if t.startswith("/"):
        return TOL + t
    if re.fullmatch(r"\d+", t):
        raise SystemExit("[tol] TOL 条目 URL 必须带 slug：/biographies/view/<Slug>/<id>。"
                         "先 `tol-sitemap <关键词>` 查 slug，再传 Slug/id。")
    return f"{TOL}/biographies/view/{t.strip('/')}"


def _tol_meta(soup: BeautifulSoup) -> dict:
    """题录：藏文名/英文名/生卒/TOL 号/BDRC 号/传承/师承/弟子/参考书目。"""
    meta: dict[str, Any] = {}
    h1s = soup.select("aside.scorecard h1")
    if h1s:
        meta["name"] = h1s[-1].get_text(" ", strip=True)
        if len(h1s) > 1:
            meta["name_tibetan"] = h1s[0].get_text(" ", strip=True)
    dates = soup.select_one("aside.scorecard p.dates")
    if dates is not None:
        meta["dates"] = re.sub(r"\s+", " ", dates.get_text(" ", strip=True))
    sections: dict[str, list[str]] = {}
    for blk in soup.select("aside.scorecard div.item"):
        h2 = blk.select_one("h2")
        if h2 is None:
            continue
        label = h2.get_text(" ", strip=True).title()
        vals, seen = [], set()
        for li in blk.select("li"):
            v = li.get_text(" ", strip=True)
            if v and v not in seen:
                seen.add(v)
                vals.append(v)
        if vals:
            sections[label] = vals
    if sections:
        meta["sections"] = sections
    bib = [p.get_text(" ", strip=True) for p in soup.select("div.item.bibliography p")]
    if bib:
        meta["bibliography"] = bib
    return meta


def _tol_body_from(html: str) -> str:
    soup = html_soup(html)
    el = (soup.select_one("#divBioText") or soup.select_one("div.biogtext")
          or soup.select_one("div.biography-info") or soup.body or soup)
    return html_to_markdown(el)


def _tol_fetch_essay(path: str, bio_url: str, args) -> tuple[str, str]:
    """正文片段（jQuery 动态载入）：先直连，被挑战就走 Wayback。返回 (markdown, 来源)。"""
    essay_url = path if path.startswith("http") else TOL + path
    st, html, eng = fetch(essay_url, delay=args.delay, tries=2,
                          cf_backoff=args.cf_wait,
                          headers={"X-Requested-With": "XMLHttpRequest",
                                   "Accept": "text/html, */*; q=0.01",
                                   "Referer": bio_url})
    if st == 200 and "Just a moment" not in html:
        return _tol_body_from(html), "live"
    snap = wayback_snapshot(essay_url) or cdx_snapshot(essay_url)
    if snap is not None:
        st, html, eng = fetch(snap[0], delay=args.delay, tries=2)
        if st == 200:
            return _tol_body_from(html), f"wayback:{snap[1]}"
    print(f"[tol] 正文片段取不到（{eng}）；题录可用，text 只有题录部分。", file=sys.stderr)
    return "", f"blocked:{eng}"


def _bdrc_digest(rid: str, delay: float = 1.0, cap: int = 6) -> dict:
    """BDRC 资源的精简版：名号/生卒/传承/师承/弟子/注记。取不到时返回 {}。"""
    try:
        d = get_json(f"{BDRC}/resource/{rid}.json", delay=delay)
    except SystemExit:
        return {}
    key = next((k for k in d if k.rstrip("/").endswith("/" + rid)), None)
    if key is None:
        return {}
    ent = d[key]

    def tail(u: str) -> str:
        return u.rsplit("/", 1)[-1]

    def vals(prop: str) -> list[str]:
        return [v.get("value", "") for v in ent.get(prop, []) if v.get("value")]

    out: dict[str, Any] = {"id": rid, "url": f"{BDRC}/resource/{rid}"}
    labels = vals("http://purl.bdrc.io/ontology/core/prefLabel")
    labels += vals("http://www.w3.org/2004/02/skos/core#prefLabel")
    out["labels"] = list(dict.fromkeys(x for x in labels if x))
    dates = []
    for ev in ent.get("http://purl.bdrc.io/ontology/core/personEvent", []):
        node = d.get(ev.get("value", ""), {})
        etype = ", ".join(tail(v["value"]) for v in node.get(
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#type", []))
        when = ", ".join(v.get("value", "") for v in node.get(
            "http://purl.bdrc.io/ontology/core/eventWhen", []))
        if when:
            dates.append(f"{etype} {when}")
    out["dates"] = dates
    out["tradition"] = [tail(v) for v in vals("http://purl.bdrc.io/ontology/core/associatedTradition")]
    out["century"] = vals("http://purl.bdrc.io/ontology/core/associatedCentury")

    def resolve(prop: str) -> list[str]:
        names = []
        for v in ent.get(prop, [])[:cap]:
            u = v.get("value", "")
            try:
                sub = get_json(f"{u}.json", delay=max(0.3, delay))
                k2 = next((k for k in sub if k.rstrip("/").endswith(u.rsplit("/", 1)[-1])), None)
                names.append(_bdrc_label(sub, k2) if k2 else tail(u))
            except SystemExit:
                names.append(tail(u))
        return names

    out["teachers"] = resolve("http://purl.bdrc.io/ontology/core/personStudentOf")
    out["students"] = resolve("http://purl.bdrc.io/ontology/core/personTeacherOf")
    notes = []
    for nt in ent.get("http://purl.bdrc.io/ontology/core/note", []):
        node = d.get(nt.get("value", ""), {})
        for txt in node.get("http://purl.bdrc.io/ontology/core/noteText", []):
            v = re.sub(r"\s*\n\s*", " / ", (txt.get("value") or "").strip())
            if v and v not in notes:
                notes.append(v)
    out["notes"] = notes
    return out


def _tol_bdrc_brief(html: str, meta: dict, args) -> str:
    """TOL 条目没有正文时，用页面题录里的 BDRC 号补一份 BDRC 摘要。"""
    ids: list[str] = []
    for pat in (r"tbrc\.org/link\?rid=([A-Za-z]{1,3}\d[\w\-]+)",
                r"BDRC\s*[:：]?\s*([A-Za-z]{1,3}\d[\w\-]+)"):
        ids += re.findall(pat, html)
    ids += [re.sub(r"\s+", "", x) for x in (meta.get("sections") or {}).get("BDRC", [])]
    ids = [x for x in dict.fromkeys(ids) if re.fullmatch(r"[A-Z]{1,3}\d[\w\-]*", x)]
    if not ids:
        return ""
    d = _bdrc_digest(ids[0], delay=max(0.5, getattr(args, "delay", 1.0)))
    if not d:
        return ""
    lines = [f"## BDRC 记录（{d['id']}，TOL 无正文时的替代来源）"]
    if d.get("labels"):
        lines.append("- 名号：" + " / ".join(d["labels"][:6]))
    if d.get("dates"):
        lines.append("- 年代：" + "; ".join(d["dates"]))
    if d.get("tradition"):
        lines.append("- 传承：" + ", ".join(d["tradition"]))
    if d.get("century"):
        lines.append("- 世纪：" + ", ".join(d["century"]))
    if d.get("teachers"):
        lines.append("- 师承：" + ", ".join(d["teachers"]))
    if d.get("students"):
        lines.append("- 弟子：" + ", ".join(d["students"]))
    for n in d.get("notes", [])[:3]:
        lines.append(f"- 注记：{n}")
    lines.append("")
    lines.append(f"> 来源：{d['url']}（BDRC 是书目库，给的是生卒/师承/名号，不是传记全文）")
    return "\n".join(lines)


def cmd_tol(args) -> int:
    url = _tol_url(args.target)
    st, html, eng = fetch(url, delay=args.delay, tries=3, cf_backoff=args.cf_wait)
    src = "live"
    if st != 200:
        snap = wayback_snapshot(url) or cdx_snapshot(url)
        if snap is None:
            print(f"[tol] HTTP {st} ({eng}) -> {url}", file=sys.stderr)
            print("[tol] 这是 Cloudflare 托管挑战：连发几次会全站 403，静置 20 秒到十几分钟会恢复。"
                  "本站无 Wayback 快照可兜底；过一会儿重试，或用浏览器打开。", file=sys.stderr)
            return 1
        st, html, eng = fetch(snap[0], delay=args.delay, tries=2)
        src = f"wayback:{snap[1]}"
        if st != 200:
            print(f"[tol] 快照也取不到 HTTP {st} ({eng}) -> {snap[0]}", file=sys.stderr)
            return 1

    soup = html_soup(html)
    meta = _tol_meta(soup)
    is_stub = "do not yet have a biography" in html
    body, body_src = "", ""
    m = _TOL_ESSAY_RE.search(html)
    if m is not None:
        body, body_src = _tol_fetch_essay(m.group(1), url, args)

    lines = []
    name = meta.get("name") or url
    lines.append(f"# {name}")
    if meta.get("name_tibetan"):
        lines.append(f"{meta['name_tibetan']}")
    if meta.get("dates"):
        lines.append(f"{meta['dates']}")
    for label, vals in (meta.get("sections") or {}).items():
        lines.append(f"- **{label}**: " + "; ".join(vals))
    if meta.get("bibliography"):
        lines.append("")
        lines.append("## 参考文献")
        lines.extend(f"- {b}" for b in meta["bibliography"])
    if body:
        lines.append("")
        lines.append(body)
    else:
        lines.append("")
        if is_stub:
            lines.append("> 该条目只有题录：TOL 尚未为这个人写传记（抽样估计全库约 85% 的人物记录如此，"
                         "13,194 条里约 2,000 条有正文）。")
        elif m is None:
            lines.append("> 正文未取到：这一页没有找到传记片段的载入地址（旧版页面或结构变动）。")
        else:
            lines.append("> 正文被 Cloudflare 挑战拦下；过一会儿重试，或用 `wayback <essay 地址>`。")
        if getattr(args, "bdrc", False):
            brief = _tol_bdrc_brief(html, meta, args)
            if brief:
                lines.append("")
                lines.append(brief)
    text = "\n".join(lines)

    _emit(args, text, {"source": "treasuryoflives", "url": url, "page": src,
                       "essay": body_src or None, "name": meta.get("name"),
                       "dates": meta.get("dates"), "chars": len(text)})
    return 0


def cmd_tol_sitemap(args) -> int:
    xml = cached_text("tol_sitemap.xml", f"{TOL}/sitemap.xml",
                      refresh=args.refresh, delay=2.0)
    locs = sitemap_locs(xml)
    bios = [u for u in locs if "/biographies/view/" in u]
    if args.query:
        q = args.query.lower()
        bios = [u for u in bios if q in u.lower()]
    if not bios:
        print("(无结果)", file=sys.stderr)
        return 1
    shown = bios[:args.limit]
    lines = [f"# Treasury of Lives 条目索引（{len(bios)} 条命中，显示 {len(shown)}）", ""]
    for u in shown:
        lines.append(f"- {u}")
    if len(bios) > len(shown):
        lines.append(f"\n… 其余 {len(bios) - len(shown)} 条用 --limit 调整")
    lines.append("\n→ 正文：`tol <Slug>/<id>`（按 URL 里的 slug 与数字 id）")
    _emit(args, "\n".join(lines), {"source": "treasuryoflives-sitemap",
                                   "total_bios": len(bios), "shown": len(shown)})
    return 0


# ───────────────────────────────────────────────────────── 云藏 BDRC
# api.bdrc.io 已废弃（502 + 证书不符）；library.bdrc.io 是 React SPA。
# 可用的是 purl.bdrc.io：/resource/<ID>.json、/queries、/query/table/<模板>?…&format=json。
# 搜索用 BLMP（Res_byName 模板在服务端坏了：500 "Query template parsing failed"）。

def _bdrc_id(target: str) -> str:
    t = target.strip()
    m = re.search(r"/resource/([A-Za-z0-9_\-]+)", t) or re.search(r"\b([PWMG]\d[\w\-]*)\b", t)
    if m:
        return m.group(1)
    return t


def _bdrc_label(d: dict, uri: str) -> str:
    node = d.get(uri) or {}
    for p in ("http://purl.bdrc.io/ontology/core/prefLabel",
              "http://www.w3.org/2004/02/skos/core#prefLabel",
              "http://www.w3.org/2000/01/rdf-schema#label"):
        vals = node.get(p)
        if vals:
            return vals[0].get("value", uri)
    return uri.rsplit("/", 1)[-1]


def cmd_bdrc(args) -> int:
    rid = _bdrc_id(args.target)
    url = f"{BDRC}/resource/{rid}.json"
    d = get_json(url, delay=args.delay)
    key = next((k for k in d if k.rstrip("/").endswith("/" + rid)), None)
    if key is None:
        print(f"[bdrc] {rid} 不在返回的图里；试 /resource/{rid}.ttl 或检查 ID", file=sys.stderr)
        return 1
    ent = d[key]

    def tail(u: str) -> str:
        return u.rsplit("/", 1)[-1]

    labels = [v.get("value", "") for v in ent.get("http://purl.bdrc.io/ontology/core/prefLabel", [])]
    labels += [v.get("value", "") for v in ent.get("http://www.w3.org/2004/02/skos/core#prefLabel", [])]
    labels = list(dict.fromkeys(x for x in labels if x))
    types = [tail(v["value"]) for v in ent.get("http://www.w3.org/1999/02/22-rdf-syntax-ns#type", [])]

    lines = [f"# {labels[0] if labels else rid}"]
    if len(labels) > 1:
        lines.append("其它名称：" + " / ".join(labels[1:]))
    lines.append(f"- BDRC: {rid}")
    if types:
        lines.append("- 类型：" + ", ".join(t for t in types if t not in ("Person",) or len(types) == 1))

    # 生卒：personEvent → PersonBirth / PersonDeath 节点
    dates = []
    for ev in ent.get("http://purl.bdrc.io/ontology/core/personEvent", []):
        node = d.get(ev["value"], {})
        etype = ", ".join(tail(v["value"]) for v in node.get(
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#type", []))
        when = ", ".join(v.get("value", "") for v in node.get(
            "http://purl.bdrc.io/ontology/core/eventWhen", []))
        if when:
            dates.append(f"{etype} {when}")
    if dates:
        lines.append("- 年代：" + "; ".join(dates))

    for prop, label in (
            ("http://purl.bdrc.io/ontology/core/personGender", "性别"),
            ("http://purl.bdrc.io/ontology/core/associatedCentury", "世纪"),
            ("http://purl.bdrc.io/ontology/core/associatedTradition", "传承")):
        vals = [v.get("value", "") for v in ent.get(prop, [])]
        if vals:
            shown = [tail(v) if v.startswith("http") else v for v in vals]
            lines.append(f"- {label}：" + ", ".join(shown))

    # 名号（各语种/各类型），节点就在同一张图里
    names = []
    for nm in ent.get("http://purl.bdrc.io/ontology/core/personName", []):
        node = d.get(nm["value"], {})
        ntype = ", ".join(tail(v["value"]) for v in node.get(
            "http://www.w3.org/1999/02/22-rdf-syntax-ns#type", []))
        lab = _bdrc_label(d, nm["value"])
        if lab:
            names.append(f"{lab}（{ntype}）" if ntype else lab)
    if names:
        lines.append("- 名号：" + "; ".join(names[:12]))
        if len(names) > 12:
            lines.append(f"  （另有 {len(names) - 12} 个名号未列）")

    # 师承/弟子：图上只有 URI，需要另取 label
    def resolve(uris: list[str], cap: int = 12) -> list[str]:
        out = []
        for u in uris[:cap]:
            try:
                sub = get_json(f"{u}.json", delay=max(0.4, args.delay))
                k2 = next((k for k in sub if k.rstrip("/").endswith(u.rsplit("/", 1)[-1])), None)
                out.append(_bdrc_label(sub, k2) if k2 else u.rsplit("/", 1)[-1])
            except SystemExit:
                out.append(u.rsplit("/", 1)[-1])
        return out

    if not args.no_resolve:
        teachers = [v["value"] for v in ent.get("http://purl.bdrc.io/ontology/core/personStudentOf", [])]
        students = [v["value"] for v in ent.get("http://purl.bdrc.io/ontology/core/personTeacherOf", [])]
        if teachers:
            lines.append("- 师承：" + ", ".join(resolve(teachers)))
        if students:
            lines.append("- 弟子：" + ", ".join(resolve(students)))

    notes = []
    for nt in ent.get("http://purl.bdrc.io/ontology/core/note", []):
        node = d.get(nt["value"], {})
        for txt in node.get("http://purl.bdrc.io/ontology/core/noteText", []):
            v = (txt.get("value") or "").strip()
            if not v:
                continue
            v = re.sub(r"\s*\n\s*", " / ", v)
            if v not in notes:          # TOL 与 BDRC 各挂一条同名注记，去重
                notes.append(v)
    if notes:
        lines.append("")
        lines.append("## 注记")
        lines.extend(f"- {n}" for n in notes)

    lines.append("")
    lines.append(f"> 数据：{url}")
    text = "\n".join(lines)
    _emit(args, text, {"source": "bdrc", "id": rid, "url": url,
                       "labels": labels[:5], "chars": len(text)})
    return 0


def cmd_bdrc_search(args) -> int:
    q = {"L_NAME": args.query, "LG_NAME": args.lang, "I_LIM": str(args.limit),
         "format": "json"}
    url = f"{BDRC}/query/table/BLMP?" + "&".join(f"{k}={quote(str(v))}" for k, v in q.items())
    d = get_json(url, delay=args.delay)
    rows = ((d.get("results") or {}).get("bindings") or [])
    if not rows:
        print("(无结果)", file=sys.stderr)
        return 1
    lines = [f"# BDRC 检索：{args.query}（{d.get('numResults', len(rows))} 条）", ""]
    def _key(r):
        sid = (r.get("s") or {}).get("value", "")
        return (0 if "purl.bdrc.io" in sid else 1, sid)
    for r in sorted(rows, key=_key):
        sid = (r.get("s") or {}).get("value", "")
        lit = (r.get("lit") or {}).get("value", "")
        short = sid.rsplit("/", 1)[-1]
        tag = "" if "purl.bdrc.io" in sid else "（外部链接，非 BDRC 本体）"
        lines.append(f"- {lit} — `{short}`  {sid}{tag}")
    lines.append("")
    lines.append("→ 详情：`bdrc <ID>`（P=人物，W=作品，MW=版本，G=机构/地点）")
    text = "\n".join(lines)
    _emit(args, text, {"source": "bdrc-search", "query": args.query,
                       "lang": args.lang, "count": len(rows), "chars": len(text)})
    return 0


def cmd_bdrc_templates(args) -> int:
    d = get_json(f"{BDRC}/queries", delay=args.delay)
    tpls = d if isinstance(d, list) else d.get("queries", [])
    rows = []
    for t in tpls:
        if isinstance(t, dict):
            rows.append((t.get("id", ""), re.sub(r"\s+", " ", t.get("description") or "")))
        else:
            rows.append((str(t), ""))
    if args.query:
        q = args.query.lower()
        rows = [r for r in rows if q in r[0].lower() or q in r[1].lower()]
    lines = [f"# BDRC 查询模板（{len(rows)} 个）", ""]
    for tid, desc in rows:
        lines.append(f"- `{tid}` — {desc}")
    lines.append("")
    lines.append("用法：`bdrc-table <模板> key=value …`（先看模板参数：/queries/<模板>）")
    text = "\n".join(lines)
    _emit(args, text, {"source": "bdrc-templates", "count": len(rows)})
    return 0


def cmd_bdrc_table(args) -> int:
    params = {"format": "json"}
    for kv in args.param or []:
        if "=" not in kv:
            print(f"[bdrc-table] 参数要 k=v 形式：{kv}", file=sys.stderr)
            return 2
        k, v = kv.split("=", 1)
        params[k] = v
    url = f"{BDRC}/query/table/{args.template}?" + "&".join(
        f"{k}={quote(str(v))}" for k, v in params.items())
    d = get_json(url, delay=args.delay)
    rows = ((d.get("results") or {}).get("bindings") or [])
    vars_ = (d.get("head") or {}).get("vars") or (list(rows[0].keys()) if rows else [])
    lines = [f"# {args.template}（{d.get('numResults', len(rows))} 行）", ""]
    if vars_:
        lines.append(" | ".join(vars_))
        lines.append(" | ".join("---" for _ in vars_))
    for r in rows:
        lines.append(" | ".join(str((r.get(v) or {}).get("value", "")) for v in vars_))
    text = "\n".join(lines)
    _emit(args, text, {"source": "bdrc-table", "template": args.template,
                       "params": params, "rows": len(rows)})
    return 0


# ──────────────────────────────────────────────────────── Sahapedia

def _sahapedia_url(target: str) -> str:
    t = target.strip()
    if t.startswith("http"):
        return t
    return f"{SAHAPEDIA}/{t.strip('/')}"


def cmd_sahapedia(args) -> int:
    url = _sahapedia_url(args.target)
    st, html, eng = fetch(url, delay=args.delay)
    if st != 200:
        print(f"[sahapedia] HTTP {st} ({eng}) -> {url}", file=sys.stderr)
        return 1
    soup = html_soup(html)
    h1 = soup.select_one("h1")
    title = h1.get_text(" ", strip=True) if h1 is not None else ""
    block = paragraph_run_block(soup) or biggest_block(
        soup, ["article", "div.field--name-body", "main", "div.content"])
    if block is None:
        print("[sahapedia] 没认到正文容器（站点改版？）", file=sys.stderr)
        return 1
    body = html_to_markdown(block)
    text = f"# {title}\n\n{body}" if title and not body.startswith("# ") else body
    _emit(args, text, {"source": "sahapedia", "url": url, "title": title,
                       "chars": len(text)})
    return 0


def cmd_sahapedia_search(args) -> int:
    index = cached_text("sahapedia_sitemap.xml", f"{SAHAPEDIA}/sitemap.xml",
                        refresh=args.refresh, delay=2.0)
    parts = sitemap_locs(index)
    locs: list[str] = []
    for p in parts:
        u = p if p.startswith("http") else SAHAPEDIA + p
        locs += sitemap_locs(cached_text(
            "sahapedia_" + re.sub(r"[^A-Za-z0-9]+", "_", u)[-40:] + ".xml", u,
            refresh=args.refresh, delay=2.0))
    if args.query:
        q = args.query.lower().replace(" ", "-")
        locs = [u for u in locs if q in unquote(u).lower()]
    shown = locs[:args.limit]
    lines = [f"# Sahapedia 条目索引（{len(locs)} 条命中，显示 {len(shown)}）", ""]
    for u in shown:
        slug = u.rstrip("/").rsplit("/", 1)[-1]
        lines.append(f"- [{slug}]({u})")
    lines.append("\n→ 正文：`sahapedia <slug>`")
    text = "\n".join(lines)
    _emit(args, text, {"source": "sahapedia-sitemap", "count": len(locs)})
    return 0


# ───────────────────────────────────── National Archives of India（题录）

_NAI_FIELDS = ["Title", "Subject", "FileNumber", "Identifier", "Year", "FromYear",
               "Department", "Branch", "Category", "DocumentType", "DigitizedCollection",
               "Place", "Location", "Pages", "FileSize", "Language", "SourceOrganization",
               "BundleBarcode", "FileBarcode", "HeldBy", "AccessionNumber", "CallNumber",
               "Series", "Keywords", "keywords"]


def _nai_url(target: str) -> str:
    t = target.strip()
    if t.startswith("http"):
        return t
    if re.fullmatch(r"[0-9a-fA-F\-]{20,}", t):
        return f"{ABHILEKH}/Category/ItemDetails/ItemDetails?itemId={t}"
    return t


def cmd_nai(args) -> int:
    url = _nai_url(args.target)
    st, html, eng = fetch(url, delay=args.delay, timeout=90)
    if st != 200:
        print(f"[nai] HTTP {st} ({eng}) -> {url}", file=sys.stderr)
        print("[nai] nationalarchives.nic.in 直连会 TLS 断（SSLEOFError），只走 abhilekh-patal.in。",
              file=sys.stderr)
        return 1
    soup = html_soup(html)
    field = soup.find("input", {"name": "ItemMetadata"})
    meta: dict[str, Any] = {}
    if field is not None and field.get("value"):
        import html as _html
        try:
            meta = json.loads(_html.unescape(field["value"]))
        except json.JSONDecodeError:
            meta = {}
    if not meta:
        print("[nai] 页面里没找到 ItemMetadata JSON（模板可能变了）", file=sys.stderr)
        return 1

    def val(k: str) -> str:
        v = meta.get(k)
        if isinstance(v, list):
            v = "; ".join(str(x) for x in v)
        return "" if v is None else str(v).strip()

    title = val("Title") or val("Subject") or val("Identifier")
    lines = [f"# {title[:300]}", ""]
    for k in _NAI_FIELDS:
        v = val(k)
        if v:
            lines.append(f"- **{k}**: {v}")
    extra = [k for k in meta if k not in _NAI_FIELDS and val(k)]
    for k in sorted(extra):
        lines.append(f"- **{k}**: {val(k)}")
    pages, size = val("Pages"), val("FileSize")
    lines.append("")
    if pages or size:
        lines.append(f"> 扫描件：{pages or '?'} 页 / {size or '?'} MB。"
                     "Abhilekh 的阅读器由 JS 二次请求（POST /Category/itemdetails/ReadContent），"
                     "静态页没有 PDF/图片直链；批量取图需浏览器或人工下载。")
    text = "\n".join(lines)
    _emit(args, text, {"source": "nai", "url": url, "identifier": val("Identifier"),
                       "pages": pages or None, "chars": len(text)})
    return 0


def cmd_nai_search(args) -> int:
    url = (f"{ABHILEKH}/Category/Search/QuerySearch?query=" + quote(args.query))
    print("[nai] 检索页内嵌缩略图，单页约 12 MB，稍等…", file=sys.stderr)
    st, html, eng = fetch(url, delay=args.delay, timeout=120)
    if st != 200:
        print(f"[nai] HTTP {st} ({eng}) -> {url}", file=sys.stderr)
        return 1
    seen, rows = set(), []
    for m in re.finditer(r'href="(/Category/ItemDetails/ItemDetails\?itemId=([0-9a-fA-F\-]+))"'
                         r'(?:[^>]*)>(.*?)</a>', html, re.S):
        guid = m.group(2).lower()
        label = re.sub(r"<[^>]+>", " ", m.group(3))
        label = re.sub(r"\s+", " ", label).strip()
        if guid in seen or not label:
            continue
        seen.add(guid)
        rows.append((label, ABHILEKH + m.group(1)))
        if len(rows) >= args.limit:
            break
    if not rows:
        print("[nai] 没解析到条目（页面结构可能变了）", file=sys.stderr)
        return 1
    lines = [f"# Abhilekh Patal 检索：{args.query}（{len(rows)} 条）", ""]
    for label, u in rows:
        lines.append(f"- [{label[:160]}]({u})")
    lines.append("")
    lines.append("→ 题录：`nai <itemId>`；扫描件需在网页阅读器里看。")
    text = "\n".join(lines)
    _emit(args, text, {"source": "nai-search", "query": args.query,
                       "count": len(rows), "chars": len(text)})
    return 0


# ────────────────────────────── Southeast Asia Digital Library（Turnstile 间歇挡）

def _seadl_url(target: str) -> str:
    t = target.strip()
    if t.startswith("http"):
        return t
    if t.startswith("/"):
        return SEADL + t
    # 自由文本检索：SEADL 是 Drupal 11 站点，真实检索端点是 /solr-search/content
    # （旧的 /islandora/search/<词> 在 2026 年改版后不存在，只会撞墙）。
    return f"{SEADL}/solr-search/content?search_api_fulltext={quote(t)}"


def _seadl_trim(text: str) -> str:
    """检索结果页的分面栏（Genre/Country/Collection/Date/Topic…）动辄几百行，
    对读结果没用。"Sort Options" 是结果区与分面区的分界，从这里截断。"""
    if "results found" in text and "\nSort Options" in text:
        text = text.split("\nSort Options", 1)[0].rstrip()
        text += "\n\n> （已省略筛选面板；要按 facet 过滤请直接打开原页）"
    return text


def cmd_seadl(args) -> int:
    url = _seadl_url(args.target)
    st, html, eng = fetch(url, delay=args.delay, tries=2, timeout=45)
    # Turnstile 是间歇的：命中墙页时先原地等几秒重试，往往同一 URL 就通了。
    for attempt in range(3):
        if st == 200 and "Verifying connection" not in html:
            soup = html_soup(html)
            block = (biggest_block(soup, ["main", "div#content", "div.content", "article"])
                     or paragraph_run_block(soup))
            if block is None:
                print("[seadl] 页面取到了但没认到正文容器", file=sys.stderr)
                return 1
            text = _seadl_trim(html_to_markdown(block))
            _emit(args, text, {"source": "seadl", "url": url, "via": "live",
                               "chars": len(text)})
            return 0
        if attempt < 2:
            print(f"[seadl] 命中 Turnstile 墙页，等 5 秒重试（{attempt + 2}/3）…",
                  file=sys.stderr)
            time.sleep(5)
            st, html, eng = fetch(url, delay=0.5, tries=1, timeout=45)

    snap = wayback_snapshot(url) or cdx_snapshot(url)
    if snap is not None:
        st2, html2, eng2 = fetch(snap[0], delay=args.delay, tries=2)
        if st2 == 200:
            soup = html_soup(html2)
            block = (biggest_block(soup, ["main", "div#content", "div.content", "article"])
                     or paragraph_run_block(soup))
            text = html_to_markdown(block) if block is not None else ""
            text = _seadl_trim(text)
            text = (f"> 来源：Wayback 快照 {snap[1]}（原站用 Turnstile 挡脚本）\n\n" + text)
            _emit(args, text, {"source": "seadl", "url": url, "via": f"wayback:{snap[1]}",
                               "chars": len(text)})
            return 0

    print(f"[seadl] HTTP {st} ({eng}) -> {url}", file=sys.stderr)
    print("[seadl] 这次没拿到：SEADL 的 Cloudflare Turnstile 是间歇性的——实测直连约 2/3 命中，"
          "其余靠 Wayback（约 1/5），两样都没有才失败。"
          "稍等几秒重跑一次通常就过；如果连续失败，用浏览器自己打开这个 URL（你能访问该站），"
          "把页面存成 HTML 或 PDF 交给 OCR/抓取流程。",
          file=sys.stderr)
    return 1


# ─────────────────────────────────────────────────────────────── Doctor

DOCTOR_TARGETS = [
    ("wikipedia-en", "https://en.wikipedia.org/api/rest_v1/page/summary/Bactria"),
    ("wikipedia-de", "https://de.wikipedia.org/api/rest_v1/page/summary/Baktrien"),
    ("wikipedia-fa", "https://fa.wikipedia.org/api/rest_v1/page/summary/بلخ"),
    ("wikipedia-ru", "https://ru.wikipedia.org/api/rest_v1/page/summary/Бактрия"),
    ("wikidata", "https://www.wikidata.org/w/api.php?action=wbgetentities&ids=Q132646&format=json&props=labels"),
    ("wikidata-sparql", "https://query.wikidata.org/sparql?query=SELECT%20*%20WHERE%20%7B%3Fs%20%3Fp%20%3Fo%7D%20LIMIT%201&format=json"),
    ("iranica", "https://www.iranicaonline.org/articles/bactria/"),
    ("grokipedia", "https://grokipedia.com/page/Bactria"),
    ("pleiades", "https://pleiades.stoa.org/places/423025/json"),
    ("britannica", "https://www.britannica.com/place/Bactria"),
    ("crossref", "https://api.crossref.org/works?query=Bactria&rows=1"),
    ("openlibrary", "https://openlibrary.org/search.json?q=Bactria&limit=1"),
    ("wayback-api", "http://archive.org/wayback/available?url=iranicaonline.org/articles/bactria"),
    ("runivers", "https://runivers.ru/articles/bolshaya-igra/malbruk-v-pokhod-poekhal-akh-budet-li-nazad--593910/"),
    ("runivers-lib", "https://runivers.ru/library/594212.html"),
    ("treasuryoflives", "https://treasuryoflives.org/biographies/view/Milarepa/3178"),
    ("bdrc", "https://purl.bdrc.io/resource/P1853.json"),
    ("sahapedia", "https://www.sahapedia.org/icons-of-love-and-devotion"),
    ("abhilekh", "https://www.abhilekh-patal.in/Category/ItemDetails/ItemDetails?itemId=fa2d037a-f211-44ee-8044-db2f0f658626"),
    ("seadl", "https://sea.lib.niu.edu/"),
]


def cmd_doctor(args) -> int:
    rows = []
    for name, url in DOCTOR_TARGETS:
        # TOL 的 403 是可恢复的 CF 挑战：等一会儿再试一次，别把「本分钟被挡」
        # 记成「永久不可用」。
        is_tol = name == "treasuryoflives"
        st, text, eng = fetch(url, delay=0.6, tries=2 if is_tol else 1, timeout=30,
                              cf_backoff=8.0 if is_tol else 0.0)
        ok = "OK  " if st == 200 else "FAIL"
        note = ""
        low = (text or "").lower()
        if "just a moment" in low or "__cf_chl" in low:
            note = "cloudflare 挑战"
        elif "anubis" in low and "proof-of-work" in low:
            note = "anubis PoW"
        elif "verifying connection" in low or "turnstile" in low:
            ok, note = "WALL", "Turnstile 间歇挡（直连约 2/3；重试或走 Wayback）"
        elif name == "treasuryoflives" and st == 200:
            note = "OK（CF 冷却期会 403，命令内会退避+走快照）"
        elif name == "pleiades" and st == 200:
            note = "只 /json 可读，HTML 页被 Anubis 挡"
        rows.append((ok, name, st, eng, note, len(text or "")))
    print(f"{'':6}{'source':16}{'http':6}{'engine':40}note")
    print("-" * 96)
    for ok, name, st, eng, note, n in rows:
        print(f"{ok:6}{name:16}{st:<6}{(eng or '')[:38]:40}{note}  [{n}B]")
    bad = [r[1] for r in rows if r[0] not in ("OK  ", "WALL")]
    print()
    if bad:
        print("不可用：" + ", ".join(bad))
        print("→ 这些源需要真浏览器或换入口；抓取时优先用 OK 的源。")
    if "treasuryoflives" in bad:
        print("注：treasuryoflives 的 403 多半是 Cloudflare 冷却期（等 20–60 秒会恢复），"
              "`tol` 命令自带退避并会改用 Wayback 的 essay 快照，别当永久失败。")
    if any(r[0] == "WALL" for r in rows):
        print("注：seadl 的 Turnstile 是间歇性的——同一 URL 隔几秒重跑多半就直连成功；"
              "`seadl` 会先重试再走 Wayback，两样都没有时才报失败（失败就请用户自己开浏览器）。")
    return 0


# ─────────────────────────────────────────────────────────────── 输出

def _emit(args, text: str, meta: dict) -> None:
    meta = {
        **meta,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tool_version": __version__,
    }
    if args.format == "json":
        payload = json.dumps({"meta": meta, "text": text}, ensure_ascii=False, indent=2)
    else:
        payload = text
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
        print(f"[dsh-multilingual-sources] 写入 {args.out} ({len(payload)} chars)", file=sys.stderr)
    else:
        sys.stdout.write(payload + "\n")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="dsh-multilingual-sources",
        description="多语种参考源取文（Wikipedia / Wikidata / Iranica / Runivers / TOL / BDRC / Sahapedia / NAI / SEADL 等）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, *, delay: float):
        sp.add_argument("--format", choices=["md", "json"], default="md",
                        help="输出格式（默认 md；json 带 meta 溯源信息）")
        sp.add_argument("-o", "--out", help="写入文件而不是 stdout")
        sp.add_argument("--delay", type=float, default=delay,
                        help=f"同 host 请求最小间隔秒数（默认 {delay}）")

    sp = sub.add_parser("iranica", help="Encyclopaedia Iranica 条目全文")
    sp.add_argument("target", help="slug（如 bactria）或完整 URL")
    sp.add_argument("--sub", choices=["auto", "all", "none"], default="auto",
                    help="auto=父页有正文就只取父页、否则跟进分节子页；all=全抓；none=只要父页")
    sp.add_argument("--max-subs", type=int, default=12)
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_iranica)

    sp = sub.add_parser("iranica-index", help="建/更新 Iranica 全部条目 slug 索引")
    sp.add_argument("--refresh", action="store_true")
    sp.set_defaults(func=cmd_iranica_index)

    sp = sub.add_parser("iranica-search", help="在本地 slug 索引里模糊查条目")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=20)
    sp.set_defaults(func=cmd_iranica_search)

    sp = sub.add_parser("wiki", help="Wikipedia 正文")
    sp.add_argument("title")
    sp.add_argument("--lang", default="en", help="语言代码，默认 en（de/ru/fa/ja/ar/zh…）")
    sp.add_argument("--full", action="store_true", help="全文（默认只要导言摘要）")
    common(sp, delay=0.3)
    sp.set_defaults(func=cmd_wiki)

    sp = sub.add_parser("wikidata", help="Wikidata 实体事实与坐标")
    sp.add_argument("target", help="QID 或 Wikipedia 标题")
    common(sp, delay=0.3)
    sp.set_defaults(func=cmd_wikidata)

    sp = sub.add_parser("grokipedia", help="Grokipedia 正文")
    sp.add_argument("title")
    common(sp, delay=1.0)
    sp.set_defaults(func=cmd_grokipedia)

    sp = sub.add_parser("pleiades", help="Pleiades 古典地名")
    sp.add_argument("target", help="Pleiades 数字 id 或地名")
    sp.add_argument("--limit", type=int, default=5)
    common(sp, delay=1.0)
    sp.set_defaults(func=cmd_pleiades)

    sp = sub.add_parser("wayback", help="Wayback 快照取文")
    sp.add_argument("url")
    sp.add_argument("--meta-only", action="store_true", help="只打印快照 URL")
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_wayback)

    sp = sub.add_parser("britannica", help="Britannica（通常被拦，给诊断与替代）")
    sp.add_argument("title")
    common(sp, delay=1.0)
    sp.set_defaults(func=cmd_britannica)

    sp = sub.add_parser("doctor", help="各源可达性矩阵")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("runivers", help="Руниверс 文章全文 / 系列目录 / 书页题录")
    sp.add_argument("target", help="文章 URL、系列 slug、或书号（如 594212）")
    sp.add_argument("--pages", type=int, default=1,
                    help="系列页翻页数（列表卡片，默认 1 页）")
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_runivers)

    sp = sub.add_parser("tol", help="Treasury of Lives 藏传人物传记（题录 + 正文）")
    sp.add_argument("target", help="完整 URL 或 <Slug>/<id>，如 Milarepa/3178")
    sp.add_argument("--cf-wait", type=float, default=20.0,
                    help="被 Cloudflare 挑战后等多少秒重试（默认 20）")
    sp.add_argument("--bdrc", action="store_true",
                    help="该条目没有正文时，用页面上的 BDRC 号补一份 BDRC 摘要")
    common(sp, delay=3.0)
    sp.set_defaults(func=cmd_tol)

    sp = sub.add_parser("tol-sitemap", help="查 TOL 条目 slug（13k 条，sitemap 索引）")
    sp.add_argument("query", nargs="?", help="关键词，匹配 URL 里的 slug（不是全文检索）")
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--refresh", action="store_true")
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_tol_sitemap)

    sp = sub.add_parser("bdrc", help="云藏 BDRC 人物/作品资源（purl RDF-JSON）")
    sp.add_argument("target", help="P1853 / W… / MW… 或 purl URL")
    sp.add_argument("--no-resolve", action="store_true", help="不解析师承/弟子姓名（省请求）")
    common(sp, delay=0.5)
    sp.set_defaults(func=cmd_bdrc)

    sp = sub.add_parser("bdrc-search", help="BDRC 名称检索（BLMP 模板）")
    sp.add_argument("query")
    sp.add_argument("--lang", default="en", help="标签语言（en/bo/zh…）")
    sp.add_argument("--limit", type=int, default=20)
    common(sp, delay=0.5)
    sp.set_defaults(func=cmd_bdrc_search)

    sp = sub.add_parser("bdrc-templates", help="列出 BDRC 查询模板（92 个）")
    sp.add_argument("query", nargs="?", help="按模板 id/说明过滤")
    common(sp, delay=0.5)
    sp.set_defaults(func=cmd_bdrc_templates)

    sp = sub.add_parser("bdrc-table", help="跑任意 BDRC 查询模板（表格）")
    sp.add_argument("template")
    sp.add_argument("param", nargs="*", help="k=v 参数，如 L_NAME=marpa")
    common(sp, delay=0.5)
    sp.set_defaults(func=cmd_bdrc_table)

    sp = sub.add_parser("sahapedia", help="Sahapedia 长文（南亚艺术/历史）")
    sp.add_argument("target", help="slug 或 URL（文章在根级，没有 /article/ 前缀）")
    common(sp, delay=1.5)
    sp.set_defaults(func=cmd_sahapedia)

    sp = sub.add_parser("sahapedia-search", help="查 Sahapedia 文章 slug（sitemap 索引）")
    sp.add_argument("query", nargs="?", help="关键词，匹配 URL slug（不是全文检索）")
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--refresh", action="store_true")
    common(sp, delay=1.5)
    sp.set_defaults(func=cmd_sahapedia_search)

    sp = sub.add_parser("nai", help="印度国家档案馆 Abhilekh Patal 条目题录")
    sp.add_argument("target", help="itemId（guid）或条目 URL")
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_nai)

    sp = sub.add_parser("nai-search", help="Abhilekh Patal 检索（只出题录链接，页大）")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=15)
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_nai_search)

    sp = sub.add_parser("seadl", help="SEADL 东南亚数字图书馆（Turnstile 间歇挡，约 2/3 直连；其余走 Wayback）")
    sp.add_argument("target", help="URL / 路径 / 检索词")
    common(sp, delay=2.0)
    sp.set_defaults(func=cmd_seadl)

    sp = sub.add_parser("sparql", help="Wikidata SPARQL 查询（找带坐标的地物）")
    sp.add_argument("--query", "-q", help="SPARQL 语句")
    sp.add_argument("--file", "-f", help="从文件读 SPARQL")
    sp.add_argument("--preset", choices=["bbox"], help="bbox=给经纬度框，列出框内带坐标的条目")
    sp.add_argument("--bbox", help="西,南,东,北（十进制度），配 --preset bbox")
    sp.add_argument("--type", help="限定 P31 类型 QID（可含子类），如 Q515 城市")
    sp.add_argument("--limit", type=int, default=200)
    sp.add_argument("--lang", default="en", help="标签语言，默认 en")
    common(sp, delay=1.0)
    sp.set_defaults(func=cmd_sparql)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if cffi is None and args.cmd not in ("doctor",):
        print("[dsh-multilingual-sources] 未装 curl_cffi，退化为 requests（会被 Cloudflare 拦）。"
              "装：python -m pip install curl_cffi", file=sys.stderr)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
