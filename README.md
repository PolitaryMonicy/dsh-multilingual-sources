# dsh-multilingual-sources

一个面向 DSH agent、也适合直接使用的**多语种参考源取文 CLI**。它把 Wikipedia（任意语种）、Wikidata、Encyclopaedia Iranica、Руниверс、Treasury of Lives、BDRC、Sahapedia、Abhilekh Patal、SEADL、Pleiades 和 Wayback 等分散的入口收拢成一个命令：取回正文、题录、结构化事实与坐标，并保留可核对的出处。

它处理的是**值得专门适配、普通网页抓取又容易拿不到正文**的来源，而不是做通用搜索。适合历史、地理、宗教学、区域研究等需要原文和书目信息的任务。

> **关于"多语种"的范围**：目前的多语种能力主要来自 Wikipedia 的不同语言版本（内置 `en`、`de`、`fr`、`ja`、`ko`、`ru`、`fa`、`ar`、`zh` 等 30 个常用语言代码，也可传入其他语言代码）、Wikidata 的多语言标签、俄语 Руниверс、伊朗学 Iranica、藏传 TOL/BDRC、南亚 Sahapedia，以及印度和东南亚的档案来源。
>
> 本项目**没有**专门接入日本的 Kotobank、韩国的 EncyKorea、法国的 Encyclopædia Universalis 等本土百科。需要日、韩、法资料时，可以用对应语言的 Wikipedia（`--lang ja/ko/fr`）和 Wikipedia 所引用的来源。

## 它不是什么

- 不是网页搜索引擎，也不是任意网站抓取框架。
- 不是 DSH 插件包或 MCP 服务；它是一个 Python 脚本加一份给 agent 的 `SKILL.md`，不需要申请 API Key。
- 不绕过 Cloudflare 交互式挑战、Anubis、Turnstile、登录墙或付费墙。遇到这些墙时，工具会给出诊断或退回到公开的 Wayback 快照，而不是伪造正文。
- 不保证抓取结果永远可用。站点结构、反爬策略和覆盖范围都会变化；使用前先跑 `doctor`。

## 目前支持的来源

| 来源 | 取到什么 | 状态与边界 |
| --- | --- | --- |
| Wikipedia | 指定语言版本的导言或全文、坐标、主图 | 任意语言代码；内置常用语言表。默认只取导言，`--full` 取全文 |
| Wikidata | 多语言标签、描述、类型、坐标、所属、人口、站点链接等 | `wikidata <QID或标题>`；`sparql` 支持任意查询和 bbox 预设 |
| Encyclopaedia Iranica | 条目正文；自动跟进分节子页 | Iranica 的父页常常只有目录，正文在分节页；支持本地 slug 索引检索 |
| Grokipedia | 整篇正文 | 由 AI 生成的百科内容，适合作为线索，不宜单独当作权威依据 |
| Wikidata SPARQL | 带坐标、类型等条件的查询结果 | 可用 `--preset bbox --bbox 西,南,东,北` 找图幅内的条目 |
| Руниверс（runivers.ru） | 俄文百科、丛书文章全文 | 书页 `/library/<n>.html` 往往只有书目信息，正文是扫描件，需要另行 OCR |
| Treasury of Lives | 藏传人物传记全文和题录 | 全库只有一部分人物有传记正文；没有正文的条目可用 `--bdrc` 补生卒、师承等元数据 |
| BDRC（云藏） | 人物、作品的 RDF-JSON：名号、生卒事件、师承、弟子、传承等 | 是书目/人物数据库，不提供传记正文；`bdrc-search` 使用可用的 `BLMP` 模板 |
| Sahapedia | 南亚艺术、历史长文 | 正文容器没有稳定 class，工具按段落密度定位；改版时可能失效 |
| Abhilekh Patal（印度国家档案馆） | 档案条目题录 | 扫描件由网页 JS 加载，没有静态 PDF/图片直链，需要人工在浏览器中查看或保存 |
| SEADL | 东南亚数字图书馆的页面正文 | Turnstile 间歇性拦截；先直连，失败后尝试 Wayback，仍可能失败 |
| Pleiades | 古典地名条目与坐标 | 在线 JSON 可读，HTML 页受 Anubis 保护；本仓库不附带离线全量数据库 |
| Wayback Machine | 快照元数据和快照正文 | 用于死链、快照对照或站点临时不可用时的公开存档 |
| Britannica | 仅诊断，不返回正文 | 当前通常被 Cloudflare 交互挑战拦截；工具会明确报错，不会假装取到了正文 |
| Crossref / OpenLibrary | 仅出现在 `doctor` 的可达性体检中 | 目前没有独立的取文子命令 |

维护者在 2026 年 11 月对 TOL、SEADL 等来源做过实测；站点行为会变化，最新状态以 `doctor` 的输出为准。

## 安装

需要 Python 3.10 或更高版本，以及四个 Python 包：

