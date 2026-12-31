#!/usr/bin/env python3
"""多平台链接识别与规范化。

支持平台：抖音 douyin、小红书 xiaohongshu、哔哩哔哩 bilibili、快手 kuaishou、
X（原 Twitter）x、YouTube youtube。

输入可以是分享文本（带口令文字 + 链接），也可以是裸链接或裸 ID。
返回统一的字典：

    platform      平台标识（见 SUPPORTED）
    id            平台内作品 ID
    url           规范化后的页面地址（小红书保留原链接，因为 xsec_token 只在链接里）
    content_type  已知的内容形态：video / note / image / tweet / unknown
    extra         平台附加参数（如 B 站分 P 序号）

短链（v.douyin.com、xhslink.com、b23.tv、v.kuaishou.com、t.co、youtu.be）会跟随重定向。
"""
from __future__ import annotations

import re
import sys

import requests

DESKTOP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

SUPPORTED = ("douyin", "xiaohongshu", "bilibili", "kuaishou", "x", "youtube", "tiktok")
PLATFORM_LABELS = {
    "douyin": "抖音",
    "xiaohongshu": "小红书",
    "bilibili": "哔哩哔哩",
    "kuaishou": "快手",
    "x": "X",
    "youtube": "YouTube",
    "tiktok": "TikTok",
}

_URL_RE = re.compile(r"https?://[^\s\u201c\u201d\u3002，。；;）)]+")
_TRAILING = "\"'“”‘’.,;!?，。；：！？）)]"


def first_url(text: str) -> str:
    m = _URL_RE.search(text or "")
    if not m:
        raise ValueError("输入里没有找到链接（需要以 http:// 或 https:// 开头）")
    return m.group(0).rstrip(_TRAILING)


def _follow(url: str, ua: str, timeout: int = 20) -> str:
    """跟随短链重定向，返回最终地址；失败时原样返回。"""
    try:
        r = requests.get(url, headers={"User-Agent": ua}, allow_redirects=True, timeout=timeout)
        return r.url or url
    except Exception as e:  # 短链失败不致命，交给后面报错
        print(f"[warn] 短链解析失败（{str(e)[:60]}），按原链接继续", file=sys.stderr)
        return url


def _detect_douyin(url: str) -> dict:
    for kind in ("video", "note"):
        m = re.search(rf"/{kind}/(\d+)", url)
        if m:
            return {"platform": "douyin", "id": m.group(1),
                    "content_type": "note" if kind == "note" else "video",
                    "url": f"https://www.douyin.com/{kind}/{m.group(1)}", "extra": {}}
    if re.search(r"(?:v|www)\.douyin\.com|iesdouyin\.com", url):
        final = _follow(url, MOBILE_UA)
        for kind in ("video", "note"):
            m = re.search(rf"/{kind}/(\d+)", final)
            if m:
                return {"platform": "douyin", "id": m.group(1),
                        "content_type": "note" if kind == "note" else "video",
                        "url": f"https://www.douyin.com/{kind}/{m.group(1)}", "extra": {}}
    m = re.search(r"(\d{15,})", url)
    if m:
        return {"platform": "douyin", "id": m.group(1), "content_type": "video",
                "url": f"https://www.douyin.com/video/{m.group(1)}", "extra": {}}
    raise ValueError(f"无法从 {url} 解析抖音作品 ID")


def _detect_xhs(url: str) -> dict:
    if "xhslink.com" in url:
        url = _follow(url, DESKTOP_UA)
    m = re.search(r"/(?:explore|discovery/item|search_result)/([0-9a-fA-F]{24})", url)
    if not m:
        raise ValueError(f"无法从 {url} 解析小红书笔记 ID（需要 /explore/<24位ID> 形式的链接）")
    return {"platform": "xiaohongshu", "id": m.group(1), "content_type": "unknown",
            "url": url, "extra": {}}


def _detect_bilibili(url: str, raw_text: str) -> dict:
    if "b23.tv" in url:
        url = _follow(url, DESKTOP_UA)
    m = re.search(r"/video/(BV[0-9A-Za-z]{10}|av\d+)", url)
    if not m:
        m2 = re.search(r"\b(BV[0-9A-Za-z]{10})\b", raw_text)
        if m2:
            m_id = m2.group(1)
        else:
            raise ValueError(f"无法从 {url} 解析哔哩哔哩视频 ID（需要 BV 号或 av 号）")
    else:
        m_id = m.group(1)
    if m_id.lower().startswith("av"):
        m_id = "av" + m_id[2:]
    else:
        m_id = "BV" + m_id[2:]
    page = 1
    pm = re.search(r"[?&]p=(\d+)", url)
    if pm:
        page = int(pm.group(1))
    canon = f"https://www.bilibili.com/video/{m_id}" + (f"?p={page}" if page > 1 else "")
    return {"platform": "bilibili", "id": m_id, "content_type": "video",
            "url": canon, "extra": {"page": page}}


