#!/usr/bin/env python3
"""读取抖音视频内容：标题 / 作者 / 官方 AI 章节要点 / 互动数据。

用法:
    python read_douyin.py "7.47 复制打开抖音，看看【xxx的作品】... https://v.douyin.com/xxxx/"
    python read_douyin.py https://v.douyin.com/xxxx/ --json

依赖: playwright, requests（+ 系统已装的 Edge/Chrome，或用 playwright 自带 Chromium）
"""
import argparse
import asyncio
import json
import os
import re
import sys

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from capture_frames import launch_browser  # noqa: E402

UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
UA_DESKTOP = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0")

MODAL_CLOSE_COORDS = [(763, 167), (800, 170), (1200, 170)]


def _pick_kind(url: str) -> tuple[str, str] | None:
    """从 URL 里抽出 (作品ID, 类型)。类型为 video（视频）或 note（图文）。"""
    for kind in ("video", "note"):
        m = re.search(rf'/{kind}/(\d+)', url)
        if m:
            return m.group(1), kind
    m = re.search(r'(\d{15,})', url)
    if m:
        return m.group(1), "video"
    return None


def extract_video_id(text: str) -> tuple[str, str]:
    """从分享文本中解析作品 ID 与类型，返回 (id, kind)。

    kind: "video" = 视频；"note" = 图文作品。

    ⚠️ 图文作品的路径是 /note/，不是 /video/。早期版本只认 /video/，
    于是拿 /video/{id} 去访问一个不存在的视频页 → 抖音回落到推荐流 →
    读到的正文是**别人的作品**（ID 对、内容错，最难发现的错法）。
    """
    urls = re.findall(r"https?://[^\s\u201c\u201d]+", text)
    if not urls:
        raise ValueError("未在输入中找到链接")
    url = urls[0].rstrip('/')
    if got := _pick_kind(url):
        return got
    # 短链：跟随 302 取真实地址（图文跳 /note/，视频跳 /video/）
    resp = requests.get(url, headers={"User-Agent": UA_MOBILE}, allow_redirects=True, timeout=20)
    if got := _pick_kind(resp.url):
        return got
    raise ValueError(f"无法从 {resp.url} 解析作品 ID")


META_JS = r"""() => {
  const mt = (sel) => {
    const e = document.querySelector(sel);
    return e ? (e.getAttribute('content') || '').trim() : '';
  };
  return {title: document.title || '', desc: mt('meta[name="description"]')};
}"""


async def grab_page_text(work_id: str, kind: str = "video",
                         keep_screenshot: str | None = None) -> tuple[str, str]:
    """打开作品页，返回 (页面正文, 最终 URL)。

    最终 URL 供调用方做**身份校验**：若不含目标 ID，说明页面被回落到了
    推荐流 / 首页，此时 innerText 是别人的内容 —— 必须报错而不是静默返回。
    """
    from playwright.async_api import async_playwright

    path = "note" if kind == "note" else "video"
    work_url = f"https://www.douyin.com/{path}/{work_id}"
    async with async_playwright() as p:
        # 优先用系统已装的 Edge / Chrome，都没有再用 playwright 自带的 Chromium
        browser, how = await launch_browser(p, prefer="auto", headless=True)
        print(f"[info] 浏览器: {how}", file=sys.stderr)
        try:
            ctx = await browser.new_context(user_agent=UA_DESKTOP,
                                            viewport={"width": 1600, "height": 900})
            page = await ctx.new_page()

            # 1. 预热会话，拿匿名 cookie
            try:
                await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=25000)
                await asyncio.sleep(2)
            except Exception as e:
                print(f"[warn] 预热超时: {str(e)[:80]}", file=sys.stderr)

            # 2. 打开作品页（超时不致命）
            try:
                await page.goto(work_url, wait_until="domcontentloaded", timeout=25000)
            except Exception as e:
                print(f"[warn] 作品页加载超时: {str(e)[:80]}", file=sys.stderr)
            await asyncio.sleep(3)

            # 3. 关掉登录弹窗（否则内容被遮住）
            for _ in range(4):
                await page.keyboard.press("Escape")
                for sel in ('[class*="close"]', 'svg[class*="close"]', '[aria-label="关闭"]'):
                    try:
                        el = await page.query_selector(sel)
                        if el:
                            await el.click(timeout=1500)
                            break
                    except Exception:
                        pass
                for x, y in MODAL_CLOSE_COORDS:
                    try:
                        await page.mouse.click(x, y)
                    except Exception:
                        pass
                await asyncio.sleep(1)

            await asyncio.sleep(2)
            if keep_screenshot:
                try:
                    await page.screenshot(path=keep_screenshot)
                except Exception:
                    pass
            return (await page.evaluate("() => document.body.innerText"),
                    page.url,
                    await page.evaluate(META_JS))
        finally:
            await browser.close()


