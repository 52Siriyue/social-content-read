# 更新日志

本文件记录各版本的能力变化与**修复日志**（含根因、验证方式与经验）。

---

## v2.3 — 2026-12-31

### 更名：douyin-video-read 改为 social-content-read

- GitHub 仓库名、本地技能目录、`SKILL.md` 的 `name`、`README.md` 标题与 clone 路径统一改为 `social-content-read`，突出社交平台内容读取的定位，与新覆盖的七平台能力对齐。中文名定为“社交平台内容读取”，“平台”二字不省略，与覆盖的七个平台对应。
- 新仓库地址：https://github.com/52Siriyue/social-content-read
- 旧地址会 301 重定向到新地址。已经 clone 过的本地仓库执行一次 `git remote set-url origin https://github.com/52Siriyue/social-content-read.git` 即可。
- 脚本入口、CLI 参数、输出格式均无变化；`read_douyin.py` 旧入口继续保留。

---

## v2.2 — 2026-12-31

### 新增：自动翻译（外文内容默认译成简体中文）

- 新增 `scripts/translate.py`，三个免密钥引擎自动降级：
  - **Google**：`clients5.google.com/translate_a/t`（`client=dict-chrome-ex`），批量快，实测 50 条 0.8 秒，国内需代理
  - **Bing**：`cn.bing.com/translator` 取令牌后调 `ttranslatev3`，国内可直连，保留换行（实测 12 行进 12 行出）
  - **MyMemory**：`api.mymemory.translated.net`，直连兜底，匿名额度小
- 有代理时顺序 Google → Bing → MyMemory；无代理时 Bing → MyMemory。
- **字段级翻译**：标题 / 正文 / 官方总述 / 引用推文 / 章节名与要点 / 字幕 / 评论逐个判断语种，已是目标语言的字段原样保留，纯音乐符号这类没有文字的片段不送翻译。
- **多行重组**：所有字段按行拆开、成批送译、按原行数与空行位置还原；引擎返回行数不符时自动折半重试或退回逐行，避免译文错位。
- 原文一律不覆盖：译文写入 `data["translation"]`，Markdown 里译文在前，原文以 `> 原文：` 附后。
- `read_content.py` 新增参数：`--no-translate`、`--translate`（强制）、`--to LANG`（默认 zh-CN，可 en / ja / ko 等）、`--translated-only`（不显示原文）。翻译失败只在 stderr 告警，不阻断原文输出。
- `translate.py` 可单独使用：`python translate.py "text"`，`--to en`，`-` 从标准输入读。

### 实测（2026-12-31）

| 场景 | 结果 |
| --- | --- |
| YouTube dQw4w9WgXcQ（代理 3067） | Google 引擎；标题 / 简介 / 60 段字幕全部译出，60 条原文逐条对照 |
| YouTube aircAruvnKk（代理，中文 CC 字幕） | 标题与 12 个章节译出；290 段中文字幕未被重复翻译，仅 1 条纯英文片段被译 |
| X DimaZeniuk/status/2082189529637659082（直连） | Bing 引擎；标题与正文译出，互动数据保留 |
| TikTok @scout2015（代理 3067） | Google 引擎；标题 / 描述译出，标签保留原样 |
| 小红书中文视频 | 语种判定 zh，不触发翻译，输出与之前一致 |
| 抖音中文视频（回归） | 不触发翻译，20 行结构与内容不变 |
| 中文译英文 `--to en` | 小红书标题与简介译成英文，Bing 引擎 |
| 所有引擎不可用（死代理） | 抛出明确错误并列出各引擎失败原因 |

### 未实测 / 已知限制

- MyMemory 只验证了接口可达与降级顺序，未在正式链路单独跑通（匿名日额度小，仅作最后兜底）
- 机器翻译对专有名词、梗、歌词存在误译，关键信息请对照原文

---

## v2.1 — 2026-12-31

### 新增：TikTok 支持（第七个平台）

