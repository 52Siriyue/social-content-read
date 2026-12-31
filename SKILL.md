---
name: social-content-read
description: 读取短视频与图文作品的内容——标题、作者、互动数据、正文简介、官方章节要点，以及逐句口播讲稿（平台自带 CC 字幕，或画面硬字幕 OCR），外文内容自动翻译成中文。支持抖音、小红书、哔哩哔哩、快手、X（Twitter）、YouTube、TikTok。用户分享其中任一平台的链接或分享口令，希望了解作品讲了什么、提取文案、拿到文字稿、翻译成中文时使用。触发词：抖音链接、抖音视频、小红书笔记、B站视频、哔哩哔哩、快手视频、推特、X 推文、YouTube、油管、TikTok、抖音国际版、这个视频讲了什么、提取视频文案、视频转文字、视频字幕、看看这个视频、视频内容、翻译、自动翻译、译成中文、翻译字幕。
agent_created: true
---

# 社交平台内容读取（抖音 / 小红书 / 哔哩哔哩 / 快手 / X / YouTube / TikTok）

分三级能力，按需选择：

| 级别 | 能拿到 | 耗时 | 用什么 |
| --- | --- | --- | --- |
| **L1 摘要** | 标题、作者、发布时间、互动数据、正文 / 简介、标签、评论摘录；抖音额外有官方 AI 章节要点；B 站 / YouTube 有 CC 字幕时直接附字幕稿；**外文内容自动译成中文并保留原文对照** | 抖音 15-30 秒；其余 1-10 秒 | `scripts/read_content.py` |
| **L2 视频** | 画面关键帧 + 逐句口播讲稿（画面硬字幕 OCR，带时间戳） | 10 秒到 5 分钟 | `scripts/capture_frames.py` + `scripts/ocr_subtitles.py` |
| **L2 图文** | 轮播 / 笔记图片（去重、按序命名）+ 标题 / 作者 / 互动数 | 抖音约 1 分钟；小红书等几秒 | 抖音 `capture_note_images.py`；其余 `read_content.py --save-images <目录>` |

> 先用 L1。多数情况下 L1 就够了：B 站 / YouTube 有字幕会直接给全文；抖音有官方章节要点；小红书、快手、X 的正文本身就是内容。只有平台不给字幕、又需要逐句原文时，才上 L2。

## 平台速查

| 平台 | L1 数据来源（免登录） | L2 取帧通道 |
| --- | --- | --- |
| 抖音 | 浏览器渲染页面文本（含官方 AI 章节要点） | `page`：浏览器 canvas 取帧 |
| 小红书 | 笔记页 `window.__INITIAL_STATE__`：标题、正文、标签、互动、评论、图片列表、视频流 | `offline`：视频直链下载 + ffmpeg 抽帧 |
| 哔哩哔哩 | 官方接口 `x/web-interface/view` + `x/player/v2` 字幕 | `page`：浏览器 canvas 取帧 |
| 快手 | 移动分享页 `window.INIT_STATE`：文案、作者、互动、视频直链 | `offline`：视频直链下载 + ffmpeg 抽帧 |
| X | `api.fxtwitter.com`（失败回退 `api.vxtwitter.com`）：正文、作者、互动、图片、视频直链 | `offline`：视频直链下载（CDN 需可访问） |
| YouTube | `yt-dlp`：元信息 + 人工 / 自动字幕 + 章节；不通时降级 `noembed`，只拿到标题 / 作者 / 封面 | 建议直接用字幕；没有字幕时 `page`（需代理） |
| TikTok | `yt-dlp`：元信息、作者昵称与 `@handle`、播放 / 点赞 / 评论 / 分享、作品描述与话题标签 | `offline`：yt-dlp 下载视频 + ffmpeg 抽帧（CDN 拒绝普通请求） |

