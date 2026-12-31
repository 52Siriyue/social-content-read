#!/usr/bin/env python3
"""离线视频抽帧：把直链视频下载下来，用 ffmpeg 按时间轴抽帧。

给那些网页端不好直接播放/取帧的平台用（小红书视频、快手、X 视频直链等）。
产出格式与 capture_frames.py 的页面取帧完全一致（frames.json + frames/*.jpg），
可以直接接 ocr_subtitles.py 继续做字幕 OCR。

用法（一般不用单独跑，capture_frames.py 会自动调用）：
    python sample_video.py "<链接>" --out <输出目录> [--interval 1.5] [--keep-video]

依赖：ffmpeg（PATH 里或环境变量 FFMPEG_BIN 指定），requests
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import platforms  # noqa: E402


def find_ffmpeg() -> str:
    p = os.environ.get("FFMPEG_BIN")
    if p and os.path.exists(p):
        return p
    p = shutil.which("ffmpeg")
    if p:
        return p
    raise RuntimeError("找不到 ffmpeg。请安装 ffmpeg 并加入 PATH，或设置环境变量 FFMPEG_BIN 指向可执行文件。")


def probe_video(video_path: str, ffmpeg: str) -> tuple[float, int, int]:
    """用 ffmpeg -i 的输出解析时长与分辨率（片源本身是否可读也在这里暴露）。"""
    r = subprocess.run([ffmpeg, "-hide_banner", "-i", video_path],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    info = r.stderr or ""
    dur, w, h = 0.0, 0, 0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", info)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
    return dur, w, h


def download_video(url: str, dest: str, headers: dict | None = None,
                   proxy: str | None = None, timeout: int = 60) -> int:
    hdr = {"User-Agent": platforms.DESKTOP_UA}
    hdr.update(headers or {})
    proxies = {"http": proxy, "https": proxy} if proxy else None
    total = 0
    with requests.get(url, headers=hdr, stream=True, timeout=timeout, proxies=proxies) as r:
        if r.status_code != 200:
            raise RuntimeError(f"视频下载失败：HTTP {r.status_code}（链接可能已过期，重新抓一次即可）")
        expected = int(r.headers.get("content-length") or 0)
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1024 * 256):
                if chunk:
                    f.write(chunk)
                    total += len(chunk)
                    if expected and total % (8 * 1024 * 1024) < len(chunk):
                        print(f"[info] 视频下载 {total / 1048576:.1f}/{expected / 1048576:.1f} MB",
                              file=sys.stderr)
    return total


def download_via_ytdlp(page_url: str, dest: str, proxy: str | None = None) -> int:
    """用 yt-dlp 下载视频。TikTok 的 CDN 直链拒绝普通请求（403），但 yt-dlp 能正常下。"""
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("下载该平台视频需要 yt-dlp：pip install yt-dlp")
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "outtmpl": dest, "format": "best[ext=mp4]/best", "socket_timeout": 25}
    if proxy:
        opts["proxy"] = proxy
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([page_url])
    except Exception as e:
        raise RuntimeError("yt-dlp 下载视频失败：" + str(e)[:180])
    if not os.path.exists(dest) or os.path.getsize(dest) == 0:
        raise RuntimeError("yt-dlp 没有产出视频文件")
    print(f"[info] 已下载 {os.path.getsize(dest) / 1048576:.1f} MB", file=sys.stderr)
    return os.path.getsize(dest)


def download_and_sample_ytdlp(page_url: str, out_dir: str, interval: float, max_frames: int,
                              target: dict, proxy: str | None = None,
                              keep_video: bool = False) -> dict:
    ffmpeg = find_ffmpeg()
    os.makedirs(out_dir, exist_ok=True)
    if keep_video:
        video_path = os.path.join(out_dir, "source_video.mp4")
        tmp_dir = None
    else:
        tmp_dir = tempfile.mkdtemp(prefix="video_read_")
        video_path = os.path.join(tmp_dir, "source_video.mp4")
    try:
        print("[info] 用 yt-dlp 下载视频（该平台 CDN 拒绝普通请求）...", file=sys.stderr)
        download_via_ytdlp(page_url, video_path, proxy)
        return sample_frames(video_path, out_dir, interval, max_frames, target, ffmpeg)
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def sample_frames(video_path: str, out_dir: str, interval: float, max_frames: int,
                  meta: dict, ffmpeg: str) -> dict:
    """按时间轴逐帧抽取，写入 <out_dir>/frames 与 frames.json。"""
    os.makedirs(out_dir, exist_ok=True)
    frames_dir = os.path.join(out_dir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    dur, w, h = probe_video(video_path, ffmpeg)
    if dur <= 0:
        raise RuntimeError("ffmpeg 读不出视频时长（文件为空或格式不支持）")
    duration = float(meta.get("duration") or dur)
    shots = []
    ts, n = 0.0, 0
    while ts < duration and n < max_frames:
        fp = os.path.join(frames_dir, f"{int(ts * 1000):07d}.jpg")
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{ts:.3f}", "-i", video_path,
               "-frames:v", "1", "-q:v", "3", fp]
        try:
            subprocess.run(cmd, capture_output=True, timeout=90)
        except subprocess.TimeoutExpired:
            pass
        if os.path.exists(fp) and os.path.getsize(fp) > 0:
            shots.append({"t": round(ts, 1), "file": fp})
            n += 1
            if n % 10 == 0:
                print(f"[info] 已抽 {n} 帧 / {ts:.0f}s of {duration:.0f}s", file=sys.stderr)
        ts += interval
    out_meta = {
        "platform": meta.get("platform"), "video_id": meta.get("video_id"),
        "page_url": meta.get("page_url"), "duration": duration,
        "width": meta.get("width") or w, "height": meta.get("height") or h,
        "sampler": "ffmpeg", "interval": interval, "frames": shots,
    }
    with open(os.path.join(out_dir, "frames.json"), "w", encoding="utf-8") as f:
        json.dump(out_meta, f, ensure_ascii=False, indent=1)
    print(f"[info] 共 {len(shots)} 帧 → {frames_dir}", file=sys.stderr)
    return out_meta


def download_and_sample(url: str, out_dir: str, interval: float, max_frames: int,
                        target: dict, headers: dict | None = None, proxy: str | None = None,
                        keep_video: bool = False) -> dict:
    ffmpeg = find_ffmpeg()
    os.makedirs(out_dir, exist_ok=True)
    if keep_video:
        video_path = os.path.join(out_dir, "source_video.mp4")
        tmp_dir = None
    else:
        tmp_dir = tempfile.mkdtemp(prefix="video_read_")
        video_path = os.path.join(tmp_dir, "source_video.mp4")
    try:
        print("[info] 下载视频直链以便离线抽帧（不经过网页播放器）...", file=sys.stderr)
        size = download_video(url, video_path, headers=headers, proxy=proxy)
        print(f"[info] 已下载 {size / 1048576:.1f} MB", file=sys.stderr)
        return sample_frames(video_path, out_dir, interval, max_frames, target, ffmpeg)
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="下载视频直链并用 ffmpeg 抽帧")
    ap.add_argument("input", help="作品链接（用于识别平台并取视频直链）")
    ap.add_argument("--out", "-o", required=True)
    ap.add_argument("--interval", type=float, default=1.5)
    ap.add_argument("--max-frames", type=int, default=600)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--keep-video", action="store_true")
    args = ap.parse_args()
    import fetch_meta
    tgt = platforms.detect(args.input)
    data = fetch_meta.fetch(args.input, proxy=args.proxy)
    v = data.get("video") or {}
    if not v.get("url"):
        print("[error] 该链接没有可直接下载的视频地址", file=sys.stderr)
        sys.exit(2)
    meta = download_and_sample(v["url"], args.out, args.interval, args.max_frames,
                               {"platform": data["platform"], "video_id": data["id"],
                                "page_url": data["url"], "duration": v.get("duration"),
                                "width": v.get("width"), "height": v.get("height")},
                               headers=fetch_meta._image_headers(data["platform"]),
                               proxy=args.proxy, keep_video=args.keep_video)
    print(json.dumps({k: x for k, x in meta.items() if k != "frames"}, ensure_ascii=False))