- `scripts/platforms.py`：新增 `tiktok` 平台识别，覆盖 `/@用户/video/<id>`、`/@用户/photo/<id>`、`m.tiktok.com/v/<id>.html`，以及短链 `vm.tiktok.com`、`vt.tiktok.com`、`www.tiktok.com/t/xxx`（短链标记 `content_type=short`，留到抓取阶段带代理解析）。
- `scripts/fetch_meta.py`：新增 `_fetch_tiktok`，用 yt-dlp 取元信息、作者昵称与 @handle、发布、播放 / 点赞 / 评论 / 分享、描述，话题标签从描述里用 `#(\w+)` 抽取；短链先带代理跟随重定向拿到作品 ID 再抓取。
- `scripts/sample_video.py`：新增 `download_via_ytdlp` 与 `download_and_sample_ytdlp`。
- `scripts/capture_frames.py`：`OFFLINE_PLATFORMS` 加入 `tiktok`，`capture_offline` 对 TikTok 改走 yt-dlp 下载后再抽帧。

### 关键实测结论

- TikTok 的视频 CDN（`v16-webapp-prime.us.tiktok.com/video/tos/...`）对 requests 请求全部返回 **403**，即使带上从 yt-dlp 拿到的格式直链、UA 与 Referer 也一样；但 **yt-dlp 自己下载正常**。所以 TikTok 的 L2 不能复用旧的“requests 下直链”做法，必须由 yt-dlp 下载。
- 第三方接口 `tikwm.com/api/?url=...` 能返回结构化数据和可下载的播放地址，但属于非官方服务，不作主路径。
- 页面内嵌 `__UNIVERSAL_DATA_FOR_REHYDRATION__` 的 `webapp.video-detail.itemInfo.itemStruct` 也有完整元信息与播放地址，同样因为 CDN 403 用不上，仅作备选参考。

### 验证（真实链接，代理 127.0.0.1:3067）

| 阶段 | 结果 |
| --- | --- |
| L1 读取 | 拿到 @scout2015（Scout, Suki & Stella）、发布 2019-07-27 21:32、播放 161900 / 点赞 35600 / 评论 5830 / 分享 2308、描述与 3 个标签，耗时约 3.5 秒 |
| L2 抽帧 | `capture_frames.py` 自动走 offline：yt-dlp 下载 1.5MB、720x1280、时长 10 秒，抽 4 帧通过 |
| 无代理 | 连接被重置，输出明确报错并提示传 `--proxy` |

### 未实测项

- TikTok 图文作品（`/photo/<id>`）的读取
- TikTok 短链实际跳转（本机没有可用样本，只验证了识别与解析入口）

---

## v2.0 — 2026-12-31

### 新增：从小红书 / 哔哩哔哩 / 快手 / X / YouTube 读取内容

此前只支持抖音。本次把 skill 扩展成六平台通用，新入口 `scripts/read_content.py`。

| 平台 | L1 实现 | L2 取帧通道 |
| --- | --- | --- |
| 小红书 | 笔记页 `window.__INITIAL_STATE__`（需清洗 JS 字面量） | offline：视频直链 + ffmpeg |
| 哔哩哔哩 | `x/web-interface/view` + `x/player/v2` 字幕 | page：浏览器 canvas |
| 快手 | 移动分享页 `v.m.chenzhongtech.com/fw/photo/<id>` 的 `window.INIT_STATE` | offline：mainMvUrls 直链 + ffmpeg |
| X | `api.fxtwitter.com`，回退 `api.vxtwitter.com` | offline：media.videos 直链 |
| YouTube | `yt-dlp` 元信息 / 章节 / 字幕，失败降级 `noembed` | page（需代理） |

#### 新文件

- `scripts/platforms.py`：链接识别与规范化（短链、分享文本、裸 BV 号）
- `scripts/fetch_meta.py`：六个平台适配器、统一数据结构、Markdown 渲染、图片保存
- `scripts/read_content.py`：统一 CLI（`--json` / `--proxy` / `--save-images`）
- `scripts/sample_video.py`：offline 通道（下载直链 + ffmpeg 逐帧抽取 + 时长 / 分辨率探测）

#### 改动

- `capture_frames.py`：`resolve_target` 改用 `platforms.detect`，新增 `offline` 通道，新增 `--proxy`，浏览器代理策略按需切换
- `ocr_subtitles.py`：裁剪区按画面比例自动判断（横屏 0.22 / 0.24，竖屏 0.28 / 0.35），解决竖屏短视频字幕落在 65%-80% 高度被漏裁的问题
- 抖音原有 `read_douyin.py` / `capture_note_images.py` 接口保持不变，`read_content.py` 通过子进程复用

