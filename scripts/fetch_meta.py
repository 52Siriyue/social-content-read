#!/usr/bin/env python3
"""多平台 L1 元信息 / 正文抓取（不下载视频、不起浏览器）。

每个平台一个适配器，输出统一结构：

    platform      平台标识
    id            作品 ID
    url           规范化页面地址
    content_type  video / note / image / tweet
    title         标题
    author / author_id
    publish_time  发布时间的可读字符串
    stats         互动数据（中文键：点赞 / 评论 / 收藏 / 分享 / 播放 …）
    desc          正文或简介
    tags          标签列表
    images        图片列表 [{url,width,height}]
    video         {url,duration,width,height,streams?} 或 None（url 为可下载直链）
    chapters      官方章节 [{time,name,desc}]
    official_summary  官方 AI 总结（目前仅抖音提供）
    transcript    {source,lang,segments:[{t,text}]} 平台自带字幕（B 站 CC / YouTube）
    comments      评论摘录 [{author,text,likes}]
    notes         给使用者的提示

数据来源（均为免登录可取的公开接口或服务端渲染页面）：
    抖音     read_douyin.py 的浏览器流程（复用原有实现）
    哔哩哔哩 api.bilibili.com/x/web-interface/view + x/player/v2 字幕
    小红书  笔记页 window.__INITIAL_STATE__
    快手    v.m.chenzhongtech.com/fw/photo/<id> 移动分享页的 window.INIT_STATE
    X       api.fxtwitter.com（失败时回退 api.vxtwitter.com）
    YouTube yt-dlp（元信息 + 手动/自动字幕 + 章节）
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
from datetime import datetime

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import platforms  # noqa: E402
from platforms import DESKTOP_UA, MOBILE_UA, PLATFORM_LABELS  # noqa: E402

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


# --------------------------------------------------------------------------- #
# 通用小工具
# --------------------------------------------------------------------------- #
def _base(platform: str, cid: str, url: str, content_type: str) -> dict:
    return {
        "platform": platform, "id": cid, "url": url, "content_type": content_type,
        "title": "", "author": "", "author_id": "", "publish_time": "", "stats": {},
        "desc": "", "tags": [], "images": [], "video": None, "chapters": [],
        "official_summary": "", "transcript": None, "comments": [], "notes": [],
        "quote_text": "",
    }


def _session(ua: str = DESKTOP_UA, referer: str | None = None,
             proxy: str | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"})
    if referer:
        s.headers["Referer"] = referer
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    return s


def _fmt_ts(ts: float, fmt: str = "%Y-%m-%d %H:%M") -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime(fmt)
    except Exception:
        return ""


def _count(s) -> int | None:
    """把 8.2万 / 1.2亿 / 28155 这类计数转成整数。"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s)
    t = str(s).strip().replace(",", "").replace("+", "")
    if not t or t in ("-", "—"):
        return None
    mult = 1
    if t.endswith("万"):
        mult, t = 10000, t[:-1]
    elif t.endswith("亿"):
        mult, t = 100000000, t[:-1]
    try:
        return int(round(float(t) * mult))
    except ValueError:
        return None


def _first_line(text: str, limit: int = 60) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            return line[:limit] + ("…" if len(line) > limit else "")
    return ""


def _secs_fmt(t: float) -> str:
    t = int(t or 0)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


# --------------------------------------------------------------------------- #
# 抖音：复用 read_douyin.py（浏览器流程）
# --------------------------------------------------------------------------- #
def _fetch_douyin(tgt: dict, text: str, proxy: str | None = None) -> dict:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [sys.executable, os.path.join(SCRIPTS_DIR, "read_douyin.py"), text, "--json"]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env,
                       timeout=240)
    if p.returncode != 0:
        raise RuntimeError("抖音读取失败：" + (p.stderr.strip().splitlines() or ["未知错误"])[-1])
    d = json.loads(p.stdout)
    ct = "note" if d.get("kind") == "note" else "video"
    data = _base("douyin", d["work_id"], tgt["url"], ct)
    data.update({
        "title": d.get("title", ""), "author": d.get("author", ""),
        "publish_time": d.get("publish_time", ""),
        "stats": {k: v for k, v in (d.get("stats") or {}).items() if v is not None},
        "chapters": d.get("chapters") or [], "official_summary": d.get("summary", ""),
    })
    if ct == "note":
        data["notes"].append("抖音图文正文在轮播图片里，L1 拿不到；请运行 capture_note_images.py "
                             "或 read_content.py --save-images <目录> 取图后阅读。")
    return data