def _detect_kuaishou(url: str) -> dict:
    if "/short-video/" not in url and "/fw/photo/" not in url:
        url = _follow(url, MOBILE_UA)   # v.kuaishou.com 短链
    m = re.search(r"/(?:short-video|photo|fw/photo)/([A-Za-z0-9_-]{6,})", url)
    if not m:
        raise ValueError(f"无法从 {url} 解析快手作品 ID")
    cid = m.group(1)
    return {"platform": "kuaishou", "id": cid, "content_type": "unknown",
            "url": f"https://www.kuaishou.com/short-video/{cid}",
            "mobile_url": f"https://v.m.chenzhongtech.com/fw/photo/{cid}", "extra": {}}


def _detect_x(url: str) -> dict:
    if re.search(r"//t\.co/", url):
        url = _follow(url, DESKTOP_UA)
    m = re.search(r"/([A-Za-z0-9_]{1,15})/status(?:es)?/(\d+)", url)
    screen, tid = None, None
    if m:
        screen, tid = m.group(1), m.group(2)
        if screen in ("i", "web", "status"):
            screen = None
    else:
        m2 = re.search(r"/status(?:es)?/(\d+)", url) or re.search(r"[?&]id=(\d+)", url)
        if m2:
            tid = m2.group(1)
    if not tid:
        raise ValueError(f"无法从 {url} 解析 X 推文 ID（需要 x.com/<用户名>/status/<数字ID>）")
    canon = f"https://x.com/{screen or 'i'}/status/{tid}"
    return {"platform": "x", "id": tid, "content_type": "tweet", "url": canon,
            "extra": {"screen_name": screen}}


def _detect_youtube(url: str) -> dict:
    vid = None
    m = re.search(r"(?:v=|/shorts/|/live/|/embed/|/v/)([A-Za-z0-9_-]{11})", url)
    if m:
        vid = m.group(1)
    elif "youtu.be/" in url:
        m = re.search(r"youtu\.be/([A-Za-z0-9_-]{11})", url)
        vid = m.group(1) if m else None
    if not vid:
        raise ValueError(f"无法从 {url} 解析 YouTube 视频 ID")
    return {"platform": "youtube", "id": vid, "content_type": "video",
            "url": f"https://www.youtube.com/watch?v={vid}", "extra": {}}


def _detect_tiktok(url: str, text: str) -> dict:
    """TikTok 链接识别。短链（vm./vt.tiktok.com）直连不通时代理解析交给 fetch 阶段，
    这里保留短链本身并标记 content_type=short。"""
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    if host.startswith(("vm.", "vt.")) or re.search(r"tiktok\.com/t/", url):
        code = url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        return {"platform": "tiktok", "id": code, "content_type": "short",
                "url": url, "extra": {}}
    clean = url.split("?")[0]
    m = re.search(r"/video/(\d{8,})", clean)
    kind = "video"
    if not m:
        m = re.search(r"/photo/(\d{8,})", clean)
        kind = "photo"
    if not m:
        m = re.search(r"/(\d{15,})", clean)
        kind = "video"
    if not m:
        raise ValueError(f"无法从 {url} 解析 TikTok 作品 ID（需要 /@用户/video/<数字ID> 形式的链接）")
    vid = m.group(1)
    canon = clean if "/@" in clean else f"https://www.tiktok.com/video/{vid}"
    return {"platform": "tiktok", "id": vid, "content_type": kind,
            "url": canon, "extra": {}}


def detect(text: str) -> dict:
    """从分享文本 / 链接 / 裸 ID 识别平台并规范化。"""
    text = (text or "").strip()
    try:
        url = first_url(text)
    except ValueError:
        # 允许直接贴 BV 号
        m = re.fullmatch(r"(BV[0-9A-Za-z]{10})", text)
        if m:
            return _detect_bilibili(f"https://www.bilibili.com/video/{m.group(1)}", text)
        raise
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()

    if "douyin" in host:
        return _detect_douyin(url)
    if "xiaohongshu" in host or "xhslink" in host:
        return _detect_xhs(url)
    if "bilibili" in host or host.startswith("b23.tv"):
        return _detect_bilibili(url, text)
    if "kuaishou" in host or host == "v.kuaishou.com":
        return _detect_kuaishou(url)
    if host in ("x.com", "www.x.com", "twitter.com", "www.twitter.com",
                "mobile.twitter.com", "m.twitter.com", "t.co") or "twitter" in host:
        return _detect_x(url)
    if "youtube" in host or host == "youtu.be":
        return _detect_youtube(url)
    if "tiktok" in host:
        return _detect_tiktok(url, text)
    raise ValueError(
        f"暂不支持的平台：{host}。当前支持："
        + "、".join(PLATFORM_LABELS[p] for p in SUPPORTED))


if __name__ == "__main__":
    import json
    for arg in sys.argv[1:]:
        print(json.dumps(detect(arg), ensure_ascii=False))
