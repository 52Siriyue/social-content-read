#!/usr/bin/env python3
"""多平台作品内容读取（L1）：元信息 / 正文 / 字幕稿 / 章节 / 评论。

支持：抖音、小红书、哔哩哔哩、快手、X（Twitter）、YouTube。

用法：
    python read_content.py "<分享链接或分享文本>"              # 输出 Markdown
    python read_content.py "<链接>" --json                     # 输出统一结构的 JSON
    python read_content.py "<链接>" --proxy http://127.0.0.1:7890   # 海外平台走代理
    python read_content.py "<小红书图文链接>" --save-images ./out   # 顺手把图片存下来

说明：
- 抖音复用 read_douyin.py 的浏览器流程（唯一需要起浏览器的平台）。
- 其余平台都是纯 HTTP（官方接口 / 页面内嵌数据 / 公开镜像），几秒出结果。
- 哔哩哔哩与 YouTube 如果带 CC 字幕或自动字幕，会直接整理成带时间戳的字幕稿；
  没有字幕的视频用 capture_frames.py + ocr_subtitles.py 做 L2 画面字幕 OCR。
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_meta  # noqa: E402
from platforms import PLATFORM_LABELS  # noqa: E402

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


def _save_douyin_note_images(raw_input: str, out_dir: str) -> None:
    """抖音图文走原有的 capture_note_images.py（要处理登录遮挡层与轮播 DOM）。"""
    cmd = [sys.executable, os.path.join(SCRIPTS_DIR, "capture_note_images.py"), raw_input,
           "--out", out_dir]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
    sys.stderr.write(p.stderr or "")
    if p.returncode != 0:
        raise RuntimeError("抖音图文取图失败：" + (p.stderr.strip().splitlines() or ["未知错误"])[-1])


def main():
    ap = argparse.ArgumentParser(description="读取作品内容（抖音 / 小红书 / 哔哩哔哩 / 快手 / X / YouTube）")
    ap.add_argument("input", help="分享链接、分享文本，或 B 站 BV 号")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--proxy", default=None,
                    help="代理地址（YouTube / X 直连用；不传时用环境变量 HTTPS_PROXY）")
    ap.add_argument("--save-images", metavar="DIR", help="把作品图片保存到该目录（图文笔记用）")
    args = ap.parse_args()

    try:
        data = fetch_meta.fetch(args.input, proxy=args.proxy)
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(1)

    plat = data["platform"]
    print(f"[info] 平台: {PLATFORM_LABELS.get(plat, plat)}　ID: {data['id']}　"
          f"类型: {data.get('content_type')}", file=sys.stderr)

    if args.save_images:
        try:
            if plat == "douyin" and data.get("content_type") == "note":
                _save_douyin_note_images(args.input, args.save_images)
                print(f"[done] 抖音图文图片 → {args.save_images}", file=sys.stderr)
            else:
                saved = fetch_meta.save_images(data, args.save_images, proxy=args.proxy)
                print(f"[done] {len(saved)} 张图 → {os.path.join(args.save_images, 'images')}",
                      file=sys.stderr)
        except Exception as e:
            print(f"[error] 图片保存失败：{e}", file=sys.stderr)
            sys.exit(1)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(fetch_meta.render_markdown(data), end="")


if __name__ == "__main__":
    main()