# --------------------------------------------------------------------------- #
# 哔哩哔哩：官方 web 接口
# --------------------------------------------------------------------------- #
def _fetch_bilibili(tgt: dict, proxy: str | None = None) -> dict:
    s = _session(DESKTOP_UA, "https://www.bilibili.com/", proxy)
    try:
        s.get("https://www.bilibili.com/", timeout=15)
    except Exception:
        pass
    params = {"bvid": tgt["id"]} if tgt["id"].startswith("BV") else {"aid": tgt["id"][2:]}
    j = s.get("https://api.bilibili.com/x/web-interface/view", params=params, timeout=20).json()
    if j.get("code") != 0:
        raise RuntimeError(f"哔哩哔哩接口返回错误：{j.get('message')}（code {j.get('code')}）")
    d = j["data"]
    if d.get("redirect_url"):
        raise RuntimeError(f"该 BV 号已跳转到 {d['redirect_url']}，请改用跳转后的链接")

    pages = d.get("pages") or []
    page_idx = int(tgt.get("extra", {}).get("page") or 1)
    pg = pages[page_idx - 1] if 0 < page_idx <= len(pages) else (pages[0] if pages else {})
    cid = pg.get("cid") or d.get("cid")

    data = _base("bilibili", tgt["id"], tgt["url"], "video")
    title = d.get("title", "")
    if len(pages) > 1:
        title = f"{title} · P{page_idx} {pg.get('part', '')}".strip()
    desc = d.get("desc") or ""
    if desc.strip() == "-":
        desc = ""
    dim = d.get("dimension") or {}
    stat = d.get("stat") or {}
    data.update({
        "title": title, "author": (d.get("owner") or {}).get("name", ""),
        "author_id": str((d.get("owner") or {}).get("mid", "")),
        "publish_time": _fmt_ts(d.get("pubtime") or d.get("pubdate") or d.get("ctime") or 0),
        "stats": {
            "播放": stat.get("view"), "点赞": stat.get("like"), "投币": stat.get("coin"),
            "收藏": stat.get("favorite"), "分享": stat.get("share"),
            "评论": stat.get("reply"), "弹幕": stat.get("danmaku"),
        },
        "desc": desc.strip(),
        "tags": [t for t in (d.get("tname"), d.get("tname_v2")) if t][:1],
        "video": {"url": None, "duration": pg.get("duration") or d.get("duration"),
                  "width": dim.get("width"), "height": dim.get("height"),
                  "cover": d.get("pic"), "bvid": d.get("bvid"), "cid": cid},
    })
    data["stats"] = {k: v for k, v in data["stats"].items() if v is not None}

    # 字幕：player/v2 的 subtitle.subtitles（部分稿件有 CC 字幕，需要登录才能看到全部）
    try:
        pj = s.get("https://api.bilibili.com/x/player/v2",
                   params={"bvid": d.get("bvid"), "cid": cid}, timeout=15).json()
        subs = ((pj.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
        if subs:
            subs.sort(key=lambda x: 0 if str(x.get("lan", "")).startswith("zh") else 1)
            chosen = subs[0]
            sub_url = chosen.get("subtitle_url") or ""
            if sub_url.startswith("//"):
                sub_url = "https:" + sub_url
            if sub_url:
                body = s.get(sub_url, timeout=20).json().get("body") or []
                segs = [{"t": float(x.get("from", 0)), "text": (x.get("content") or "").strip()}
                        for x in body if (x.get("content") or "").strip()]
                if segs:
                    data["transcript"] = {"source": "哔哩哔哩 CC 字幕",
                                          "lang": chosen.get("lan_doc") or chosen.get("lan") or "",
                                          "segments": segs}
        else:
            data["notes"].append("B 站未返回可用字幕（CC 字幕多为上传者自传，AI 字幕与 AI 总结需要登录）。"
                                 "需要逐句内容请走 L2：capture_frames.py + ocr_subtitles.py。")
    except Exception as e:
        data["notes"].append(f"字幕接口调用失败（不影响元信息）：{str(e)[:80]}")
    return data


# --------------------------------------------------------------------------- #
# 小红书：笔记页 window.__INITIAL_STATE__
# --------------------------------------------------------------------------- #
def _loads_js(raw: str):
    raw = re.sub(r"new (?:Set|Map)\([^)]*\)",
                 lambda m: "[]" if "Set" in m.group(0) else "{}", raw)
    raw = re.sub(r"\bundefined\b", "null", raw)
    return json.loads(raw)


def _fetch_xiaohongshu(tgt: dict, proxy: str | None = None) -> dict:
    s = _session(DESKTOP_UA, "https://www.xiaohongshu.com/", proxy)
    r = s.get(tgt["url"], timeout=25)
    t = r.text
    i = t.find("window.__INITIAL_STATE__")
    if i < 0:
        raise RuntimeError("小红书页面没有返回笔记数据（可能链接失效、被风控或需要验证）")
    j = t.find("</script>", i)
    raw = t[i + len("window.__INITIAL_STATE__="):j].strip().rstrip(";")
    try:
        state = _loads_js(raw)
    except Exception as e:
        raise RuntimeError(f"小红书页面数据结构解析失败：{str(e)[:80]}")
    ndm = (state.get("note") or {}).get("noteDetailMap") or {}
    note = None
    for v in ndm.values():
        n = (v or {}).get("note") or {}
        if n.get("noteId"):
            note = n
            break
    if not note:
        raise RuntimeError("小红书页面里找不到笔记（可能已删除、设为私密或链接缺少权限参数）")
    if note.get("noteId") != tgt["id"]:
        raise RuntimeError(f"身份校验失败：目标笔记 {tgt['id']}，页面实际是 {note.get('noteId')}")
    entry = ndm.get(tgt["id"]) or (list(ndm.values())[0] if ndm else {})

    user = note.get("user") or {}
    inter = note.get("interactInfo") or {}
    desc = (note.get("desc") or "").strip()
    title = (note.get("title") or "").strip() or _first_line(desc, 40)
    tags = [tg.get("name") if isinstance(tg, dict) else str(tg)
            for tg in (note.get("tagList") or [])]
    tags = [t for t in tags if t]
    if not tags:
        tags = re.findall(r"#([^#\s\[\]]+?)(?:\[话题\])?(?=\s|#|$)", desc)

    is_video = note.get("type") == "video"
    data = _base("xiaohongshu", note["noteId"], tgt["url"], "video" if is_video else "note")
    data.update({
        "title": title, "author": user.get("nickname", ""),
        "author_id": user.get("userId", ""),
        "publish_time": _fmt_ts((note.get("time") or 0) / 1000) if note.get("time") else "",
        "stats": {k: v for k, v in {
            "点赞": _count(inter.get("likedCount")), "收藏": _count(inter.get("collectedCount")),
            "评论": _count(inter.get("commentCount")), "分享": _count(inter.get("shareCount")),
        }.items() if v is not None},
        "desc": desc, "tags": tags,
    })

    if is_video:
        v = note.get("video") or {}
        media = v.get("media") or {}
        vinfo = media.get("video") or {}
        stream = media.get("stream") or {}
        cands = []
        for codec in ("h264", "h265", "av1"):
            for st in (stream.get(codec) or []):
                u = st.get("masterUrl") or (st.get("backupUrls") or [None])[0]
                if u:
                    cands.append({"url": u, "width": st.get("width"), "height": st.get("height"),
                                  "size": st.get("size"), "codec": codec})
        # 取帧采样用最小分辨率就够，省下载流量
        smallest = min(cands, key=lambda c: (c["width"] or 9999) * (c["height"] or 9999)) if cands else None
        data["video"] = {
            "url": smallest["url"] if smallest else None,
            "duration": vinfo.get("duration") or 0,
            "width": (smallest or {}).get("width"), "height": (smallest or {}).get("height"),
            "streams": cands,
        }
        data["notes"].append("该笔记是视频。L2 取帧可直接运行 capture_frames.py（会自动走视频直链下载 + ffmpeg 抽帧）。")
    else:
        for im in (note.get("imageList") or []):
            u = im.get("urlDefault") or im.get("url") or ((im.get("infoList") or [{}])[0].get("url"))
            if u:
                data["images"].append({"url": u, "width": im.get("width"), "height": im.get("height")})
        data["notes"].append("图文笔记的正文在图片里，可运行 read_content.py --save-images <目录> 保存图片后阅读。")

    comments = []
    raw_comments = entry.get("comments") or []
    if isinstance(raw_comments, dict):      # 页面上 comments 是分页对象，列表在 list 字段里
        raw_comments = raw_comments.get("list") or []
    for c in raw_comments:
        if isinstance(c, str):          # 部分页面只给了评论文本
            if c.strip():
                comments.append({"author": "", "text": c.strip(), "likes": None})
            continue
        if not isinstance(c, dict):
            continue
        txt = (c.get("content") or "").strip()
        if not txt:
            continue
        comments.append({"author": (c.get("userInfo") or {}).get("nickname", ""), "text": txt,
                         "likes": _count(c.get("likeCount"))})
    data["comments"] = comments[:15]
    return data


# --------------------------------------------------------------------------- #
# 快手：移动分享页 window.INIT_STATE
# --------------------------------------------------------------------------- #
def _find_ks_photo(obj):
    """在 INIT_STATE 里按广度优先找带 caption 的作品对象。"""
    queue, depth = [obj], 0
    while queue and depth < 12:
        nxt = []
        for o in queue:
            if isinstance(o, dict):
                if o.get("caption") is not None and ("mainMvUrls" in o or "photoType" in o
                                                     or "photoId" in o or "photoUrls" in o):
                    return o
                nxt.extend(o.values())
            elif isinstance(o, list):
                nxt.extend(o)
        queue, depth = nxt, depth + 1
    return None


def _fetch_kuaishou(tgt: dict, proxy: str | None = None) -> dict:
    s = _session(MOBILE_UA, "https://v.m.chenzhongtech.com/", proxy)
    r = s.get(tgt["mobile_url"], timeout=25)
    t = r.text
    if tgt["id"] not in t:
        raise RuntimeError("身份校验失败：快手页面里没有目标作品 ID（可能作品已失效或被风控）")
    i = t.find("window.INIT_STATE")
    if i < 0:
        raise RuntimeError("快手移动页没有返回 INIT_STATE（可能触发了验证码，稍后再试）")
    j = t.find("=", i)
    k = t.find("</script>", j)
    raw = t[j + 1:k].strip().rstrip(";")
    try:
        state = json.loads(raw)
    except Exception as e:
        raise RuntimeError(f"快手 INIT_STATE 解析失败：{str(e)[:80]}")
    p = _find_ks_photo(state)
    if not p:
        raise RuntimeError("快手页面数据里找不到作品对象")

    caption = (p.get("caption") or "").strip()
    mv = p.get("mainMvUrls") or []
    is_video = bool(mv) and (p.get("photoType") or "VIDEO").upper().startswith("VIDEO")
    data = _base("kuaishou", tgt["id"], tgt["url"], "video" if is_video else "note")
    ts = p.get("timestamp")
    stats = {k: v for k, v in {
        "播放": _count(p.get("viewCount")), "点赞": _count(p.get("likeCount")),
        "评论": _count(p.get("commentCount")), "分享": _count(p.get("forwardCount") or p.get("shareCount")),
    }.items() if v is not None}
    data.update({
        "title": _first_line(caption), "author": p.get("userName", ""),
        "author_id": p.get("userEid") or p.get("userId") or "",
        "publish_time": _fmt_ts(ts / 1000) if ts else "",
        "stats": stats, "desc": caption,
        "tags": re.findall(r"#([^#\s]+)", caption),
    })
    if is_video:
        dur = p.get("duration") or 0
        data["video"] = {"url": mv[0].get("url"), "duration": (dur / 1000.0) if dur > 1000 else dur,
                         "width": p.get("width"), "height": p.get("height"),
                         "streams": [{"url": x.get("url")} for x in mv if x.get("url")]}
        data["notes"].append("L2 取帧可直接运行 capture_frames.py（走视频直链下载 + ffmpeg 抽帧）。")
    else:
        for im in (p.get("photoUrls") or p.get("images") or p.get("imageList") or []):
            u = im.get("url") if isinstance(im, dict) else im
            if u:
                data["images"].append({"url": u})
        data["notes"].append("疑似图集作品（字段结构尚未实测验证），如图片拿不到请 --headed 或反馈。")
    return data


# --------------------------------------------------------------------------- #
# X：fxtwitter（回退 vxtwitter）
# --------------------------------------------------------------------------- #
def _parse_fxtwitter(j: dict) -> dict:
    t = j.get("tweet") or {}
    author = t.get("author") or {}
    text = (t.get("text") or "").strip()
    media = t.get("media") or {}
    images = [{"url": p.get("url"), "width": p.get("width"), "height": p.get("height")}
              for p in (media.get("photos") or []) if p.get("url")]
    videos = media.get("videos") or media.get("animated") or []
    video = None
    if videos:
        v = videos[0]
        video = {"url": v.get("url"), "width": v.get("width"), "height": v.get("height"),
                 "duration": v.get("duration"), "thumbnail": v.get("thumbnail_url")}
    pub = _fmt_ts(t.get("created_timestamp"), "%Y-%m-%d %H:%M") if t.get("created_timestamp") else ""
    if not pub and t.get("created_at"):
        try:
            from email.utils import parsedate_to_datetime
            pub = parsedate_to_datetime(t["created_at"]).astimezone().strftime("%Y-%m-%d %H:%M")
        except Exception:
            pub = t.get("created_at", "")
    out = {
        "text": text, "title": _first_line(text, 60),
        "author": author.get("name", ""), "author_id": author.get("screen_name", ""),
        "publish_time": pub,
        "stats": {k: v for k, v in {
            "点赞": t.get("likes"), "转发": t.get("retweets"), "回复": t.get("replies"),
            "收藏": t.get("bookmarks"), "观看": t.get("views"),
        }.items() if v is not None},
        "images": images, "video": video,
        "tags": re.findall(r"#(\w+)", text),
    }
    quote = t.get("quote") or {}
    if quote.get("text"):
        out["quote_text"] = f"@{quote.get('author', {}).get('screen_name', '')}：{quote['text']}"
    return out


def _parse_vxtwitter(j: dict) -> dict:
    text = (j.get("text") or "").strip()
    images, video = [], None
    for m in (j.get("media_extended") or []):
        if m.get("type") == "image":
            images.append({"url": m.get("url"), "width": m.get("width"), "height": m.get("height")})
        elif m.get("type") in ("video", "gif") and video is None:
            video = {"url": m.get("url"), "thumbnail": m.get("thumbnail_url"),
                     "duration": m.get("duration_millis", 0) / 1000.0 if m.get("duration_millis") else None}
    for u in (j.get("mediaURLs") or []):
        if isinstance(u, str) and u.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            if not any(i["url"] == u for i in images):
                images.append({"url": u})
    pub = ""
    if j.get("date_epoch"):
        pub = _fmt_ts(j["date_epoch"], "%Y-%m-%d %H:%M")
    return {
        "text": text, "title": _first_line(text, 60),
        "author": j.get("user_name", ""), "author_id": j.get("user_screen_name", ""),
        "publish_time": pub,
        "stats": {k: v for k, v in {
            "点赞": j.get("likes"), "转发": j.get("retweets"), "回复": j.get("replies"),
        }.items() if v is not None},
        "images": images, "video": video,
        "tags": j.get("hashtags") or [],
    }


def _fetch_x(tgt: dict, proxy: str | None = None) -> dict:
    tid = tgt["id"]
    screen = (tgt.get("extra") or {}).get("screen_name")
    s = _session(DESKTOP_UA, None, proxy)
    errs = []
    fx = f"https://api.fxtwitter.com/{screen}/status/{tid}" if screen \
        else f"https://api.fxtwitter.com/status/{tid}"
    try:
        r = s.get(fx, timeout=20)
        j = r.json()
        if j.get("code") == 200 and j.get("tweet"):
            parsed = _parse_fxtwitter(j)
            parsed["via"] = "fxtwitter"
        else:
            raise RuntimeError(f"fxtwitter 返回 code={j.get('code')} {j.get('message', '')}")
    except Exception as e:
        errs.append(f"fxtwitter: {str(e)[:80]}")
        vx = f"https://api.vxtwitter.com/{screen or 'i'}/status/{tid}"
        try:
            j = s.get(vx, timeout=20).json()
            if not j.get("text") and not j.get("user_name"):
                raise RuntimeError("vxtwitter 返回为空")
            parsed = _parse_vxtwitter(j)
            parsed["via"] = "vxtwitter"
        except Exception as e2:
            errs.append(f"vxtwitter: {str(e2)[:80]}")
            raise RuntimeError("X 推文读取失败（两个镜像都不可用）：" + "；".join(errs))
    data = _base("x", tid, tgt["url"], "tweet")
    data.update({
        "title": parsed["title"], "author": parsed["author"], "author_id": parsed["author_id"],
        "publish_time": parsed["publish_time"], "stats": parsed["stats"],
        "desc": parsed["text"], "tags": parsed["tags"], "images": parsed["images"],
        "video": parsed["video"], "quote_text": parsed.get("quote_text", ""),
    })
    data["notes"].append(f"推文数据来自 {parsed['via']} 公开镜像（x.com 本身需要登录才能直接访问）。")
    if data["video"]:
        data["notes"].append("若视频直链可下载，L2 可用 capture_frames.py 抽帧。")
    return data


# --------------------------------------------------------------------------- #
# YouTube：yt-dlp
# --------------------------------------------------------------------------- #
def _parse_timedtext(text: str, ext: str) -> list[dict]:
    """解析 YouTube 字幕轨（json3 / srv1 / vtt），返回 [{t, text}]。"""
    segs: list[dict] = []
    if ext == "json3" or text.lstrip().startswith("{"):
        j = json.loads(text)
        for ev in j.get("events") or []:
            parts = "".join(s.get("utf8", "") for s in (ev.get("segs") or []))
            parts = parts.replace("\n", " ").strip()
            if parts:
                segs.append({"t": (ev.get("tStartMs") or 0) / 1000.0, "text": parts})
        return segs
    if "<text" in text:
        for m in re.finditer(r'<text start="([\d.]+)"[^>]*>(.*?)</text>', text, re.S):
            t = html.unescape(re.sub(r"<[^>]+>", "", m.group(2))).replace("\n", " ").strip()
            if t:
                segs.append({"t": float(m.group(1)), "text": t})
        return segs
    # WebVTT
    for m in re.finditer(r"(\d+):(\d+):(\d+)[.,](\d+)\s*-->\s*[^\n]+\n(.*?)(?:\n\s*\n|\Z)",
                         text, re.S):
        h, mnt, sec, ms, body = m.groups()
        body = re.sub(r"<[^>]+>", "", body).strip().replace("\n", " ")
        if body:
            segs.append({"t": int(h) * 3600 + int(mnt) * 60 + int(sec) + int(ms) / 1000.0,
                         "text": body})
    return segs


def _pick_track(tracks: dict) -> tuple[str, dict] | None:
    pref = ["zh-Hans", "zh-CN", "zh", "zh-Hant", "zh-TW", "en", "en-US", "en-GB"]
    langs = sorted(tracks.keys(), key=lambda l: (pref.index(l) if l in pref else 99, l))
    exts = ["json3", "srv1", "srv3", "vtt"]
    for lang in langs:
        items = tracks.get(lang) or []
        for ext in exts:
            for it in items:
                if it.get("ext") == ext and it.get("url"):
                    return lang, it
        if items and items[0].get("url"):
            return lang, items[0]
    return None


def _ytdlp_fetch(tgt: dict, proxy: str | None) -> dict:
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "socket_timeout": 25}
    if proxy:
        opts["proxy"] = proxy
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(tgt["url"], download=False)
    if not info:
        raise RuntimeError("yt-dlp 没有返回视频信息")
    data = _base("youtube", info.get("id") or tgt["id"], tgt["url"], "video")
    ud = info.get("upload_date") or ""
    pub = f"{ud[:4]}-{ud[4:6]}-{ud[6:8]}" if len(ud) == 8 else ""
    chapters = []
    for c in (info.get("chapters") or []):
        chapters.append({"time": _secs_fmt(c.get("start_time") or 0),
                         "name": (c.get("title") or "").strip(), "desc": ""})
    data.update({
        "title": info.get("title") or "",
        "author": info.get("channel") or info.get("uploader") or "",
        "author_id": info.get("channel_id") or info.get("uploader_id") or "",
        "publish_time": pub,
        "stats": {k: v for k, v in {
            "播放": info.get("view_count"), "点赞": info.get("like_count"),
            "评论": info.get("comment_count"),
        }.items() if v is not None},
        "desc": (info.get("description") or "").strip(),
        "tags": (info.get("tags") or [])[:20], "chapters": chapters,
        "video": {"url": None, "duration": info.get("duration"),
                  "width": info.get("width"), "height": info.get("height"),
                  "thumbnail": info.get("thumbnail")},
    })
    if info.get("thumbnail"):
        data["images"] = [{"url": info["thumbnail"]}]
    # 字幕：优先人工字幕，其次自动字幕
    track = _pick_track(info.get("subtitles") or {})
    kind = "人工字幕"
    if not track:
        track = _pick_track(info.get("automatic_captions") or {})
        kind = "自动生成字幕"
    if track:
        lang, it = track
        try:
            r = requests.get(it["url"], headers={"User-Agent": DESKTOP_UA}, timeout=30,
                             proxies={"http": proxy, "https": proxy} if proxy else None)
            segs = _parse_timedtext(r.text, it.get("ext") or "vtt")
            # 自动字幕常把同一句拆成多个滚动片段，这里只去掉完全重复的相邻项
            dedup = []
            for sg in segs:
                if dedup and dedup[-1]["text"] == sg["text"]:
                    continue
                dedup.append(sg)
            if dedup:
                data["transcript"] = {"source": f"YouTube {kind}", "lang": lang,
                                      "segments": dedup}
        except Exception as e:
            data["notes"].append(f"字幕下载失败：{str(e)[:80]}")
    if not data["transcript"]:
        data["notes"].append("该视频没有可用字幕轨；如需画面文字，请用 capture_frames.py 抽帧后 OCR"
                             "（YouTube 需可用的代理）。")
    return data


def _fetch_youtube(tgt: dict, proxy: str | None = None) -> dict:
    """优先 yt-dlp（元信息 + 字幕 + 章节）；直连不通时退到 noembed 拿基础信息。"""
    err = ""
    try:
        try:
            import yt_dlp  # noqa: F401
        except ImportError:
            raise RuntimeError("未安装 yt-dlp（pip install yt-dlp）")
        return _ytdlp_fetch(tgt, proxy)
    except Exception as e:
        err = str(e)[:160]
    # 降级：noembed 是公开 oEmbed 镜像，能拿到标题 / 作者 / 封面（无简介、无字幕）
    try:
        r = requests.get("https://noembed.com/embed", params={"url": tgt["url"]},
                         headers={"User-Agent": DESKTOP_UA}, timeout=15,
                         proxies={"http": proxy, "https": proxy} if proxy else None)
        j = r.json()
        if j.get("error"):
            raise RuntimeError(str(j["error"]))
        data = _base("youtube", tgt["id"], tgt["url"], "video")
        data.update({
            "title": j.get("title") or "", "author": j.get("author_name") or "",
            "author_id": (j.get("author_url") or "").rsplit("/", 1)[-1],
        })
        if j.get("thumbnail_url"):
            data["images"] = [{"url": j["thumbnail_url"]}]
        data["notes"].append(f"yt-dlp 不可用（{err}），已降级为 noembed 镜像：只拿到标题/作者/封面。"
                             "简介、章节、字幕需要可用的代理后重试（--proxy 或 HTTPS_PROXY）。")
        return data
    except Exception:
        raise RuntimeError("YouTube 读取失败（国内网络需要代理，可传 --proxy 或设置 HTTPS_PROXY）：" + err)


# --------------------------------------------------------------------------- #
# TikTok：yt-dlp（元信息 + 视频下载；国内需代理）
# --------------------------------------------------------------------------- #
def _resolve_tiktok_short(tgt: dict, proxy: str | None) -> dict:
    s = _session(DESKTOP_UA, None, proxy)
    try:
        r = s.get(tgt["url"], timeout=25, allow_redirects=True)
    except Exception as e:
        raise RuntimeError("TikTok 短链解析失败（国内需要代理，请传 --proxy）：" + str(e)[:120])
    final = r.url or ""
    m = re.search(r"/video/(\d{8,})", final)
    if not m:
        raise RuntimeError(f"TikTok 短链没有跳到作品页（短链可能已失效，或需要代理）：{final[:90]}")
    return {"platform": "tiktok", "id": m.group(1), "content_type": "video",
            "url": final.split("?")[0], "extra": {}}


def _fetch_tiktok(tgt: dict, proxy: str | None = None) -> dict:
    if tgt.get("content_type") == "short":
        tgt = _resolve_tiktok_short(tgt, proxy)
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("读取 TikTok 需要 yt-dlp：pip install yt-dlp")
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "socket_timeout": 25}
    if proxy:
        opts["proxy"] = proxy
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(tgt["url"], download=False)
    except Exception as e:
        raise RuntimeError("TikTok 读取失败（国内访问 TikTok 需要代理，可传 --proxy "
                           "或设置 HTTPS_PROXY）：" + str(e)[:180])
    if not info:
        raise RuntimeError("yt-dlp 没有返回 TikTok 作品信息")
    desc = (info.get("description") or "").strip()
    ctype = "image" if tgt.get("content_type") == "photo" else "video"
    data = _base("tiktok", info.get("id") or tgt["id"], tgt["url"], ctype)
    tags, seen = [], set()
    for tg in re.findall(r"#([A-Za-z0-9_\u4e00-\u9fff]+)", desc):
        if tg.lower() not in seen:
            seen.add(tg.lower())
            tags.append(tg)
    stats = {k: v for k, v in {
        "播放": info.get("view_count"), "点赞": info.get("like_count"),
        "评论": info.get("comment_count"), "分享": info.get("repost_count"),
        "收藏": info.get("collect_count"),
    }.items() if v is not None}
    data.update({
        "title": _first_line(desc or info.get("title") or "", 80),
        "author": info.get("channel") or info.get("uploader") or "",
        "author_id": info.get("uploader") or "",
        "publish_time": _fmt_ts(info.get("timestamp")) if info.get("timestamp") else "",
        "stats": stats,
        "desc": desc,
        "tags": tags[:15],
        "video": {"url": None, "duration": info.get("duration"),
                  "width": info.get("width"), "height": info.get("height"),
                  "thumbnail": info.get("thumbnail"), "via": "yt-dlp"},
    })
    if info.get("thumbnail"):
        data["images"] = [{"url": info["thumbnail"]}]
    data["notes"].append("TikTok 国内无法直连，读取需要可用代理（--proxy）；"
                         "视频 CDN 直链对普通请求返回 403，L2 抽帧由 yt-dlp 下载后再交给 ffmpeg。")
    if not stats:
        data["notes"].append("TikTok 这次没有拿到互动数据，可能是代理不稳定或作品受限，可稍后重试。")
    return data