**代理**：抖音、小红书、哔哩哔哩、快手直连，脚本默认不走代理。YouTube 与 TikTok 必须代理（`--proxy http://127.0.0.1:7890` 或环境变量 `HTTPS_PROXY`）；X 的文字通过镜像直连即可，推文视频直链在 `video.twimg.com`，国内要代理。

**翻译引擎**：有代理时按 Google → Bing → MyMemory 降级，无代理时 Bing（`cn.bing.com`，国内直连）→ MyMemory。都不需要 API Key。

## 自动翻译（默认开启）

外文内容（YouTube / TikTok / X，或任何平台的英文、日文等字段）在 L1 读取时自动译成简体中文，原本就是中文的内容不触发，输出和以前完全一样。

- **字段级判断**：标题、正文、官方总述、引用推文、章节名与要点、字幕逐条、评论逐条各自判断语种；已是目标语言的字段不动，纯音乐符号这类没有文字的片段跳过，所以“英文标题 + 中文字幕”的视频只会翻标题。
- **原文保留**：JSON 里原文字段不动，译文放在 `translation` 对象（含 `target / engine / detected`）；Markdown 里译文在前，原文用 `> 原文：` 附后，`--translated-only` 可只显示译文。
- **换目标语言**：`--to en` / `--to ja` / `--to ko` 等，中文内容也能译成外文。
- **开关**：`--no-translate` 关闭；`--translate` 强制翻译（内容已是目标语言也翻）。
- **单独用**：`python "$SK/translate.py" "Hello world"`，或 `echo "..." | python "$SK/translate.py" -`，`--to` 改方向，`--engine google|bing|mymemory` 指定引擎。
- 翻译失败只在 stderr 打 `[warn]`，不影响原文输出；所有引擎都失败时才报错。

## 先判断作品形态

| 形态 | 识别方式 | 内容在哪 | 怎么做 |
| --- | --- | --- | --- |
| 视频 | 抖音 `/video/`，小红书 `type=video`，B 站、快手、YouTube 基本都是视频 | 画面字幕 + 口播 | L1 优先，需要逐句再 L2 |
| 图文 | 抖音 `/note/` 或分享文本里有图文作品四个字；小红书 `type=note`；快手图集 | **轮播图片里** | 必须取图，L1 拿不到正文 |
| 推文 | x.com / twitter.com 链接 | 文字正文（可能附视频） | `read_content.py` 直接出 |

抖音图文最容易搞错：`/video/{id}` 对图文作品是不存在的页面，抖音不报错，而是回落到推荐流，结果是 **ID 对、内容是别人的作品**。脚本已做分流与身份校验，详见下方抖音专属的坑。

## 环境准备

```bash
pip install playwright requests Pillow yt-dlp
# 浏览器优先复用系统已装的 Edge / Chrome，不必执行 playwright install chromium
```

- **ffmpeg**：小红书 / 快手 / X / TikTok 的 `offline` 抽帧要用，装在 PATH 里，或用环境变量 `FFMPEG_BIN` 指定路径。
- **OCR 后端**三选一（`ocr_subtitles.py` 的 `auto` 会按 winrt → tesseract → none 自动挑）：

```bash
# A. Windows 内置 OCR（推荐：离线、免费、中文好）
pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization \
    winrt-Windows.Graphics.Imaging winrt-Windows.Storage \
    winrt-Windows.Storage.Streams winrt-Windows.Foundation \
    winrt-Windows.Foundation.Collections
# 另需系统中文 OCR 语言包：设置 → 时间和语言 → 语言 → 中文(简体) → 语言选项 → 光学字符识别

# B. 跨平台
#   macOS:  brew install tesseract tesseract-lang
#   Ubuntu: sudo apt install tesseract-ocr tesseract-ocr-chi-sim
pip install pytesseract   # 可选，装了会自动优先走 Python 接口

# C. 都不装：用 --backend none，把裁好的字幕图交给具备视觉能力的 agent 自己读
```