### 设计取舍：为什么不用现成项目

- `cv-cat/catbus`（MIT，约 750 星）覆盖平台最全，但实测 `bilibili item get` 直接报 `AUTH_REQUIRED`，重度依赖各平台登录态。借鉴了它统一命令与统一 JSON 字段的思路，没有引入依赖
- `NanmiCoder/MediaCrawler` 已被作者删除全部代码
- `f2` / `OpenMediaCrawl` / `smart-agent` 偏批量下载与采集，不是单链接内容读取

### 验证（真实链接）

| 平台 | 结果 |
| --- | --- |
| 抖音（回归） | L1 读出官方章节要点，`capture_frames.py` 页面取帧 284.887 秒 / 1920x1080 正常 |
| 哔哩哔哩 BV1Yw22znEgh | L1 约 1 秒拿到标题、作者、240 万播放、简介。页面取帧 321 秒 / 640x360 |
| 小红书视频 69cf1a04... | L1 拿到标题 / 作者 / 8 万赞 / 标签 / 视频直链。offline 下载 80.4MB 得 4 帧，OCR 识别出字幕 |
| 小红书图文 69d7499c... | L1 拿到正文与 9 张图，`--save-images` 落盘 9 张 PNG |
| 快手 3xk9dqimnd9fmve | L1 文案 / 作者 / 播放 99 万。offline 下载 11.7MB 得 10 帧，OCR 去重后 3 条 |
| X jack/status/20 | fxtwitter 拿到正文与互动数据，`/status/<id>` 不带用户名也可用 |
| YouTube（无代理） | yt-dlp 报 SSL EOF，自动降级 noembed 拿到标题 / 作者 / 封面 |
| YouTube（代理 3067） | yt-dlp 拿到元信息、12 个章节、zh-CN 人工字幕 290 段；页面取帧 3 帧 1280x720 |
| X 视频推文（代理 3067） | fxtwitter 拿到正文 / 作者 / 五项互动 / 视频直链 1072x1080 39.66 秒；offline 下载 20.8MB 抽 5 帧 |

### 已补测项（2026-12-31 打开代理后）

- YouTube 的 yt-dlp 完整路径与字幕轨解析：已联网实测通过（dQw4w9WgXcQ 英文字幕 60 段、aircAruvnKk 中文字幕 290 段 + 12 章节）
- X 带视频的推文：已用真实样本实测通过（media.videos 解析、直链下载、抽帧）

### 未实测项（如实记录）

- 快手图集（非视频）的字段结构未实测
- 抖音图文流程本次没有新鲜样本可回归：两个旧图文链接的 `/note/` 直链均被重定向到 `/jingxuan?modal_id=<别的作品>`，身份校验按预期拦下并报错退出，未读到错误内容。是作品已删还是抖音改了未登录访问策略，待新链接复核

### 经验

1. 网页内嵌的 `window.__INITIAL_STATE__` 往往是 JS 对象字面量，不是合法 JSON，`new Set()` 与 `undefined` 要先清洗
2. 快手桌面详情页在 headless 下不给可播放的 `<video>`，移动分享页的 SSR 数据反而稳定
3. fxtwitter 的 `/status/<id>` 路径不带用户名也能查推文，省去解析用户名的麻烦

---

## v1.1 — 2026-09-15

### 新增：支持图文作品（`/note/`）

此前只支持视频（`/video/`）。本次补齐图文，并在过程中修掉一个高危的静默错误。

---

#### 🔴 P0 · 图文作品会被静默读成别人的内容

**现象**
用图文作品的链接调用 `read_douyin.py`，返回的是**另一个作者**的完整文案。
实测：分享的是懂AI的小米的联想 AI Agent 开发一面，
脚本读出的却是《8种核心电影镜头语言》—— 作者、标题、正文全是别人的。

**根因**
路径被硬编码成 `/video/`：

```python
video_url = f"https://www.douyin.com/video/{video_id}"   # ← 对图文作品是不存在的页面
```

