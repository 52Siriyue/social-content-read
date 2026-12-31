#!/usr/bin/env python3
"""逐帧抓取网页里的视频画面（不下载视频文件）。

原理：让真实浏览器加载页面，再用 ``canvas.drawImage(video)`` 在任意时间点取帧，
因此可以精确按时间轴采样，且完全避开“预加载污染”——用捕获网络请求下载视频时，
播放器预加载的推荐流视频常常会把你带到错误的文件上。

两种取帧通道：
- page    ：浏览器打开页面直接取帧。用于抖音、哔哩哔哩，以及任何带 <video> 的普通网页。
- offline ：先拿视频直链下载到本地，再用 ffmpeg 按时间轴抽帧。用于小红书视频、快手、X
            （这些平台的网页端有风控/登录墙，直链反而稳定）。产出格式与 page 完全一致。

用法:
    python capture_frames.py "<链接或分享文本>" --out <输出目录> [--interval 1.5] [--headed]
    python capture_frames.py "<链接>" --out <目录> --proxy http://127.0.0.1:7890   # YouTube 页面取帧

依赖: playwright（+ 系统已装 Edge/Chrome）；offline 模式另需 ffmpeg，以及 requests
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys

# 用真实浏览器 UA，避免部分站点把“版本过低”当成拦截理由
UA_DESKTOP = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import platforms  # noqa: E402

# 抖音视频页的登录弹窗关闭按钮坐标（视口 1600x900 下实测）
DOUYIN_MODAL_CLOSE_COORDS = [(763, 167), (800, 170), (1200, 170), (760, 200)]
CHANNEL_ORDER = ("msedge", "chrome", "chrome-beta", "chromium")

# 这些平台网页端取帧不稳定（登录墙 / 反爬），改走视频直链离线抽帧
OFFLINE_PLATFORMS = ("xiaohongshu", "kuaishou", "x", "tiktok")


def resolve_target(text: str) -> dict:
    """把用户输入解析成取帧目标。

    返回字段：
        mode         page（浏览器取帧）或 offline（直链下载 + ffmpeg）
        platform     平台标识
        video_id     作品 ID（未知为 None）
        page_url     规范化的作品页地址
        warmup       需要先访问预热拿 cookie 的地址
        input        原始输入（offline 模式要再解析一次直链）
    """
    try:
        tgt = platforms.detect(text)
    except ValueError:
        # 不是已知平台的链接：如果能抽出一个 URL，就按普通网页处理
        url = platforms.first_url(text)
        return {"mode": "page", "page_url": url, "platform": "generic",
                "video_id": None, "warmup": None}
    plat = tgt["platform"]
    if plat == "douyin":
        if tgt["content_type"] == "note":
            raise ValueError("这是抖音图文作品，没有视频流：请用 capture_note_images.py 取轮播图，"
                             "或 read_content.py --save-images <目录>")
        return {"mode": "page", "page_url": f"https://www.douyin.com/video/{tgt['id']}",
                "platform": "douyin", "video_id": tgt["id"],
                "warmup": "https://www.douyin.com/"}
    if plat == "bilibili":
        return {"mode": "page", "page_url": tgt["url"], "platform": "bilibili",
                "video_id": tgt["id"], "warmup": "https://www.bilibili.com/"}
    if plat in OFFLINE_PLATFORMS:
        return {"mode": "offline", "page_url": tgt["url"], "platform": plat,
                "video_id": tgt["id"], "warmup": None, "input": text}
    # youtube 以及其它能页面播放的平台
    return {"mode": "page", "page_url": tgt["url"], "platform": plat,
            "video_id": tgt["id"], "warmup": None}


async def launch_browser(p, prefer: str = "auto", headless: bool = True,
                         proxy: str | None = None):
    """按可用性挑一个浏览器。返回 (browser, 说明)。

    优先用系统已装的 Edge / Chrome（免下载 500MB Chromium），都没有就用 playwright 自带的。

    代理策略：
    - 默认 --no-proxy-server。境内站点直连更快更稳，而且机器上常留着失效的系统代理
      （例如 127.0.0.1:3067 代理软件已退出），浏览器会直接 ERR_PROXY_CONNECTION_FAILED。
    - 显式传 proxy 时改用 --proxy-server=<proxy>（YouTube 等海外站点用）。
    """
    tried = []
    order = CHANNEL_ORDER if prefer == "auto" else (prefer,)
    launch_args = [f"--proxy-server={proxy}"] if proxy else ["--no-proxy-server"]
    for ch in order:
        try:
            b = await p.chromium.launch(headless=headless, channel=ch, args=launch_args)
            return b, f"channel={ch}" + (f" proxy={proxy}" if proxy else "")
        except Exception as e:
            tried.append(f"{ch}({str(e)[:60]})")
    try:
        b = await p.chromium.launch(headless=headless, args=launch_args)
        return b, "playwright 自带 chromium" + (f" proxy={proxy}" if proxy else "")
    except Exception as e:
        tried.append(f"bundled({str(e)[:80]})")
    raise RuntimeError("没有可用的浏览器，尝试过：\n  " + "\n  ".join(tried) +
                       "\n→ 安装 Edge/Chrome，或运行 `playwright install chromium`")


async def dismiss_douyin_modal(page):
    """关闭抖音的“登录后免费畅享高清视频”弹窗，否则内容被遮住。"""
    for _ in range(5):
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass
        for sel in ('[class*="close"]', 'svg[class*="close"]', '[aria-label="关闭"]',
                    '[aria-label="Close"]'):
            try:
                el = await page.query_selector(sel)
                if el:
                    await el.click(timeout=1200)
                    break
            except Exception:
                pass
        for x, y in DOUYIN_MODAL_CLOSE_COORDS:
            try:
                await page.mouse.click(x, y)
            except Exception:
                pass
        await asyncio.sleep(0.8)


async def video_state(page, selector: str = "video"):
    return await page.evaluate("""(sel) => {
        const v = document.querySelector(sel);
        if (!v) return {found: false};
        return {found: true, duration: isFinite(v.duration) ? v.duration : 0,
                w: v.videoWidth, h: v.videoHeight, ready: v.readyState,
                paused: v.paused, cur: v.currentTime};
    }""", selector)


def capture_offline(target: dict, out_dir: str, interval: float, max_frames: int,
                    proxy: str | None = None):
    """offline 通道：解析直链 → 下载 → ffmpeg 抽帧。"""
    import fetch_meta
    import sample_video
    data = fetch_meta.fetch(target["input"], proxy=proxy)
    v = data.get("video") or {}
    meta = {"platform": target["platform"], "video_id": target["video_id"],
            "page_url": target["page_url"], "duration": v.get("duration"),
            "width": v.get("width"), "height": v.get("height")}
    if target["platform"] == "tiktok" and v.get("via") == "yt-dlp":
        print(f"[info] TikTok 视频（{v.get('width')}x{v.get('height')}，"
              f"时长 {v.get('duration')}s）", file=sys.stderr)
        return sample_video.download_and_sample_ytdlp(
            data.get("url") or target["page_url"], out_dir, interval, max_frames, meta, proxy)
    if not v.get("url"):
        raise RuntimeError(
            f"{platforms.PLATFORM_LABELS.get(target['platform'], target['platform'])}"
            f"作品 {target['video_id']} 没有拿到视频直链（可能是图文/图集作品，"
            f"或该条内容未包含视频）。图文请用 read_content.py --save-images 取图。")
    print(f"[info] 视频直链已解析（{v.get('width')}x{v.get('height')}，"
          f"时长 {v.get('duration')}s）", file=sys.stderr)
    return sample_video.download_and_sample(
        v["url"], out_dir, interval, max_frames,
        {"platform": target["platform"], "video_id": target["video_id"],
         "page_url": target["page_url"], "duration": v.get("duration"),
         "width": v.get("width"), "height": v.get("height")},
        headers=fetch_meta._image_headers(target["platform"]), proxy=proxy)


async def capture_page(target: dict, out_dir: str, interval: float, max_frames: int,
                       selector: str, prefer: str, headless: bool,
                       proxy: str | None = None):
    from playwright.async_api import async_playwright

    os.makedirs(out_dir, exist_ok=True)
    frames_dir = os.path.join(out_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    shots = []

    async with async_playwright() as p:
        browser, how = await launch_browser(p, prefer, headless, proxy)
        print(f"[info] 浏览器: {how}", file=sys.stderr)
        try:
            ctx = await browser.new_context(user_agent=UA_DESKTOP,
                                            viewport={"width": 1600, "height": 900})
            page = await ctx.new_page()

            if target.get("warmup"):
                try:
                    await page.goto(target["warmup"], wait_until="domcontentloaded",
                                    timeout=25000)
                    await asyncio.sleep(2)
                except Exception as e:
                    print(f"[warn] 预热超时（不致命）: {str(e)[:70]}", file=sys.stderr)

            try:
                await page.goto(target["page_url"], wait_until="domcontentloaded",
                                timeout=25000)
            except Exception as e:
                print(f"[warn] 页面加载超时（不致命，继续读页面状态）: {str(e)[:70]}",
                      file=sys.stderr)
            await asyncio.sleep(3)

            st = {"found": False, "duration": 0}
            for _ in range(12):
                if target["platform"] == "douyin":
                    await dismiss_douyin_modal(page)
                st = await video_state(page, selector)
                if st.get("found") and st.get("ready", 0) >= 1 and st.get("duration"):
                    break
                await asyncio.sleep(2)

            print(f"[info] video 元素: {st}", file=sys.stderr)
            if not st.get("found"):
                raise RuntimeError(
                    f"页面上找不到 video 元素（选择器 {selector!r}）。"
                    "可能需要登录、页面尚未渲染完（试试 --headed 观察），"
                    "或者该平台网页端限制了播放（小红书/快手/X 默认走 offline 直链抽帧）。")
            duration = float(st.get("duration") or 0)
            if duration <= 0:
                raise RuntimeError("拿不到视频时长，播放器未加载出媒体")

            try:
                await page.evaluate("""(sel) => { const v=document.querySelector(sel);
                    v.muted = true; v.pause(); }""", selector)
            except Exception:
                pass

            ts, n = 0.0, 0
            while ts < duration and n < max_frames:
                b64 = await page.evaluate("""async ([sel, t]) => {
                    const v = document.querySelector(sel);
                    if (!v) throw new Error('no video');
                    await new Promise((res) => {
                        let done = false;
                        const fin = () => { if (!done) { done = true; res(); } };
                        v.addEventListener('seeked', fin, {once: true});
                        v.currentTime = t;
                        setTimeout(fin, 2500);
                    });
                    await new Promise(r => setTimeout(r, 220));
                    const c = document.createElement('canvas');
                    const w = v.videoWidth || 720, h = v.videoHeight || 1280;
                    c.width = w; c.height = h;
                    c.getContext('2d').drawImage(v, 0, 0, w, h);
                    return c.toDataURL('image/jpeg', 0.85);
                }""", [selector, ts])
                if "," not in b64:
                    raise RuntimeError("canvas 取证失败（可能被跨域策略拦截）")
                raw = base64.b64decode(b64.split(",", 1)[1])
                fp = os.path.join(frames_dir, f"{int(ts*1000):07d}.jpg")
                with open(fp, "wb") as f:
                    f.write(raw)
                shots.append({"t": round(ts, 1), "file": fp})
                n += 1
                if n % 10 == 0:
                    print(f"[info] 已抓 {n} 帧 / {ts:.0f}s of {duration:.0f}s", file=sys.stderr)
                ts += interval

            meta = {"platform": target["platform"], "video_id": target.get("video_id"),
                    "page_url": target["page_url"], "duration": duration,
                    "width": st.get("w"), "height": st.get("h"),
                    "sampler": "canvas", "browser": how, "interval": interval,
                    "frames": shots}
            with open(os.path.join(out_dir, "frames.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=1)
            print(f"[info] 共 {len(shots)} 帧 → {frames_dir}", file=sys.stderr)
            return meta
        finally:
            await browser.close()


def capture(target: dict, out_dir: str, interval: float, max_frames: int,
            selector: str, prefer: str, headless: bool, proxy: str | None = None):
    """按 target['mode'] 选择取帧通道。"""
    os.makedirs(out_dir, exist_ok=True)
    if target.get("mode") == "offline":
        return capture_offline(target, out_dir, interval, max_frames, proxy)
    return asyncio.run(capture_page(target, out_dir, interval, max_frames,
                                    selector, prefer, headless, proxy))


def main():
    ap = argparse.ArgumentParser(description="逐帧抓取视频画面（页面 canvas 或直链 ffmpeg 两种通道）")
    ap.add_argument("input", help="链接 / 含链接的分享文本 / 抖音分享口令")
    ap.add_argument("--out", "-o", required=True, help="输出目录")
    ap.add_argument("--interval", type=float, default=1.5,
                    help="采样间隔秒数（默认 1.5；字幕约 2-3 秒换一次，1.5 能保证不漏）")
    ap.add_argument("--max-frames", type=int, default=600, help="最大帧数（默认 600）")
    ap.add_argument("--selector", default="video", help="视频元素选择器（默认 video）")
    ap.add_argument("--browser", default="auto",
                    help="浏览器：auto|msedge|chrome|chromium（默认 auto，依次尝试）")
    ap.add_argument("--headed", action="store_true",
                    help="显示浏览器窗口（页面有反爬/需要观察时用）")
    ap.add_argument("--proxy", default=None,
                    help="浏览器与请求走的代理（YouTube 等海外站点用，如 http://127.0.0.1:7890）")
    args = ap.parse_args()

    target = resolve_target(args.input)
    print(f"[info] 平台: {target['platform']}，通道: {target['mode']}，页面: {target['page_url']}",
          file=sys.stderr)
    try:
        meta = capture(target, args.out, args.interval, args.max_frames,
                       args.selector, args.browser, not args.headed, args.proxy)
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({k: v for k, v in meta.items() if k != "frames"},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