**用装了依赖的那个解释器**。依赖装在虚拟环境里时，把 `python` 换成该环境的解释器路径，或先激活环境。

## 使用方式

本 skill 放在用户级 skills 目录里，任何项目、任何任务都能直接调用。

```bash
SK=<本 skill 的绝对路径>/scripts

# ① L1：所有平台统一入口（Markdown 或 JSON；外文默认自动译成中文）
python "$SK/read_content.py" "<分享链接或分享文本>"
python "$SK/read_content.py" "<链接>" --json
python "$SK/read_content.py" "<小红书图文链接>" --save-images "<输出目录>"   # 顺便存图
python "$SK/read_content.py" "<YouTube 链接>" --proxy http://127.0.0.1:7890
python "$SK/read_content.py" "<链接>" --to en              # 译成英文（默认 zh-CN）
python "$SK/read_content.py" "<链接>" --no-translate       # 不翻译
python "$SK/read_content.py" "<链接>" --translated-only    # 只看译文

# ①.5 单独翻译一段文字或 stdin
python "$SK/translate.py" "Hello world, this is a test."

# ② L2 视频：取帧（自动选通道：抖音 / B 站 page，小红书 / 快手 / X offline）
python "$SK/capture_frames.py" "<链接>" --out "<输出目录>" --interval 1.5

# ③ L2 视频：裁字幕区 + OCR + 生成讲稿
python "$SK/ocr_subtitles.py" --dir "<输出目录>"
python "$SK/ocr_subtitles.py" --dir "<输出目录>" --backend none   # 只出图给视觉 agent 读

# ④ 抖音图文专用（其余平台用 read_content.py --save-images）
python "$SK/capture_note_images.py" "<抖音链接>" --out "<输出目录>"
```

兼容旧用法：`read_douyin.py` 保留原接口，可单独用于抖音 L1。

L2 输出目录内容：`frames/*.jpg`（关键帧）、`frames.json`（时间轴、时长、通道）、`subtitles/*.jpg`（裁好的字幕条）、`ocr_raw.txt`、`transcript.md`、`transcript.json`、`manifest.md`（`--backend none` 时的读图清单）；`--save-images` 输出 `images/*.png`、`images.json`、`manifest.md`。

采样间隔建议 1.5 秒（字幕约 2-3 秒换一次，1.5 秒能保证每条至少被采到一次）。长视频可放宽到 2-3 秒。

## 关键实现要点（改脚本前必读）

架构：`platforms.py`（链接识别）→ `fetch_meta.py`（各平台 L1 适配 + 渲染 + 存图）→ `read_content.py`（CLI）；L2 是 `capture_frames.py` + `sample_video.py` + `ocr_subtitles.py`。