```powershell
python -m pip install -r requirements.txt
```

`curl_cffi` 提供浏览器级 TLS/HTTP 指纹，是本工具能访问 Iranica 等对普通脚本请求较敏感的公开站点的关键。若没有安装它，脚本会退回 `requests`，部分来源会失败。

## 快速开始

以下示例假定当前目录是仓库根目录；其他平台把 `python` 换成对应的 Python 解释器即可。

```powershell
python dsh_multilingual_sources.py --version
python dsh_multilingual_sources.py --help
python dsh_multilingual_sources.py doctor
```

先看体检结果，再取需要的来源：

```powershell
# Wikipedia：语言版本由 --lang 指定，--full 取全文
python dsh_multilingual_sources.py wiki "Bactria" --lang en --full
python dsh_multilingual_sources.py wiki "Бактрия" --lang ru
python dsh_multilingual_sources.py wiki "バクトリア" --lang ja
python dsh_multilingual_sources.py wiki "박트리아" --lang ko
python dsh_multilingual_sources.py wiki "Bactriane" --lang fr

# Wikidata 与 SPARQL
python dsh_multilingual_sources.py wikidata Q132646
python dsh_multilingual_sources.py sparql --preset bbox --bbox "66.5,36.5,67.5,37.0" --limit 50
python dsh_multilingual_sources.py sparql --preset bbox --bbox "66.5,36.5,67.5,37.0" --type Q515

# Iranica：先查本地 slug 索引，再取正文
python dsh_multilingual_sources.py iranica-search balkh --limit 20
python dsh_multilingual_sources.py iranica balkh --sub all
python dsh_multilingual_sources.py iranica "https://www.iranicaonline.org/articles/balkh/" --format json

# 俄文百科全书与长篇参考文章
python dsh_multilingual_sources.py runivers bolshaya-igra --pages 2
python dsh_multilingual_sources.py runivers "https://runivers.ru/articles/bolshaya-igra/malbruk-v-pokhod-poekhal-akh-budet-li-nazad--593910/"

# 藏传人物：TOL 与 BDRC
python dsh_multilingual_sources.py tol Milarepa/3178
python dsh_multilingual_sources.py tol bsod-nams-bstan-pa/2 --bdrc
python dsh_multilingual_sources.py tol-sitemap milarepa
python dsh_multilingual_sources.py bdrc P1853
python dsh_multilingual_sources.py bdrc-search marpa --limit 10

# 南亚、印度档案、东南亚数字图书馆
python dsh_multilingual_sources.py sahapedia icons-of-love-and-devotion
python dsh_multilingual_sources.py sahapedia-search sufi --limit 20
python dsh_multilingual_sources.py nai fa2d037a-f211-44ee-8044-db2f0f658626
python dsh_multilingual_sources.py nai-search "Netaji" --limit 15
python dsh_multilingual_sources.py seadl burma

# 古典地名与死链快照
python dsh_multilingual_sources.py pleiades 423025
python dsh_multilingual_sources.py wayback "https://www.iranicaonline.org/articles/bactria/" --meta-only
python dsh_multilingual_sources.py wayback "https://www.iranicaonline.org/articles/bactria/"
```

### 输出与引用

大多数取文、检索子命令支持以下通用选项：

| 选项 | 作用 |
| --- | --- |
| `--format md` | 输出 Markdown/纯文本，默认值 |
| `--format json` | 输出 `{"meta": {...}, "text": "..."}` |
| `-o FILE` / `--out FILE` | 写入文件而不是标准输出 |
| `--delay SECONDS` | 同一 host 的最小请求间隔 |

`--format json` 的 `meta` 会包含来源特有的字段（如 `source`、`url`、`title`、`count`），以及统一的 `retrieved_at`（UTC，ISO 8601）和 `tool_version`。引用时请保留页面 URL、检索日期和原站标题。

`doctor` 只做可达性体检，`iranica-index` 只维护本地索引，二者不接受通用的 `--format`/`--out` 选项。

## 让 DSH 使用这个 skill

这是一个 CLI + SKILL，不是插件包。把 `SKILL.md` 放进 DSH 的 skills 目录，并让环境变量指向仓库路径：

```powershell
$target = Join-Path $env:USERPROFILE '.dsh\skills\dsh-multilingual-sources'
New-Item -ItemType Directory -Force $target | Out-Null
Copy-Item .\SKILL.md (Join-Path $target 'SKILL.md') -Force

[Environment]::SetEnvironmentVariable('DSH_MULTILINGUAL_SOURCES_ROOT', (Get-Location).Path, 'User')
```