# --------------------------------------------------------------------------- #
# 统一入口
# --------------------------------------------------------------------------- #
_ADAPTERS = {
    "douyin": _fetch_douyin,
    "bilibili": _fetch_bilibili,
    "xiaohongshu": _fetch_xiaohongshu,
    "kuaishou": _fetch_kuaishou,
    "x": _fetch_x,
    "youtube": _fetch_youtube,
    "tiktok": _fetch_tiktok,
}


def fetch(text: str, proxy: str | None = None) -> dict:
    """识别平台并抓取 L1 内容，返回统一结构。"""
    tgt = platforms.detect(text)
    plat = tgt["platform"]
    fn = _ADAPTERS[plat]
    if plat == "douyin":
        data = fn(tgt, text, proxy)
    else:
        data = fn(tgt, proxy)
    data["platform"] = plat
    data["url"] = data.get("url") or tgt["url"]
    data["id"] = data.get("id") or tgt["id"]
    return data


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(d: dict, max_comments: int = 10, show_original: bool = True) -> str:
    tn = d.get("translation") or {}
    L: list[str] = []
    title = tn.get("title") or d.get("title") or "(无标题)"
    L.append(f"# {title}")
    L.append("")
    if show_original and tn.get("title") and d.get("title") and tn["title"] != d["title"]:
        L.append(f"原标题：{d['title']}")
        L.append("")
    meta = [f"**平台**：{PLATFORM_LABELS.get(d['platform'], d['platform'])}",
            f"**ID**：{d['id']}"]
    if d.get("author"):
        a = d["author"] + (f"（@{d['author_id']}）"
                           if d.get("author_id") and d["platform"] in ("x", "tiktok") else "")
        meta.append(f"**作者**：{a}")
    if d.get("publish_time"):
        meta.append(f"**发布**：{d['publish_time']}")
    if d.get("stats"):
        meta.append("**数据**：" + " / ".join(f"{k} {v}" for k, v in d["stats"].items()))
    if tn:
        tgt = f"{tn.get('detected') or '自动'} → {tn.get('target')}（{tn.get('engine')}）"
        meta.append(f"**翻译**：{tgt}")
    L.append("　|　".join(meta))
    if d.get("url"):
        L.append("")
        L.append(f"原链接：{d['url']}")
    L.append("")

    def _bi(orig: str, translated: str) -> list[str]:
        """译文在前、原文在后（blockquote），原文缺省时只给原文。"""
        if translated and translated != orig:
            out = [translated, ""]
            if show_original and orig:
                out.append("> 原文：")
                out += ["> " + ln if ln.strip() else ">" for ln in orig.splitlines()]
                out.append("")
            return out
        return [orig, ""]

    if d.get("official_summary"):
        L += ["## 内容总述", ""]
        L += _bi(d["official_summary"], tn.get("official_summary") or "")
    if d.get("chapters"):
        L += ["## 章节要点", "", "| 时间 | 章节 | 要点 |", "| --- | --- | --- |"]
        tch = tn.get("chapters") or []
        for i, c in enumerate(d["chapters"]):
            name = c.get("name", "")
            desc = c.get("desc", "")
            tc = tch[i] if i < len(tch) else {}
            tname = (tc.get("name") or "").strip()
            tdesc = (tc.get("desc") or "").strip()
            if tname and tname != name:
                name = f"{tname}（{name}）" if show_original and name else tname
            else:
                name = tname or name
            if tdesc and tdesc != desc:
                desc = f"{tdesc}（{desc}）" if show_original and desc else tdesc
            else:
                desc = tdesc or desc
            L.append(f"| {c.get('time', '')} | {name} | {desc} |")
        L.append("")
    if d.get("desc"):
        heading = "推文正文" if d["platform"] == "x" else "内容简介"
        L += [f"## {heading}", ""]
        L += _bi(d["desc"], tn.get("desc") or "")
    if d.get("quote_text"):
        L += ["## 引用的推文", ""]
        L += _bi(d["quote_text"], tn.get("quote_text") or "")
    if d.get("tags"):
        L += ["**标签**：" + "  ".join(f"#{t}" for t in d["tags"]), ""]

    tr = d.get("transcript")
    if tr and tr.get("segments"):
        tseg = ((tn.get("transcript") or {}).get("segments")) or []
        t_changed = any(
            i < len(tseg) and (tseg[i].get("text") or "").strip()
            and (tseg[i].get("text") or "").strip() != sg["text"]
            for i, sg in enumerate(tr["segments"]))
        head = f"## 字幕稿（{tr.get('source', '')}"
        if tr.get("lang"):
            head += f" · {tr['lang']}"
        if t_changed:
            head += f" → {tn.get('target')}"
        L += [head + "）", ""]
        for i, sg in enumerate(tr["segments"]):
            orig = sg["text"]
            trans = ((tseg[i].get("text") if i < len(tseg) else "") or "").strip()
            L.append(f"**[{_secs_fmt(sg['t'])}]** {trans or orig}")
            if trans and trans != orig and show_original:
                L.append(f"> 原文：{orig}")
            L.append("")

    if d.get("comments"):
        L += ["## 评论摘录", ""]
        tcm = tn.get("comments") or []
        for i, c in enumerate(d["comments"][:max_comments]):
            orig = c.get("text", "")
            trans = ((tcm[i].get("text") if i < len(tcm) else "") or "").strip()
            shown = trans or orig
            if trans and trans != orig and show_original and orig:
                shown = f"{trans}（原文：{orig}）"
            tail = f"（赞 {c['likes']}）" if c.get("likes") else ""
            L.append(f"- **{c.get('author') or '匿名'}**：{shown}{tail}")
        L.append("")

    v = d.get("video")
    if v:
        bits = []
        if v.get("duration"):
            bits.append(f"时长 {_secs_fmt(v['duration'])}")
        if v.get("width") and v.get("height"):
            bits.append(f"{v['width']}x{v['height']}")
        if v.get("url"):
            bits.append("有直链")
        if bits:
            L += ["## 视频", "", "；".join(bits), ""]

    if d.get("images"):
        L += [f"## 图片（{len(d['images'])} 张）", ""]
        for it in d["images"][:12]:
            wh = f"（{it['width']}x{it['height']}）" if it.get("width") and it.get("height") else ""
            L.append(f"- {it.get('url', '')}{wh}")
        L.append("")

    if d.get("notes"):
        L += ["> " + n for n in d["notes"]]
        L.append("")
    return "\n".join(L).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# 图片保存（小红书图文 / 其它平台的图片列表）
