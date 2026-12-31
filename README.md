# social-content-read 社交平台内容读取

![social-content-read](assets/social-preview.png)

社交平台内容读取 Agent Skill。**一个命令，七个平台**：抖音、小红书、哔哩哔哩、快手、X（Twitter）、YouTube、TikTok。

**English**: social-content-read is an Agent Skill that pulls the full content of a post from seven platforms with one command: Douyin, Xiaohongshu (RedNote), Bilibili, Kuaishou, X (Twitter), YouTube and TikTok. L1 returns metadata, description, captions and chapters. L2 extracts keyframes and OCRs burned-in subtitles into a timestamped transcript. Foreign-language content is automatically translated into Simplified Chinese with the original kept alongside. Built on the open Agent Skills format (SKILL.md + scripts), so WorkBuddy, Claude Code, Codex, Cursor and other compatible agents can load it. Full setup and usage are in [SKILL.md](SKILL.md).

| 级别 | 适用 | 能拿到 | 耗时 | 依赖 |
| --- | --- | --- | --- | --- |
| **L1 摘要** | 全平台 | 标题、作者、发布时间、互动数据、正文 / 简介、标签、评论摘录。抖音另有官方 AI 章节要点，B 站 / YouTube 有 CC 字幕时直接附字幕稿。**外文内容自动译成简体中文并保留原文对照** | 1–30 秒 | 只要 Python |
| **L2 视频** | 全平台 | 画面关键帧 + 逐句口播讲稿（画面硬字幕 OCR，带时间戳） | 10 秒–5 分钟 | + ffmpeg（小红书 / 快手 / X）+ OCR 后端 |
| **L2 图文** | 抖音图文、小红书图文、快手图集 | 轮播图片（去重、按序命名）+ 标题 / 作者 / 互动数 | 几秒–1 分钟 | 只要 Python |

> 抖音图文与视频的内容位置完全不同：视频在画面字幕里，图文在图片里。脚本按 `/video/` 或 `/note/` 自动分流并校验页面 ID。路径用错时抖音不报错，而是静默回落到推荐流，结果是 ID 对、内容却是别人的作品。

能力变化与修复记录见 **[CHANGELOG.md](CHANGELOG.md)**，完整使用说明与各平台的坑见 **[SKILL.md](SKILL.md)**。

---

## 平台支持

| 平台 | L1 来源（免登录） | L2 通道 |
| --- | --- | --- |
| 抖音 | 浏览器渲染页面文本，含官方 AI 章节要点 | 浏览器 canvas 取帧 |
| 小红书 | 笔记页内嵌状态（标题 / 正文 / 标签 / 互动 / 图片 / 视频流） | 视频直链 + ffmpeg |
| 哔哩哔哩 | 官方接口 + CC 字幕 | 浏览器 canvas 取帧 |
| 快手 | 移动分享页内嵌状态（文案 / 作者 / 互动 / 直链） | 视频直链 + ffmpeg |
| X | fxtwitter 镜像，回退 vxtwitter | 视频直链 + ffmpeg（CDN 需代理） |
| YouTube | yt-dlp（元信息 + 人工 / 自动字幕 + 章节），不通时降级 noembed | 建议直接用字幕，抽帧需代理 |
| TikTok | yt-dlp（元信息 / 作者昵称与 @handle / 互动数据 / 描述） | yt-dlp 下载视频 + ffmpeg（CDN 拒绝普通请求），需代理 |

代理方面，国内四家直连，脚本默认不走代理。YouTube 与 TikTok 必须代理。X 的文字靠镜像直连，视频直链要代理。

自动翻译默认开启：外文标题、简介、章节、字幕、评论自动译成简体中文，中文内容不受影响。翻译引擎不需要 Key，有代理时按 Google → Bing → MyMemory 降级，无代理时 Bing 直连 → MyMemory。

---

## 安装

```bash
pip install playwright requests Pillow yt-dlp
# ffmpeg 装进 PATH 或设环境变量 FFMPEG_BIN（小红书 / 快手 / X / TikTok 抽帧用）
# 浏览器优先复用系统已装的 Edge / Chrome，不必执行 playwright install chromium
```

OCR 后端三选一（Windows 推荐 winrt，跨平台用 tesseract，或 `--backend none` 交给多模态 Agent 读图）：