如果你的 DSH profile 使用不同的 skills 目录，请按实际位置放置。之后让 agent 阅读该 skill；`SKILL.md` 中的 `$root` 会优先读取 `DSH_MULTILINGUAL_SOURCES_ROOT`，没有设置时使用当前目录。脚本本身只用相对自身的路径定位缓存，不依赖任何用户名或固定盘符。
会话开始时，它的 SKILL 会被注入 agent 的上下文，消耗一定的 tokens。故建议在不需要该工具时，将 `SKILL.md` 的文件名改掉（如改成  `SKILL.md.disabled` ）。也可以通过 `@linxin666/dsh-client-ui-skill-explorer`、`dsh-skill-mcp-panel` 等插件开关此类 SKILL。

## 缓存与可移植性

- 唯一随仓库提供的数据文件是 `data/iranica_slugs.txt`，来自 Iranica 公开 sitemap 的 slug 索引，供 `iranica-search` 离线检索。它可以用 `python dsh_multilingual_sources.py iranica-index --refresh` 重建。
- TOL、Sahapedia 的 sitemap 在首次使用时自动下载到 `data/`，这些运行期缓存已写入 `.gitignore`，不会进入仓库。
- 可以用 `DSH_MULTILINGUAL_SOURCES_CACHE` 覆盖缓存目录；旧环境变量 `DSH_SOURCES_CACHE` 仍被兼容读取。
- 仓库不附带抓取到的文章全文、探测 HTML 或用户私有路径。发布后的仓库只保留代码、说明、索引种子和测试。

## 使用准则

1. **先体检，再承诺来源。** 先跑 `doctor`；如果用户要的是 Britannica 或日本、韩国、法国的本土百科，先说明本工具能否访问以及替代来源。
2. **引用工具实际返回的内容。** 不要凭记忆补写正文；使用 `--format json` 保存 `url`、`retrieved_at` 和标题。
3. **不要静默替换来源。** 用户要 Britannica 而它被拦截时，直接说明，并列出实际使用的替代来源。
4. **尊重站点和版权。** Iranica 的 `robots.txt` 对批量访问有较大的 Crawl-Delay；默认的 `--delay` 是为手动查询设置的折中值，批量抓取请调高。只抓取需要的公开页面，不要镜像整站，不要把抓到的受版权保护正文再次分发。工具本身不提供绕过付费墙或登录墙的能力。
5. **保留转写。** Iranica 的罗马化（ḵ、ḡ、ā、š、ʿ）是数据的一部分，不要当作错字去掉；可以并列现代拼写。
6. **坐标要说明语境。** Wikidata 给的是现代站点坐标；用于历史地图时，它是一个锚点，不是对某一时期地理的断言。

## 已知坑

- `curl_cffi` 缺失时退回 `requests`，Iranica 等来源可能全线失败。依赖装好后优先确认 `doctor` 里 Wikipedia、Wikidata、Iranica 是否可达。
- TOL 的传记正文不在条目静态 HTML 中，而是页面再请求的 essay 片段。同一 IP 连续请求会触发 Cloudflare 冷却：遇到 403 时退避，批量抓取建议把 `--delay` 调到 8–10，不要并发。随机人物只有题录、没有传记是数据覆盖问题，不是抓取失败。
- BDRC 的旧 `api.bdrc.io` 端点已废弃；脚本使用 `purl.bdrc.io`。`bdrc-search` 只依赖可用的 `BLMP` 模板。
- SEADL 的 Turnstile 是间歇性的：同一 URL 隔几秒重试可能通过。连续失败时让用户在浏览器中打开，或接受“当前取不到”，不要反复撞击。
- NAI 的条目页有题录，但扫描件由 JS 加载；本工具只交付题录和引用，不下载扫描件。
- Pleiades 的 HTML 页面受 Anubis 保护；单条在线 JSON 可用。本仓库不附带离线全量数据；需要批量离线数据时，请按 Pleiades 官方发布的 dumps 另行下载。
- Runivers 的正文容器在站点模板的 nav 中，通用去噪会误删正文；脚本特意不对 Runivers 做整页去噪，修改代码时不要“顺手修复”。
- Windows 下脚本会把 stdout/stderr 切到 UTF-8，避免 ḵ、ā、Β 等字符触发 GBK 编码错误。
- PowerShell 中 stderr 会以错误对象形式出现，重定向后 `$LASTEXITCODE` 可能不直观；判断成功与否请以退出码和实际输出为准。

## 开发与测试

不需要联网的测试覆盖命令行帮助、常用参数、转写折叠、sitemap 解析和 JSON 出处字段：

```powershell
python -m compileall -q dsh_multilingual_sources.py
python -m unittest discover -s tests -v
```

添加新来源时，请同时更新 `README.md` 的来源表和 `SKILL.md` 的边界说明，并补充至少一个离线测试。遇到站点改版时，先更新 `doctor` 的预期，再修改解析器。

## 许可

代码和本仓库原创文档采用 [MIT License](./LICENSE)。第三方站点、数据库和文章各自保留其版权与使用条款；工具只提供访问与解析，不改变这些内容的权利归属。`data/iranica_slugs.txt` 是从公开 sitemap 得到的 slug 索引，站点内容的版权仍属于原站；抓取结果不随仓库分发。
