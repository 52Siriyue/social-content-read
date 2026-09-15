"""抖音图文作品（/note/）取图 —— L2 的图文版本。

视频作品用 capture_frames.py 取帧；图文作品没有视频流，
正文在**轮播图片**里，这个脚本负责把图挖出来并按顺序命名。

用法：
    python capture_note_images.py "<分享文本或链接>" --out "<输出目录>"

输出：
    images/*.png          去重后的图片，按轮播顺序命名（note_01.png ...）
    images.json           原始抓取信息（URL / 显示尺寸 / 顺序）
    page.png              内容区截图（辅助排查）
    manifest.md           图片清单 + 标题/作者/互动数

⚠️ 两个必须知道的坑（都是实测踩出来的）：
  1. 图文的路径是 /note/，不是 /video/。用 /video/{id} 会打开一个不存在的
     视频页，抖音回落到推荐流 → 脚本会读到**别人的作品**（ID 对、内容错）。
  2. 桌面端图文页会弹登录框遮住内容，"关闭"坐标点击经常失效。
     本脚本用 JS 沿 DOM 向上找 position:fixed 的祖先节点直接隐藏，
     比点坐标可靠得多。
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from read_douyin import (  # noqa: E402
    UA_DESKTOP, MODAL_CLOSE_COORDS, extract_video_id, launch_browser,
)

# 沿 DOM 向上找 position:fixed 的祖先并隐藏 —— 比点坐标可靠
KILL_OVERLAY_JS = r"""() => {
  const nodes = Array.from(document.querySelectorAll('*'))
      .filter(e => e.children.length === 0 &&
                   /登录后免费畅享|扫码登录|验证码登录|登录后可查看/.test(e.textContent || ''));
  let hidden = 0;
  for (const n of nodes) {
    let cur = n, target = null;
    for (let i = 0; i < 12 && cur; i++) {
      if (getComputedStyle(cur).position === 'fixed') { target = cur; break; }
      cur = cur.parentElement;
    }
    if (target) { target.style.display = 'none'; hidden++; }
  }
  return hidden;
}"""

DUMP_JS = r"""() => {
  const out = [];
  const add = (src, kind) => {
    if (!src || src.startsWith('data:')) return;
    const clean = src.split('?')[0];
    out.push({src, key: clean, kind});
  };
  for (const im of document.querySelectorAll('img')) {
    const r = im.getBoundingClientRect();
    if (r.width < 200 && r.height < 200) continue;   // 过滤推荐位缩略图
    add(im.currentSrc || im.src, 'img');
  }
  for (const el of document.querySelectorAll('*')) {
    const bg = getComputedStyle(el).backgroundImage;
    if (bg && bg.startsWith('url(') && !bg.includes('data:')) {
      const r = el.getBoundingClientRect();
      if (r.width < 200 && r.height < 200) continue;
      add(bg.slice(5, -2), 'bg');
    }
  }
  return out;
}"""

META_JS = r"""() => {
  const mt = (sel) => {
    const e = document.querySelector(sel);
    return e ? (e.getAttribute('content') || '').trim() : '';
  };
  return {
    title: document.title || '',
    desc: mt('meta[name="description"]'),
    ogdesc: mt('meta[property="og:description"]'),
  };
}"""


async def grab(url: str, kind: str, out_dir: str, max_n: int) -> dict:
    from playwright.async_api import async_playwright
    shots_dir = os.path.join(out_dir, "images")
    os.makedirs(shots_dir, exist_ok=True)

    async with async_playwright() as p:
        browser, how = await launch_browser(p, prefer="auto", headless=True)
        print(f"[info] 浏览器: {how}", file=sys.stderr)
        try:
            ctx = await browser.new_context(user_agent=UA_DESKTOP,
                                            viewport={"width": 1600, "height": 1000})
            page = await ctx.new_page()
            try:  # 预热拿匿名 cookie（超时不致命）
                await page.goto("https://www.douyin.com/",
                                wait_until="domcontentloaded", timeout=25000)
                await asyncio.sleep(2)
            except Exception as e:
                print(f"[warn] 预热超时: {str(e)[:70]}", file=sys.stderr)

            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=25000)
            except Exception as e:
                print(f"[warn] 作品页加载超时: {str(e)[:70]}", file=sys.stderr)
            await asyncio.sleep(4)

            # 先试常规关闭（Escape + 坐标），再用 JS 兜底移除
            for _ in range(3):
                await page.keyboard.press("Escape")
                for x, y in MODAL_CLOSE_COORDS:
                    try:
                        await page.mouse.click(x, y)
                    except Exception:
                        pass
                await asyncio.sleep(0.8)
            hidden = await page.evaluate(KILL_OVERLAY_JS)
            print(f"[info] JS 移除遮挡层节点数: {hidden}", file=sys.stderr)
            await asyncio.sleep(2)

            final_url = page.url
            meta = await page.evaluate(META_JS)
            raw = await page.evaluate(DUMP_JS)
            await page.screenshot(path=os.path.join(out_dir, "page.png"))

            # 去重（同一张图会出现"模糊背景 + 原图"两份），保序
            seen, uniq = {}, []
            for it in raw:
                if it["key"] in seen:
                    continue
                seen[it["key"]] = True
                uniq.append(it)
            print(f"[info] 抓到 {len(raw)} 个图片引用 → 去重后 {len(uniq)} 张",
                  file=sys.stderr)

            # 下载
            import requests
            saved = []
            for i, it in enumerate(uniq[:max_n], 1):
                try:
                    r = requests.get(it["src"], headers={"User-Agent": UA_DESKTOP},
                                     timeout=25)
                    if r.status_code != 200 or len(r.content) < 3000:
                        continue
                    h = hashlib.md5(r.content).hexdigest()
                    if any(s["md5"] == h for s in saved):   # 内容级去重
                        continue
                    fp = os.path.join(shots_dir, f"note_{i:02d}.png")
                    _save_as_png(r.content, fp)
                    saved.append({"file": os.path.join("images", f"note_{i:02d}.png"),
                                  "src": it["src"], "md5": h,
                                  "bytes": len(r.content), "kind": it["kind"]})
                except Exception as e:
                    print(f"  [{i}] 下载失败: {str(e)[:60]}", file=sys.stderr)

            return {"final_url": final_url, "meta": meta, "images": saved}
        finally:
            await browser.close()


def _save_as_png(content: bytes, path: str):
    """抖音图片实际是 webp，扩展名不可信 —— 统一转 PNG 后再落盘。"""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(content))
        im.convert("RGB").save(path)
    except Exception:
        with open(path, "wb") as f:
            f.write(content)


def main():
    ap = argparse.ArgumentParser(description="抓取抖音图文作品的轮播图片")
    ap.add_argument("input", help="抖音分享文本或链接")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--max", type=int, default=20, help="最多下载几张（默认 20）")
    args = ap.parse_args()

    wid, kind = extract_video_id(args.input)
    if kind != "note":
        print(f"[warn] 解析结果不是图文作品（kind={kind}）——"
              f"视频请改用 capture_frames.py", file=sys.stderr)
    url = f"https://www.douyin.com/note/{wid}"
    print(f"[info] 图文 ID: {wid}", file=sys.stderr)

    os.makedirs(args.out, exist_ok=True)
    res = asyncio.run(grab(url, kind, args.out, args.max))

    # 身份校验：ID 不在最终 URL → 页面被回落，内容不可信
    if wid not in res["final_url"]:
        print(f"[error] 身份校验失败：目标 {wid}，页面停在 {res['final_url']}",
              file=sys.stderr)
        print("[error] 抓到的图很可能是别的作品，请检查链接是否失效 / 需要登录",
              file=sys.stderr)

    with open(os.path.join(args.out, "images.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    lines = ["# 图文作品素材清单", "",
             f"- 最终 URL：{res['final_url']}",
             f"- 页面标题：{res['meta'].get('title', '')}"]
    desc = res["meta"].get("desc") or res["meta"].get("ogdesc") or ""
    if desc:
        lines.append(f"- 元描述：{desc}")
    lines += ["", f"共 {len(res['images'])} 张（已去重）：", ""]
    for it in res["images"]:
        lines.append(f"- `{it['file']}`　{it['bytes']} bytes")
    with open(os.path.join(args.out, "manifest.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"\n[done] {len(res['images'])} 张图 → {args.out}")
    for it in res["images"]:
        print(f"    {it['file']}")


if __name__ == "__main__":
    main()