def parse(text: str) -> dict:
    lines = [l.rstrip() for l in text.splitlines()]
    stripped = [l.strip() for l in lines]

    out = {"title": "", "author": "", "publish_time": "", "stats": {},
           "summary": "", "chapters": [], "comments": []}

    # 标题：其后紧跟连续 4 个纯数字行（点赞/评论/收藏/分享）的那一行最可靠
    for i, s in enumerate(stripped):
        run = 0
        for j in range(i + 1, min(i + 6, len(stripped))):
            if re.fullmatch(r'\d+', stripped[j]):
                run += 1
            else:
                break
        if run >= 4 and len(s) > 10 and not s.startswith("热门"):
            out["title"] = s
            break
    if not out["title"]:
        cands = [s for s in stripped if '#' in s and len(s) > 20 and not s.startswith("热门")]
        if cands:
            out["title"] = max(cands, key=len)
        else:
            t = re.search(r'<title>(.*?)(?:\s*-\s*抖音)?</title>', text)
            if t:
                out["title"] = t.group(1).strip()

    m = re.search(r'发布时间[：:]\s*(\S+\s*\S*)', text)
    if m:
        out["publish_time"] = m.group(1).strip()

    # 互动数据：出现在标题行之后的四个连续纯数字
    if out["title"] in stripped:
        i = stripped.index(out["title"])
        nums = []
        for s in stripped[i + 1:i + 12]:
            if re.fullmatch(r'\d+', s):
                nums.append(int(s))
            elif nums:
                break
        if len(nums) >= 4:
            out["stats"] = dict(zip(["点赞", "评论", "收藏", "分享"], nums[:4]))

    # 作者：「粉丝xxx获赞yyy」附近的上一行
    for i, s in enumerate(stripped):
        if re.search(r'粉丝[\d.万]+获赞[\d.万]+', s) and i > 0:
            out["author"] = stripped[i - 1]
            break

    # 章节要点
    try:
        start = stripped.index("章节要点")
    except ValueError:
        start = -1
    end = -1
    if start >= 0:
        for j in range(start + 1, len(stripped)):
            if stripped[j] in ("内容由AI生成", "全部评论"):
                end = j
                break
        if end < 0:
            end = len(stripped)
        block = stripped[start + 1:end]
        # 去掉免责声明等噪声
        noise = {"个人观点，仅供参考", "章节要点", "下一章", "因浏览器限制，当前为静音", "打开声音", "倍速", "智能", "清屏", "连播"}
        block = [b for b in block if b and b not in noise]
        # 第一个非时间戳段落 = 总述
        chapters = []
        idx = 0
        while idx < len(block) and not re.fullmatch(r'\d{2}:\d{2}', block[idx]):
            out["summary"] += block[idx] + " "
            idx += 1
        out["summary"] = out["summary"].strip()
        # 时间戳 -> 标题 -> 摘要
        while idx < len(block):
            if re.fullmatch(r'\d{2}:\d{2}', block[idx]):
                ts = block[idx]
                idx += 1
                name = block[idx] if idx < len(block) else ""
                idx += 1
                desc_parts = []
                while idx < len(block) and not re.fullmatch(r'\d{2}:\d{2}', block[idx]):
                    desc_parts.append(block[idx])
                    idx += 1
                chapters.append({"time": ts, "name": name, "desc": " ".join(desc_parts).strip()})
            else:
                idx += 1
        out["chapters"] = chapters

    return out