1. **链接识别统一走 `platforms.detect()`**：输入可以是分享文本（带口令文字），会抽取第一个 URL 并跟随短链（v.douyin.com、xhslink.com、b23.tv、v.kuaishou.com、t.co、youtu.be）。
2. **身份校验**是硬要求：抖音校验页面 URL 含目标 ID；小红书校验 `noteId`；快手校验页面含目标 ID 字符串。凡是新增抓取逻辑都要带上，不能只信页面打开了。
3. **取帧分两个通道**，由 `capture_frames.resolve_target()` 决定：`page` 用浏览器 `canvas.drawImage(video)`；`offline` 先拿视频直链，下载后用 ffmpeg 逐帧抽。两者产出格式完全一致。
4. **抖音必须处理登录弹窗**：`Escape` + 点关闭按钮 + 坐标点击（1600x900 下约 `x=763, y=167`），反复几轮直到 `<video>` 出现。
5. **`wait_until` 只用 `domcontentloaded`**：抖音页面永不 idle，用 `networkidle` 会一直等到超时。
6. **`page.goto` 用 try/except 包住**：超时不致命，等 3-5 秒页面通常已渲染完，继续读文本 / 取帧即可。
7. **用视频时长校验是否拿到了正确视频**：`video.duration` 应与页面显示时长一致（抖音那例 284.887s ≈ 4:45）。
8. **浏览器默认 `--no-proxy-server`**，传 `--proxy` 才改为 `--proxy-server`；`requests` / `yt-dlp` 同理。
9. **OCR 需要 BGRA8 格式**，必须显式转换，否则抛异常。
10. **竖屏自动裁剪**：`ocr_subtitles.py` 按首帧比例自动选裁剪区，横屏 top 0.22 / bottom 0.24，竖屏 top 0.28 / bottom 0.35。仍可用 `--top` / `--bottom` 手动覆盖。
11. **自动翻译在 `translate.py`，只新增译文、不改原字段**：`translate_data()` 按字段收集要翻的文本（`guess_lang()` 粗判语种，已是目标语言就跳过），交给 `Translator.translate_docs()`。多行文本按行拆开成批送译，再按原行数与空行位置拼回；Bing 返回行数不符会折半重试，仍不符才逐行；某引擎任一批失败就整套降级下一家，不能错位硬拼。引擎细节：Bing 必须走 `cn.bing.com`（`www.bing.com` 会 302 且 POST 跟随拿不到 body），且令牌来自翻译页的 `IG` / `data-iid` / `params_AbusePreventionHelper`；Google `clients5` 只支持 GET，长行要切到 500 字以内避免 URL 过长。新增平台只要沿用统一字段，翻译层不用动。

## 各平台要点与坑（都来自实测）

### 抖音

- 图文页面正文不在 `innerText` 里（只有导航和页脚），标题用 `<title>` 与 `meta[name=description]` 覆盖；取图用 `capture_note_images.py`。
- 2026-12-31 复测：两个旧图文 ID 的 `/note/<id>` 直链都会跳到 `/jingxuan?modal_id=<另一个作品的 id>`，被身份校验拦下（没有把别人的内容返回给用户）。可能是作品已删除，也可能是未登录访问图文页的新回退策略，本次没有拿到新鲜图文链接复核。遇到这种报错先换新链接再判断是不是脚本问题。
- 登录遮挡层的关闭坐标点击经常失效，可靠做法是沿 DOM 向上找 `position: fixed` 的祖先节点并 `display: none`（见 `capture_note_images.py` 的 `KILL_OVERLAY_JS`）。
- 别用 yt-dlp 下抖音：提取器依赖 `a_bogus` 签名，加任何 cookie 都报 `Fresh cookies are needed`。
- 别解析 iesdouyin 分享页：`window._ROUTER_DATA` 里已没有 `videoInfoRes`。
- 别靠捕获 `.mp4` 下载：播放器预加载的是推荐流其他视频，下到的很可能是别人的视频。

### 小红书

- 页面里 `window.__INITIAL_STATE__` 装着笔记详情（`note.noteDetailMap`），但有 `new Set(...)` / `undefined` 这类 JS 字面量，要先清洗再 `json.loads`。
- 一律保留原链接里的 `xsec_token` 去请求。2026-12-31 实测去掉 token 的 `/explore/<id>` 也能出内容，但带 token 更稳。
- `comments` 在状态里是分页对象（`list` 字段才是评论数组），不是列表。
- 视频笔记的 `video.media.stream` 有 h264 / h265 / av1 多档，`masterUrl` 可直连下载；取帧默认选最小分辨率那档省流量。
- 图文笔记的正文在 `desc`，图片在 `imageList[].urlDefault`，下载时带 `Referer: https://www.xiaohongshu.com/`。
- 互动数字段是字符串（例如 8.2万），解析用 `_count()`。

### 哔哩哔哩