```bash
# A. Windows 内置 OCR
pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization \
    winrt-Windows.Graphics.Imaging winrt-Windows.Storage \
    winrt-Windows.Storage.Streams winrt-Windows.Foundation \
    winrt-Windows.Foundation.Collections
# 另需系统中文 OCR 语言包

# B. 跨平台
#   macOS: brew install tesseract tesseract-lang
#   Ubuntu: sudo apt install tesseract-ocr tesseract-ocr-chi-sim
pip install pytesseract
```

装 skill：

```bash
git clone https://github.com/52Siriyue/social-content-read.git \
  ~/.workbuddy/skills/social-content-read
```

---

## 用法

```bash
SK=<skill 目录>/scripts

# ① L1（所有平台统一入口，外文默认自动译成中文）
python "$SK/read_content.py" "<分享链接或分享文本>"
python "$SK/read_content.py" "<链接>" --json
python "$SK/read_content.py" "<小红书图文链接>" --save-images ./note    # 存图 + 清单
python "$SK/read_content.py" "<YouTube 或 TikTok 链接>" --proxy http://127.0.0.1:7890
python "$SK/read_content.py" "<链接>" --to en          # 译成英文；--no-translate 关闭；--translated-only 只看译文

# ①.5 单独翻译一段文字
python "$SK/translate.py" "Hello world, this is a test."

# ② L2 取帧（自动选通道）
python "$SK/capture_frames.py" "<链接>" --out ./out --interval 1.5

# ③ L2 裁字幕 + OCR + 讲稿
python "$SK/ocr_subtitles.py" --dir ./out
python "$SK/ocr_subtitles.py" --dir ./out --backend none   # 只出图交给视觉 Agent

# ④ 抖音图文专用取图（其余平台用 read_content.py --save-images）
python "$SK/capture_note_images.py" "<抖音链接>" --out ./note
```

### 常用参数

| 参数 | 说明 |
| --- | --- |
| `--interval 1.5` | 采样间隔。字幕约 2–3 秒换一次，1.5 秒能保证不漏，长视频可放宽到 2–3 秒 |
| `--proxy URL` | YouTube / TikTok 等海外站点用，不传时用环境变量 `HTTPS_PROXY` |
| `--to LANG` | 翻译目标语言，默认 `zh-CN`，支持 `en` / `ja` / `ko` 等 |
| `--no-translate` | 关闭自动翻译；`--translate` 强制翻译（已是目标语言也翻） |
| `--translated-only` | Markdown 只显示译文，不附原文对照 |
| `--save-images DIR` | 把作品图片保存到该目录（去重、转 PNG、写清单） |
| `--browser auto` | 浏览器：`auto` / `msedge` / `chrome` / `chromium` |
| `--headed` | 显示浏览器窗口，用于排查反爬或登录墙 |
| `--backend none` | 不做 OCR，产出读图清单交给多模态 Agent |
| `--top / --bottom` | 字幕裁剪比例，默认按画面自动判断（横屏 0.22 / 0.24，竖屏 0.28 / 0.35） |

### 输出文件

```
<out>/
├── frames/*.jpg        关键帧（文件名 = 毫秒时间戳）
├── frames.json         时间轴、时长、分辨率、取帧通道
├── subtitles/*.jpg     裁好的字幕条（_n 原图 / _i 反色）
├── ocr_raw.txt         OCR 原始输出
├── transcript.md       讲稿（带时间戳）
├── transcript.json     结构化分段
└── manifest.md         backend=none 时的读图清单
```

---

## 已知限制

- 抖音官方 AI 章节要点只对部分视频提供。小红书 / 快手 / X 没有官方章节，只有正文。
- B 站的 AI 总结与 AI 字幕需要登录，匿名只拿得到上传者自传的 CC 字幕。
- YouTube 需要可用代理，实测报错时可先看代理端口是否对（`--proxy http://127.0.0.1:端口`）；无代理时自动降级 noembed，只给标题 / 作者 / 封面。
- 快手图集（非视频）字段结构未实测，遇到拿不到图请反馈。
- OCR 形近字误差无法靠预处理消除，Windows OCR 会在中文字之间插空格（脚本已处理）。
- 部分视频有插播广告画面，OCR 结果会是噪声，需要人工剔除。

---

## License

MIT