def to_markdown(d: dict, work_id: str, kind: str = "video") -> str:
    L = []
    L.append(f"# {d['title'] or '(无标题)'}")
    L.append("")
    label = "图文 ID" if kind == "note" else "视频 ID"
    meta = [f"**{label}**：{work_id}"]
    if d["author"]:
        meta.append(f"**作者**：{d['author']}")
    if d["publish_time"]:
        meta.append(f"**发布**：{d['publish_time']}")
    if d["stats"]:
        meta.append("**数据**：" + " / ".join(f"{k} {v}" for k, v in d["stats"].items()))
    L.append("　|　".join(meta))
    L.append("")
    if d["summary"]:
        L.append("## 内容总述")
        L.append("")
        L.append(d["summary"])
        L.append("")
    if d["chapters"]:
        L.append("## 章节要点")
        L.append("")
        L.append("| 时间 | 章节 | 要点 |")
        L.append("| --- | --- | --- |")
        for c in d["chapters"]:
            L.append(f"| {c['time']} | {c['name']} | {c['desc']} |")
        L.append("")
    if not d["chapters"] and not d["summary"]:
        if kind == "note":
            L.append("> 图文作品**没有**官方 AI 章节要点（该功能只对视频提供）。")
            L.append("> 正文内容在轮播图片里，需取图后阅读。")
        else:
            L.append("> 该视频暂无官方 AI 章节要点。")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="读取抖音作品内容（视频 / 图文）")
    ap.add_argument("input", help="抖音分享文本或链接")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--screenshot", help="同时保存页面截图到该路径")
    ap.add_argument("--allow-mismatch", action="store_true",
                    help="页面 ID 与目标不一致时也照常输出（默认拦截）")
    args = ap.parse_args()

    wid, kind = extract_video_id(args.input)
    label = "图文" if kind == "note" else "视频"
    print(f"[info] {label} ID: {wid}", file=sys.stderr)

    text, final_url, meta = asyncio.run(grab_page_text(wid, kind, args.screenshot))
    if keep := args.screenshot:
        print(f"[info] 截图: {keep}", file=sys.stderr)

    # 身份校验：ID 不在最终 URL 里 → 页面被回落到了推荐流，正文不可信
    if wid not in final_url and not args.allow_mismatch:
        print(f"[error] 身份校验失败：目标是 {wid}，但页面停在 {final_url}",
              file=sys.stderr)
        print("[error] 常见原因：作品已删除 / 需要登录 / 路径类型不对。"
              "正文内容不可信，已中止（如确认无误可加 --allow-mismatch 强跑）。",
              file=sys.stderr)
        sys.exit(2)

    data = parse(text)
    data["work_id"] = wid
    data["kind"] = kind

    if kind == "note":
        # 图文页的 innerText 只有导航 + 页脚，parse() 会误抓推荐流文本，
        # 表现为「ID 对、标题是别人的作品」。改用页面权威元信息覆盖。
        title = (meta.get("title") or "").split(" - 抖音")[0].strip()
        if title:
            data["title"] = title
        desc = meta.get("desc") or ""
        m = re.search(r'-\s*(.+?)于\s*(\d{8})', desc)
        if m:
            data["author"] = m.group(1).strip()
            ymd = m.group(2)
            data["publish_time"] = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
        m = re.search(r'收获了\s*(\d+)\s*个喜欢', desc)
        if m:
            data["stats"] = {"点赞": m.group(1)}
        print("[warn] 图文作品：正文在轮播图片里，本脚本拿不到 —— "
              "请用 capture_note_images.py 取图后阅读。", file=sys.stderr)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(to_markdown(data, wid, kind))


if __name__ == "__main__":
    main()