- `api.bilibili.com/x/web-interface/view?bvid=BV...` 免登录给标题、简介、作者、互动、分 P、时长；`x/player/v2` 给字幕列表。
- `subtitle_url` 以 `//` 开头，要补 `https:`；字幕正文在返回 JSON 的 `body[]`（from / to / content）。
- **AI 视频总结和 AI 字幕需要登录**：`view/conclusion/get` 未登录返回 `-101 账号未登录`，不带签名返回 `-403`。不要在这上面浪费时间。
- 页面取帧在 headless 下默认播放档只有 640x360，够做字幕 OCR；想要高清需登录账号切画质。
- 多 P 视频用链接里的 `?p=N` 选择，脚本会带上分 P 标题。

### 快手

- 桌面详情页在 headless 下会提示浏览器版本过低、拿不到可播的 `<video>`；**用移动分享页** `v.m.chenzhongtech.com/fw/photo/<id>`，它的 `window.INIT_STATE` 是明文 JSON（`mainMvUrls` 视频直链、`caption` 文案、`userName`、`likeCount` 等）。
- `window.INIT_STATE` 最外层有一些混淆过的键名（整体字符偏移），不要去解析它们；作品对象里的字段名是明文的，直接广度优先找带 `caption` 且带 `mainMvUrls` 的对象即可。
- 短链 `v.kuaishou.com/xxx` 要用手机 UA 跟随跳转；`kuaishou.com/short-video/<id>` 的 id 也是这个 `3x...` 短 ID。
- 风控时会返回纯 JSON（`result: 2`）或验证码页，脚本会报错退出。

### X（Twitter）

- x.com 本身国内不可直连，且匿名访问受登录墙限制；**用公开镜像**：`https://api.fxtwitter.com/status/<id>`（没有用户名也能用）、`https://api.fxtwitter.com/<用户名>/status/<id>`；失败回退 `https://api.vxtwitter.com/<用户名或 i>/status/<id>`。
- fxtwitter 字段：`tweet.text / likes / retweets / replies / bookmarks / views / created_timestamp`，媒体在 `tweet.media.photos[]` 与 `tweet.media.videos[]`，引用推文在 `tweet.quote`。
- 推文视频直链 `video.twimg.com/...mp4`，国内要代理才能下载；`offline` 抽帧会先确认拿到直链再下载。
- 已联网实测（2026-12-31）：`DimaZeniuk/status/2082189529637659082` 拿到正文、点赞 8013 / 转发 985 / 回复 353 / 收藏 1092 / 观看 174 万，视频直链 1072x1080、39.66 秒、20.8MB，`--proxy` 下抽 5 帧通过。不带 `--proxy` 时文字部分直连镜像仍可用，但视频下载会失败。

### YouTube

- 事实标准是 yt-dlp：`skip_download=True` 即可拿到元信息、`chapters`、`subtitles`（人工）与 `automatic_captions`（自动）。
- 字幕选轨：人工优先于自动；语言按 `zh-Hans, zh-CN, zh, zh-Hant, zh-TW, en, en-US, en-GB` 再兜底任意语言；格式优先 `json3`，其次 `srv1` / `srv3` / `vtt`。
- 字幕地址是带签名的 timedtext，使用 yt-dlp 返回的 `url` 直接 GET，不要自己拼参数。
- 国内直连必失败；`--proxy` 会同时传给 yt-dlp 与字幕下载。没有任何代理时降级 `noembed.com/embed?url=...`，只保证标题 / 作者 / 封面，并明确提示缺什么。
- 已联网实测（2026-12-31，本机代理 `http://127.0.0.1:3067`）：元信息、9 个章节、人工字幕轨道（含 zh-CN 轨 290 段）、eager 直链均为真数据；`--proxy` 同时传给 yt-dlp 与字幕下载。页面取帧通道 `page` 走 Edge 也通过（1280x720，213 秒）。
- 实测注意：本机 shell 的 `HTTP_PROXY` 环境变量指向一个不可用端口，不传 `--proxy` 时 requests 会先撞上它再超时；传了 `--proxy` 即可，代理端口以实际监听的为准（本次是 3067）。

### TikTok