# --------------------------------------------------------------------------- #
def _image_headers(platform: str) -> dict:
    h = {"User-Agent": DESKTOP_UA}
    if platform == "xiaohongshu":
        h["Referer"] = "https://www.xiaohongshu.com/"
    elif platform == "kuaishou":
        h["Referer"] = "https://www.kuaishou.com/"
    elif platform == "bilibili":
        h["Referer"] = "https://www.bilibili.com/"
    elif platform == "tiktok":
        h["Referer"] = "https://www.tiktok.com/"
    return h


def save_images(data: dict, out_dir: str, proxy: str | None = None) -> list[dict]:
    """下载 data['images'] 里的图片，去重、转 PNG、写 images.json 与 manifest.md。"""
    from PIL import Image

    plat = data.get("platform", "")
    if plat == "douyin":
        raise RuntimeError("抖音图文请直接用 capture_note_images.py（它要处理登录遮挡层与轮播 DOM）")
    imgs = data.get("images") or []
    if not imgs:
        raise RuntimeError("该作品没有可保存的图片（视频作品只有封面）")
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)
    hdr = _image_headers(plat)
    if proxy:
        hdr = dict(hdr)
    saved, seen_md5 = [], set()
    for i, it in enumerate(imgs, 1):
        try:
            r = requests.get(it["url"], headers=hdr, timeout=30,
                             proxies={"http": proxy, "https": proxy} if proxy else None)
            if r.status_code != 200 or len(r.content) < 2000:
                print(f"[warn] 第 {i} 张下载失败：HTTP {r.status_code} / {len(r.content)} bytes",
                      file=sys.stderr)
                continue
            h = hashlib.md5(r.content).hexdigest()
            if h in seen_md5:
                continue
            seen_md5.add(h)
            name = f"image_{len(saved) + 1:02d}.png"
            fp = os.path.join(img_dir, name)
            try:
                Image.open(io.BytesIO(r.content)).convert("RGB").save(fp)
            except Exception:
                with open(fp, "wb") as f:
                    f.write(r.content)
            saved.append({"file": f"images/{name}", "src": it["url"], "md5": h,
                          "bytes": len(r.content)})
        except Exception as e:
            print(f"[warn] 第 {i} 张下载失败：{str(e)[:80]}", file=sys.stderr)

    with open(os.path.join(out_dir, "images.json"), "w", encoding="utf-8") as f:
        json.dump({"title": data.get("title"), "author": data.get("author"),
                   "platform": plat, "source_url": data.get("url"), "images": saved},
                  f, ensure_ascii=False, indent=2)
    lines = ["# 图片素材清单", "",
             f"- 平台：{PLATFORM_LABELS.get(plat, plat)}",
             f"- 标题：{data.get('title', '')}",
             f"- 作者：{data.get('author', '')}",
             f"- 原链接：{data.get('url', '')}",
             f"- 共 {len(saved)} 张（已去重）", ""]
    for it in saved:
        lines.append(f"- `{it['file']}`　{it['bytes']} bytes")
    with open(os.path.join(out_dir, "manifest.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return saved
