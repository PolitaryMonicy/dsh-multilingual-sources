---
name: dsh-multilingual-sources
description: Retrieve full text, metadata, and coordinates from multilingual reference sources — Wikipedia (any language edition), Wikidata and SPARQL, Encyclopaedia Iranica, Grokipedia, Pleiades, Wayback, Руниверс, Treasury of Lives (Tibetan biographies), BDRC (Tibetan Buddhist resource), Sahapedia (South Asian art and history), the Indian National Archives (Abhilekh Patal), and SEADL — through one local CLI that handles many bot walls. Use when you need an encyclopedia article, a gazetteer entry, a Tibetan or South Asian biographical entry, an archive record, an ancient site's coordinates, or a Wayback copy.
whenToUse: The task needs a reference text or structured fact from one of the supported sources (an Iranica article, a Wikipedia article in Russian/Persian/Japanese/Korean/French, a QID's coordinates, "which ancient sites lie in this bbox"), a Tibetan Buddhist person or work (Milarepa, Marpa, a BDRC P/W id), a South Asian art or history essay, an Indian archive record, or a dead-link snapshot. Also use it to decide which encyclopedias are actually reachable before promising the user a source.
---

# Multilingual reference sources (one CLI, known reachability)

`dsh_multilingual_sources.py` is a local CLI for reference sources whose full text is often hard to get with a generic web fetcher. It is a **CLI plus this skill, not a DSH plugin or MCP server**. It needs no API key.

Set the path once; from the repository root `$root` falls back to the current directory:

```powershell
$root = if ($env:DSH_MULTILINGUAL_SOURCES_ROOT) { $env:DSH_MULTILINGUAL_SOURCES_ROOT } else { (Get-Location).Path }
$py  = 'python'                       # or an explicit interpreter path
$src = Join-Path $root 'dsh_multilingual_sources.py'
```

The examples below are PowerShell. On other platforms run `python dsh_multilingual_sources.py ...` from the repository root. Every command exits 0 on success and 1 on a fetch failure; most retrieval commands accept `--format md|json`, `--out FILE`, and `--delay SECONDS`. `doctor` and `iranica-index` do not accept the common output options.

`curl_cffi` is what gives the HTTP client a browser-like TLS fingerprint and gets past many header/JA3 filters. Interactive challenges (Cloudflare, Anubis, Turnstile) still fail; the CLI reports them rather than returning empty text or a fake article.

**Start every research session with the health check:**

```powershell
& $py $src doctor
```

## Reachability (maintainer's tests, late 2026; re-check with `doctor`)

| Source | State | How to use it |
|---|---|---|
| Wikipedia (any language edition) | **OK** | `wiki <title> --lang xx [--full]`; `xx` includes en/de/fr/ru/ja/ko/zh/fa/ar and many more |
| Wikidata entity, labels, coordinates | **OK** | `wikidata <QID or title>` |
| Wikidata SPARQL (bbox, type) | **OK** via `curl_cffi` | `sparql --preset bbox ...` |
| Encyclopaedia Iranica | **OK** | `iranica <slug>`; follows section subpages |
| Grokipedia | **OK** | `grokipedia <title>` |
| Wayback Machine | **OK** (snapshot API plus raw body) | `wayback <url>` |
| Руниверс (runivers.ru) | **OK** | `runivers <slug|url|book-id>`; book pages are scans |
| Treasury of Lives | **OK for pages and essays**; only about 15% of person records have an essay | `tol <Slug>/<id>`; `--bdrc` fills metadata for essay-less records |
| BDRC (云藏) | **OK** (`purl.bdrc.io` RDF-JSON) | `bdrc P1853`, `bdrc-search marpa` |
| Sahapedia | **OK** | `sahapedia <slug>`, `sahapedia-search <word>` |
| Abhilekh Patal (National Archives of India) | **Records only** | `nai <itemId>`; scans need a real browser |
| SEADL | **Intermittent**; roughly two-thirds live, part of the rest via Wayback | `seadl <url|free text>`; retry once, then use the browser |
| Pleiades | **JSON OK**, HTML behind Anubis | `pleiades <id|name>`; offline bulk data is not included |
| Britannica | **Blocked** by a Cloudflare challenge | `britannica <title>` returns diagnosis and alternatives only |
| Kotobank / EncyKorea / Encyclopædia Universalis | **Not included** | Use `wiki --lang ja/ko/fr`; do not claim direct access to these encyclopedias |

Do not burn turns trying to defeat a live interactive challenge. State which source is unavailable and offer alternatives: Wikipedia in the same language, Iranica, Wikidata, a library scan the user can open or OCR, or a Wayback copy if one really exists.

## Encyclopaedia Iranica

Iranica is a strong source for Iranian, Central Asian, and South Asian historical topography. Two practical facts:

1. The **entry page** (`/articles/bactria/`) often holds only a table of contents; the prose lives on **section subpages**. `--sub auto` (default) detects a TOC-only parent and follows subpages. `--sub all` forces all of them.
2. Entry slugs are transliterated and sometimes percent-encoded (`%e1%b8%a1azni-...` is ḡazni). Search the local index instead of guessing:

```powershell
& $py $src iranica-index                        # build/refresh the slug index (data\iranica_slugs.txt)
& $py $src iranica-search ghazni --limit 10     # digraph and diacritic tolerant
& $py $src iranica bactria --sub all --format md
& $py $src iranica "https://www.iranicaonline.org/articles/balkh/" --format json
```

Output keeps section headings so a long entry remains navigable. `--format json` records the source URL, retrieval time, and tool version for citation. The repository ships a seed index; run `iranica-index --refresh` if it is missing or stale.

## Wikipedia, Wikidata, and coordinates

```powershell
& $py $src wiki Balkh --lang en                 # lead section and coordinates
& $py $src wiki Балх --lang ru --full           # full article in another language edition
& $py $src wiki バルフ --lang ja                # Japanese Wikipedia
& $py $src wiki 박트리아 --lang ko               # Korean Wikipedia
& $py $src wiki Bactriane --lang fr --full      # French Wikipedia
& $py $src wikidata Q182159                     # labels in several languages, P31, coordinates, country, Pleiades id...
& $py $src sparql --preset bbox --bbox "66.5,36.5,67.5,37.0" --limit 50
& $py $src sparql --preset bbox --bbox "66.5,36.5,67.5,37.0" --type Q515
```

- Non-English editions are often better for local toponymy: Russian for Central Asia, Persian for Iran and Afghanistan, German for classical geography, and Japanese/Korean/French for their own scholarly traditions. `--lang` takes a language code; built-in aliases cover common editions, and other codes are passed through.
- Default output is the lead and coordinates; `--full` returns the whole article.
- A 429 from a Wikipedia edition means rate limiting. Raise `--delay 1.0` and retry rather than treating the source as broken.
- `sparql --preset bbox` answers "what settlements or sites are recorded inside this map frame?" It returns items with coordinates, type labels, and QIDs that can be expanded with `wikidata`. Bounding-box order is **west,south,east,north** in decimal degrees.
- Wikipedia editions are not replacements for native encyclopedias such as Kotobank, EncyKorea, or Universalis. If the user specifically needs one of those, say plainly that this CLI does not provide it.

## Руниверс, TOL, BDRC, Sahapedia, NAI, SEADL

Each source has a different failure mode. Read the caveat before promising full text.

```powershell
# Руниверс — Russian encyclopedia and book-series articles
& $py $src runivers bolshaya-igra --pages 2
& $py $src runivers "https://runivers.ru/articles/bolshaya-igra/malbruk-v-pokhod-poekhal-akh-budet-li-nazad--593910/"
& $py $src runivers 594212                    # book page: bibliography only, the body is a scan

# Treasury of Lives — Tibetan biographies
& $py $src tol Milarepa/3178
& $py $src tol bsod-nams-bstan-pa/2 --bdrc    # metadata-only record: BDRC fills dates and teachers
& $py $src tol-sitemap milarepa               # search person slugs from sitemap.xml

# BDRC — Tibetan Buddhist persons, works, instances
& $py $src bdrc P1853                         # names, dates, teachers, students, tradition
& $py $src bdrc W1KG1234 --no-resolve         # fewer label lookups
& $py $src bdrc-search marpa --limit 10
& $py $src bdrc-templates person              # list the available query templates
& $py $src bdrc-table Persons_all I_LIM=5

# Sahapedia — South Asian art and history long reads
& $py $src sahapedia icons-of-love-and-devotion
& $py $src sahapedia-search sufi --limit 20

# National Archives of India — record metadata, not the scan
& $py $src nai fa2d037a-f211-44ee-8044-db2f0f658626
& $py $src nai-search "Netaji" --limit 15

# SEADL — intermittent Turnstile; try live, then Wayback
& $py $src seadl https://sea.lib.niu.edu/islandora/art-age-doi-moi
& $py $src seadl burma
```

Non-obvious facts that save debugging time:

- **Руниверс**: article prose is in `div.detail_text`, but the whole page is wrapped in `<nav class="header__nav menu">`. A generic "strip nav/header" cleanup deletes the article with it. The tool therefore never calls `drop_noise()` on a Runivers page; keep it that way. `/lib/...` is the dead old site; use `/articles/` and `/library/`. Book pages are **scans**: `detail_text` is empty and only bibliographic information remains. Output says `kind=scan` and tells the reader to OCR the scan separately.
- **Treasury of Lives**: the biography body is not in the static HTML. The page loads `/en/biographies/essay/<n>/<id>` via jQuery; the tool fetches that URL without an `X-Requested-With` header, because that header causes 403. In the maintainer's late-2026 test at a 3–4 second pace, 34/34 page fetches and 7/7 essay fetches succeeded. The earlier "whole site 403" was a cooldown, cleared by backing off. The real limit is coverage: only about 15% of the 13,194 person records have an essay; the rest say "We do not yet have a biography". Pass `--bdrc` for those; the tool reads the BDRC id from the page and prints names, dates, teachers, students, and notes clearly labeled as BDRC (a bibliographic database, not biography prose). The `/biographies` listing is permanently 403; use `sitemap.xml` through `tol-sitemap`.
- **BDRC**: `api.bdrc.io` is dead (502 and certificate mismatch); do not retry it. Use `purl.bdrc.io/resource/<ID>.json`. `Res_byName` and `Outline_search` are broken server-side; `BLMP` works. Search results pointing at `wikidata.org` are external links, not BDRC records; the tool marks them.
- **Sahapedia**: articles sit at root-level slugs (no `/article/` prefix). The body is a class-less `<div>`; the tool picks the div with the most direct `<p>` text. If a page returns nav-only text, the selector failed: report it, do not invent content.
- **NAI / Abhilekh Patal**: `nationalarchives.nic.in` fails at TLS; use `abhilekh-patal.in`. Record metadata lives in a hidden `<input name="ItemMetadata">` whose value is HTML-escaped JSON. Scans are loaded by a JS POST; there is no static PDF or image URL. Deliver the citation and tell the user the scan is manual.
- **SEADL**: Cloudflare Turnstile is intermittent, not absolute. In the maintainer's late-2026 test on real collection and object pages, 8/12 were live, 2/12 came from Wayback, and 2/12 from neither (about 83% retrievable). A small "Verifying connection" response means the request hit the wall; retry once after a few seconds before declaring failure. Real pages are `/islandora/<collection>`, `/islandora/object/<id>`, and search `/solr-search/content?search_api_fulltext=<word>` (the old `/islandora/search/<word>` is gone; free text is mapped for you). If it keeps failing, ask the user to open the page in a browser and save the HTML or PDF; do not pretend a Wayback copy is live.

## Pleiades (classical places)

The website's HTML is behind Anubis, but `https://pleiades.stoa.org/places/<id>/json` is readable, so a single record works online:

```powershell
& $py $src pleiades 423025
& $py $src pleiades "Bactra" --limit 5
```

Pleiades records the excavated or ancient site rather than a modern town center, so it is a useful authority for ancient-site coordinates. Each record can carry `reprLat`/`reprLong`, `locationPrecision` (`precise`/`rough`/`unlocated`), feature types, and period keys. Keep `unlocated` visible as a question, not a dot on a map.

The bulk offline Pleiades database is **not part of this repository** and is not required by this skill. If a task genuinely needs a full offline snapshot, download the official Pleiades dumps from `https://atlantides.org/downloads/pleiades/dumps/` and process them separately. Online single-record and name lookup remain available through the CLI.

## Dead links

```powershell
& $py $src wayback "https://www.iranicaonline.org/articles/bactria/" --meta-only
& $py $src wayback "https://www.iranicaonline.org/articles/bactria/"
```

`--meta-only` prints the closest snapshot URL, which is useful as a stable citation when the live page changes. Wayback coverage is partial; a missing snapshot is not a retrieval bug.

## Rules that keep the output trustworthy

1. **Cite what the tool returns**, not what you remember. Keep URL, retrieval date, and heading. `--format json` puts `retrieved_at` (UTC, ISO 8601) and `tool_version` in `meta`, alongside the source URL where available.
2. **Never silently substitute** one source for another. If the user asked for Britannica, Kotobank, EncyKorea, or Universalis and it is not available through this CLI, say so and name the actual alternative.
3. **Respect the sites.** In the maintainer's late-2026 check, Iranica's `robots.txt` set `Crawl-Delay: 20`; the default `--delay 2.0` for Iranica is a compromise for manual lookups. Do not run a hundred-entry crawl; fetch the entries the task actually needs, check current `robots.txt`, and raise `--delay` for batch work. For TOL and SEADL, use `--delay 8–10` and no concurrency.
4. **Transliteration is data.** Iranica romanization (ḵ, ḡ, ā, š, ʿ) is not a typo to normalize away; keep the source spelling next to any modern form.
5. **Coordinates need context.** Wikidata gives modern site coordinates. For a historical map, treat them as an anchor, not a claim about period geography; state the caveat when a location is contested or has shifted (for example, river-course changes on the Oxus).
6. **Do not republish copyrighted full text.** Use retrieved passages for analysis and citation, note the author and URL, and do not mirror whole sites.