- 数据源同样用 `yt-dlp`（TikTok 提取器自带）：标题 / 描述、`uploader`（@handle）、`channel`（昵称）、`uploader_id`、`timestamp`、`view_count / like_count / comment_count / repost_count`、封面、多种清晰度的 `formats`。
- 话题标签不在 `tags` 里（实测为空），从描述正文里用 `#(\w+)` 抽。
- **视频 CDN 对 requests 返回 403**：yt-dlp 给出的格式直链（`video/tos/...`）用 Python requests 请求全部 403，但 yt-dlp 自己下载正常。所以 L2 走 `sample_video.download_and_sample_ytdlp`，由 yt-dlp 把视频下到临时目录再交给 ffmpeg。
- 链接形态：`/@用户/video/<id>`、`/@用户/photo/<id>`、`m.tiktok.com/v/<id>.html`，以及短链 `vm.tiktok.com/xxx`、`vt.tiktok.com/xxx`、`www.tiktok.com/t/xxx`。短链国内直连解析不了，由 `_fetch_tiktok` 带代理跟随重定向再拿 ID。
- 国内直连不通（连接被重置），无代理时会报错并提示传 `--proxy`。

### OCR（winrt 后端）

- winrt-py 的重载参数个数与文档不一致（实测 winrt 3.2.1）：`decoder.get_software_bitmap_async()` 必须 0 参，`decoder.get_software_bitmap_converted_async(fmt, alpha)` 必须 2 参，传错个数会**同步**抛 `TypeError: Invalid parameter count`。
- Windows OCR 会在中文字之间插空格，比对 / 去重前要去掉所有空白。
- 形近字误差是艺术字体导致的，`autocontrast` / 二值化 / `SHARPEN` 都测过没有提升，原图最好；常见错例：标准→标推、解决→解块、核心→核弋。讲稿需要人工扫一遍。
- 暗底白字与亮底黑字两种都有：脚本同时输出原图和反色两个版本，取识别中文字数多的那个。
- 别用 PowerShell 5.1 写 OCR 脚本：无 BOM 的 ps1 会被当 ANSI 解码，中文破坏语法；本环境也会拦截 `Add-Type`。OCR 走 Python 的 winrt 绑定。

## 相关第三方项目（调研记录，本 skill 不依赖）

| 项目 | 结论 |
| --- | --- |
| cv-cat/catbus（MIT，约 750 星） | 用一个 CLI 统一小红书 / 抖音 / B 站 / 快手 / X / YouTube 等 16 个平台，输出统一 JSON，还自带 agent skill。实测 `catbus bilibili item get` 返回 `AUTH_REQUIRED`（要登录），重度依赖各平台登录态。**借鉴了它统一命令形态与统一 JSON 字段的设计**，没有引入依赖 |
| NanmiCoder/MediaCrawler | 一度最火的多平台采集项目，作者已永久停止维护并删除全部代码 |
| Johnserf-Seed/f2 | 多平台下载器（抖音 / 小红书 / 快手 / B 站等），偏批量下载，不是内容读取 |
| Tommyapi/OpenMediaCrawl、Smart75850/smart-agent | 批量采集框架（搜索 / 博主 / 评论 / 下载），与本 skill 的单链接读取定位不同 |
| yt-dlp | YouTube 事实标准，本 skill 直接复用其 Python 接口 |
| fxtwitter / vxtwitter | X 的免登录公开镜像，本 skill 直接调用 |
| noembed | YouTube oEmbed 镜像，仅在 yt-dlp 不可用时降级拿标题 / 作者 / 封面 |

## 实测验证记录