图文作品的 URL 是 `/note/{id}`。访问一个不存在的视频页时，抖音**不返回错误**，
而是回落到推荐流，于是 `document.body.innerText` 里装的都是推荐内容。

**为什么这个 bug 危险**
ID 解析正确、页面正常渲染、退出码 0、没有任何告警 ——
ID 对、内容错，属于不主动核对就永远发现不了的错法。

**修复**

- `extract_video_id()` 同时识别 `/video/` 与 `/note/`，返回 `(id, kind)`
- `grab_page_text()` 按 `kind` 拼接对应路径
- **新增身份校验**：导航后 `page.url` 必须包含目标 ID，否则 `exit(2)` 并说明可能原因

---

#### 🟠 P1 · 修完路径后，图文的标题仍然是错的

**现象**
路径修对了，但标题依旧显示成别人的作品名。

**根因**
`parse()` 解析的是页面文本，而**图文页的 `innerText` 只有导航和页脚**
（实测 2888 字符几乎全是备案号、用户协议），于是 parse 误抓推荐流文本。
**身份校验拦不住这个 —— ID 确实是对的。**

**修复**
`kind == "note"` 时改用页面权威元信息覆盖输出：

- `<title>` → 标题
- `meta[name="description"]` → 作者 / 发布时间 / 点赞数
- 同时在 stderr 明确提示：正文在轮播图片里，本脚本拿不到，请用 `capture_note_images.py`

---

#### 🟠 P1 · 登录遮挡层导致正文不可见

**现象**
桌面端图文页会弹“登录后免费畅享”模态框遮住内容，而**按坐标点击关闭实测经常失效**
（截图里模态框仍在）。

**修复**
改为：按文案定位最内层文本节点 → 沿 DOM 向上找 `position: fixed` 的祖先 → `display: none`。
比点坐标可靠，且不会误伤正文。
判定标准：移除后 `innerText` 里应出现标题关键词。

---

#### ✨ 新增 `scripts/capture_note_images.py`

图文作品专用取图脚本：

- 轮播图抓取，**同时覆盖 `background-image` 承载的图片**（抖音图片浏览器会用它）
- **双重去重**：URL 去重 + 内容 MD5 去重
  （同一张图会出现模糊背景 + 原图两份，实测 4 个引用去重成 2 张）
- 统一转 PNG（抖音图片实际是 WebP，扩展名不可信）
- 产出 `images/`、`images.json`、`page.png`、`manifest.md`

---

### 验证

**三条路径全量回归**（真实链接，非 mock）：

| 路径 | 结果 |
| --- | --- |
| 图文读取 | ✅ 标题“联想AI Agent开发一面”· 作者“懂AI的小米”· 发布 2026-09-07 · 点赞 946 |
| 视频读取（回归） | ✅ 原有的《大厂AI Agent面试题》标题 / 数据 / 章节要点全部正常 |
| 图文取图 | ✅ 2 张 1179×2429 轮播图，遮挡层移除 1 个节点 |

> 第二条是关键：本次改动了 `extract_video_id` 和 `grab_page_text` 两个**公共函数**，
> 必须确认没把原有的视频路径改坏。**验证方法是实跑原文那个视频链接**，
> 而不是只看新功能是否工作。

### 经验

1. **改了路径解析 ≠ 改好了。**
   能打开正确页面和能拿到正确内容，是两件事。
   新增一种 kind 分支时，**它输出的每个字段都要单独核对来源**。
2. **改了公共函数，必须跑原有路径的回归。**

---

## v1.0 — 2026-09-12

首个版本：L1 摘要 + L2 逐帧字幕讲稿。

- **L1**：读 `document.body.innerText`，取抖音官方 AI 生成的章节要点
  （比下载视频做 ASR 快得多）
- **L2**：不下载视频，让浏览器播放后用 `canvas.drawImage(video)` 按时间轴取帧，
  绕开播放器的预加载污染
- OCR 后端三选一：Windows 内置 OCR（winrt）/ tesseract / `--backend none`
  （把裁好的字幕图交给多模态 Agent 自己读）
- 实测：4:45 视频 190 帧 → 143 条字幕。3:25 视频 137 帧 → 95 条字幕