| 日期 | 链接 | 结果 |
| --- | --- | --- |
| 2026-09-12 | 抖音 7681979274496183552（4:45） | L1 有官方章节要点；L2 190 帧 → 143 条字幕 |
| 2026-09-12 | 抖音 7683485349322169075（3:25） | L1 正常；L2 137 帧 → 95 条字幕；跨目录调用正常 |
| 2026-09-15 | 抖音图文 7682600459021911205 | 修掉 /video/ 硬编码导致读成别人作品的问题；图文取图 2 张 |
| 2026-12-31 | 抖音 7681979274496183552（回归） | L1 经 `read_content.py` 正常输出章节要点；`capture_frames.py` 页面取帧 284.887s、1920x1080 |
| 2026-12-31 | 哔哩哔哩 BV1Yw22znEgh | L1 约 1 秒拿到标题 / 作者 / 播放 240 万 / 简介；无 CC 字幕时给出 L2 提示；页面取帧 321s、640x360 通过 |
| 2026-12-31 | 小红书视频笔记 69cf1a0400000000230149db | L1 拿到标题、作者、8 万赞、4 个话题标签、时长 03:49 与视频直链；offline 抽帧下载 80.4MB 得 4 帧（720x1280）；OCR 识别出画面字幕 |
| 2026-12-31 | 小红书图文笔记 69d7499c0000000023023c48 | L1 拿到标题、作者、正文、9 张图；`--save-images` 落盘 9 张 PNG |
| 2026-12-31 | 快手 3xk9dqimnd9fmve（27 秒竖屏） | L1 拿到文案、作者、播放 99 万 / 赞 2.8 万；offline 下载 11.7MB 得 10 帧；OCR 去重后 3 条字幕；竖屏自动裁剪生效 |
| 2026-12-31 | X jack/status/20 | fxtwitter 拿到正文、作者、点赞 / 转发 / 回复 / 收藏；`/status/<id>` 不带用户名也可用 |
| 2026-12-31 | YouTube dQw4w9WgXcQ（无代理） | yt-dlp 报 SSL EOF，自动降级 noembed 拿到标题 / 作者 / 封面并提示缺字幕 |
| 2026-12-31 | YouTube aircAruvnKk（代理 3067） | yt-dlp 拿到标题 / 作者 / 2596 万播放 / 57.6 万赞、12 个章节、zh-CN 人工字幕 290 段 |
| 2026-12-31 | YouTube dQw4w9WgXcQ（代理 3067） | 元信息 18.5 亿播放全对；en 人工字幕 60 段；`capture_frames.py` 走页面取帧 3 帧 1280x720 通过 |
| 2026-12-31 | X DimaZeniuk/status/2082189529637659082（代理 3067） | fxtwitter 拿到正文 / 作者 / 五项互动 / 视频直链 1072x1080 39.66 秒；offline 下载 20.8MB 抽 5 帧通过 |
| 2026-12-31 | TikTok @scout2015/video/6718335390845095173（代理 3067） | yt-dlp 拿到昵称 + @handle、播放 16.2 万 / 赞 3.56 万 / 评论 5830 / 分享 2308、描述与 3 个标签；L2 由 yt-dlp 下载 1.5MB 抽 4 帧（720x1280）通过；无代理时报错提示明确 |
| 2026-12-31 | 自动翻译：YouTube dQw4w9WgXcQ（代理） | Google 引擎，标题 / 简介 / 60 段字幕全部译成中文，60 条原文逐条对照 |
| 2026-12-31 | 自动翻译：YouTube aircAruvnKk（代理） | 英文标题与 12 个章节译成中文（章节中英并列），290 段中文字幕未被重复翻译 |
| 2026-12-31 | 自动翻译：X DimaZeniuk/status/2082189529637659082（直连） | Bing 引擎，标题与正文译出，原文作引用附后 |
| 2026-12-31 | 自动翻译：TikTok @scout2015（代理 3067） | Google 引擎，标题 / 描述译成中文，标签保留原样 |
| 2026-12-31 | 自动翻译：小红书与抖音中文内容（回归） | 语种判定为 zh，不触发翻译，输出与未加翻译前一致 |
| 2026-12-31 | 自动翻译：小红书中文标题 `--to en` | Bing 引擎，标题 / 简介译成英文 |
