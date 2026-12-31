#!/usr/bin/env python3
"""自动翻译层：把抓到的外文内容翻译成中文（默认 zh-CN），也支持译成其它语言。

三个免密钥引擎，按可用性自动降级：
    google    clients5.google.com 的 dict-chrome-ex 接口，批量快，国内要代理
    bing      cn.bing.com 翻译页令牌 + ttranslatev3，国内可直连，保留换行
    mymemory  api.mymemory.translated.net，直连兜底，匿名额度有限

对外接口：
    Translator(target, proxy).translate_docs(list[str]) -> list[str]
    translate_data(data, target, proxy, force) -> dict | None   直接改写 L1 数据里的 translation 字段

只翻译标题、正文、章节、字幕、评论等文本字段，原字段一律保留不动，
译文放在 data["translation"] 下，由 fetch_meta.render_markdown 决定怎么展示。
"""
from __future__ import annotations

import argparse
import re
import sys
import time

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_CJK = re.compile(r"[\u4e00-\u9fff]")
_KANA = re.compile(r"[\u3040-\u30ff]")
_HANGUL = re.compile(r"[\uac00-\ud7af]")
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_ARABIC = re.compile(r"[\u0600-\u06ff]")
_LATIN = re.compile(r"[A-Za-z]")
_URL = re.compile(r"https?://\S+")

LANG_LABELS = {
    "zh-CN": "简体中文", "zh-TW": "繁体中文", "en": "英文", "ja": "日文", "ko": "韩文",
    "fr": "法文", "de": "德文", "es": "西班牙文", "ru": "俄文", "pt": "葡萄牙文",
}

_TARGET_ALIASES = {
    "zh": "zh-CN", "zh-cn": "zh-CN", "zh-hans": "zh-CN", "zh-sg": "zh-CN", "chs": "zh-CN",
    "中文": "zh-CN", "简体中文": "zh-CN", "chinese": "zh-CN",
    "zh-tw": "zh-TW", "zh-hant": "zh-TW", "zh-hk": "zh-TW", "cht": "zh-TW", "繁体中文": "zh-TW",
    "en": "en", "en-us": "en", "en-gb": "en", "english": "en", "英文": "en",
    "ja": "ja", "jp": "ja", "japanese": "ja", "日文": "ja", "日语": "ja",
    "ko": "ko", "kr": "ko", "korean": "ko", "韩文": "ko", "韩语": "ko",
    "fr": "fr", "de": "de", "es": "es", "ru": "ru", "pt": "pt",
}


class EngineError(RuntimeError):
    pass


def normalize_target(target: str | None) -> str:
    t = (target or "zh-CN").strip()
    return _TARGET_ALIASES.get(t.lower().replace("_", "-"), t)


def lang_label(target: str) -> str:
    return LANG_LABELS.get(normalize_target(target), target)


def lang_family(target: str) -> str:
    t = normalize_target(target).lower()
    if t.startswith("zh"):
        return "zh"
    return t.split("-")[0]


def guess_lang(text: str) -> str:
    """按字符类别粗判语种，只用于决定要不要翻译和 MyMemory 的源语言。"""
    if not text or not text.strip():
        return ""
    t = _URL.sub(" ", text)
    cjk = len(_CJK.findall(t))
    kana = len(_KANA.findall(t))
    hangul = len(_HANGUL.findall(t))
    cyr = len(_CYRILLIC.findall(t))
    ara = len(_ARABIC.findall(t))
    latin = len(_LATIN.findall(t))
    if kana >= 2 and (kana + cjk) >= 2:
        return "ja"
    if hangul >= 2:
        return "ko"
    if cyr >= 2 and cyr >= latin:
        return "ru"
    if ara >= 2 and ara >= latin:
        return "ar"
    if cjk >= 1 and cjk * 2 >= latin:
        return "zh"
    if latin >= 2:
        return "en"
    return "zh" if cjk else ""


def _is_cjk_target(target: str) -> bool:
    return lang_family(target) in ("zh", "ja")


def _split_long_line(line: str, limit: int) -> list[str]:
    """长行按句子边界切块，单句仍然超长时硬切。"""
    if len(line) <= limit:
        return [line]
    parts, buf = [], ""
    for piece in re.split(r"(?<=[.!?。！？；;])\s*", line):
        if not piece.strip():
            continue
        if buf and len(buf) + len(piece) + 1 > limit:
            parts.append(buf)
            buf = piece.strip()
        else:
            buf = (buf + " " + piece).strip() if buf else piece.strip()
    if buf:
        parts.append(buf)
    out: list[str] = []
    for p in parts:
        if len(p) <= limit:
            out.append(p)
        else:
            out.extend(p[i:i + limit] for i in range(0, len(p), limit))
    return out


def _make_session(proxy: str | None) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
        s.trust_env = False
    return s


def _post_with_fallback(session_factory, fn):
    """无显式代理时先按环境变量走，失败再强制直连重试一次。"""
    try:
        return fn(session_factory(use_env=True))
    except Exception as e:
        try:
            return fn(session_factory(use_env=False))
        except Exception:
            raise e


# --------------------------------------------------------------------------- #
# 引擎：Bing（cn.bing.com，国内直连）
# --------------------------------------------------------------------------- #
class BingEngine:
    name = "bing"
    label = "Bing"
    max_line = 1500
    max_items = 25
    max_chars = 1200
    _TO = {"zh-CN": "zh-Hans", "zh-TW": "zh-Hant"}

    def __init__(self, proxy: str | None = None):
        self.proxy = proxy
        self._sessions: dict[bool, requests.Session] = {}
        self._auth: dict[bool, tuple] = {}

    def _session(self, use_env: bool) -> requests.Session:
        if use_env not in self._sessions:
            s = _make_session(self.proxy)
            if not self.proxy and not use_env:
                s.trust_env = False
            self._sessions[use_env] = s
        return self._sessions[use_env]

    def _token(self, use_env: bool, force: bool = False) -> tuple[str, str, str, str]:
        s = self._session(use_env)
        auth = self._auth.get(use_env)
        if auth and not force and time.time() - auth[4] < 20 * 60:
            return auth[:4]
        r = s.get("https://cn.bing.com/translator", timeout=20)
        t = r.text
        ig = re.search(r'IG:"([^"]+)"', t)
        iid = re.search(r'data-iid="([^"]+)"', t)
        ab = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^")]+)",(\d+)', t)
        if not (ig and iid and ab):
            raise EngineError(f"Bing 翻译页没有返回令牌（HTTP {r.status_code}）")
        auth = (ig.group(1), iid.group(1), ab.group(1), ab.group(2), time.time())
        self._auth[use_env] = auth
        return auth[:4]

    def _request(self, texts: list[str], target: str) -> tuple[list[str], str]:
        to = self._TO.get(normalize_target(target), normalize_target(target))
        use_env = self.proxy is None
        last_err: Exception | None = None
        for attempt in (0, 1):
            try:
                ig, iid, key, token = self._token(use_env, force=bool(attempt))
                s = self._session(use_env)
                r = s.post(
                    f"https://cn.bing.com/ttranslatev3?isVertical=1&IG={ig}&IID={iid}",
                    data={"fromLang": "auto-detect", "text": "\n".join(texts), "to": to,
                          "token": token, "key": key},
                    headers={"Referer": "https://cn.bing.com/translator"}, timeout=40)
                if r.status_code != 200 or not r.text.strip():
                    raise EngineError(f"Bing 接口返回空（HTTP {r.status_code}）")
                j = r.json()
                item = j[0] if isinstance(j, list) and j else {}
                trans = item.get("translations") or []
                if not trans:
                    raise EngineError(f"Bing 返回结构异常：{str(j)[:120]}")
                out = (trans[0].get("text") or "").strip()
                det = ((item.get("detectedLanguage") or {}).get("language") or "")
                lines = out.split("\n")
                if len(lines) == len(texts):
                    return lines, det
                if len(texts) == 1:
                    return [out], det
                # 换行数量对不上时宁可拆小重试，也不能错位
                mid = len(texts) // 2
                a, d1 = self._request(texts[:mid], target)
                b, d2 = self._request(texts[mid:], target)
                return a + b, d1 or d2
            except Exception as e:
                last_err = e
                if self.proxy:
                    break
        raise last_err if last_err else EngineError("Bing 翻译失败")

    def translate_lines(self, lines: list[str], target: str) -> tuple[list[str], str]:
        out = [""] * len(lines)
        detected = ""
        short_idx: list[int] = []
        for i, ln in enumerate(lines):
            if len(ln) > self.max_line:
                chunks = _split_long_line(ln, 1000)
                pieces = []
                for c in chunks:
                    res, det = self._request([c], target)
                    pieces.append(res[0])
                    detected = detected or det
                out[i] = ("" if _is_cjk_target(target) else " ").join(pieces)
            else:
                short_idx.append(i)
        batch: list[int] = []
        size = 0
        for i in short_idx:
            n = len(lines[i]) + 1
            if batch and (len(batch) >= self.max_items or size + n > self.max_chars):
                res, det = self._request([lines[k] for k in batch], target)
                for k, txt in zip(batch, res):
                    out[k] = txt
                detected = detected or det
                batch, size = [], 0
            batch.append(i)
            size += n
        if batch:
            res, det = self._request([lines[k] for k in batch], target)
            for k, txt in zip(batch, res):
                out[k] = txt
            detected = detected or det
        return out, detected


# --------------------------------------------------------------------------- #
# 引擎：Google（clients5，需要代理）
# --------------------------------------------------------------------------- #
class GoogleEngine:
    name = "google"
    label = "Google"
    max_line = 500
    max_items = 30
    max_chars = 2500
    _TO = {"zh-CN": "zh-CN", "zh-TW": "zh-TW"}

    def __init__(self, proxy: str | None = None):
        self.s = _make_session(proxy)
        self.proxy = proxy

    def _request(self, texts: list[str], target: str) -> tuple[list[str], str]:
        tl = self._TO.get(normalize_target(target), normalize_target(target))
        params = [("client", "dict-chrome-ex"), ("sl", "auto"), ("tl", tl)]
        params += [("q", t) for t in texts]
        r = self.s.get("https://clients5.google.com/translate_a/t", params=params, timeout=30)
        if r.status_code != 200:
            raise EngineError(f"Google 接口 HTTP {r.status_code}")
        try:
            j = r.json()
        except Exception:
            raise EngineError(f"Google 返回非 JSON：{r.text[:80]}")
        if not isinstance(j, list):
            raise EngineError(f"Google 返回结构异常：{str(j)[:100]}")
        outs, detected = [], ""
        for it in j:
            if isinstance(it, list) and it:
                outs.append(str(it[0] or ""))
                if len(it) > 1 and not detected:
                    detected = str(it[1] or "")
            elif isinstance(it, str):
                outs.append(it)
            else:
                outs.append("")
        if len(outs) != len(texts):
            raise EngineError(f"Google 返回条数不符（{len(outs)} != {len(texts)}）")
        return outs, detected

    def translate_lines(self, lines: list[str], target: str) -> tuple[list[str], str]:
        out = [""] * len(lines)
        detected = ""
        short_idx: list[int] = []
        for i, ln in enumerate(lines):
            if len(ln) > self.max_line:
                pieces = []
                for c in _split_long_line(ln, 450):
                    res, det = self._request([c], target)
                    pieces.append(res[0])
                    detected = detected or det
                out[i] = ("" if _is_cjk_target(target) else " ").join(pieces)
            else:
                short_idx.append(i)
        batch: list[int] = []
        size = 0
        for i in short_idx:
            n = len(lines[i]) + 1
            if batch and (len(batch) >= self.max_items or size + n > self.max_chars):
                res, det = self._request([lines[k] for k in batch], target)
                for k, txt in zip(batch, res):
                    out[k] = txt
                detected = detected or det
                batch, size = [], 0
            batch.append(i)
            size += n
        if batch:
            res, det = self._request([lines[k] for k in batch], target)
            for k, txt in zip(batch, res):
                out[k] = txt
            detected = detected or det
        return out, detected


# --------------------------------------------------------------------------- #
# 引擎：MyMemory（直连兜底，匿名额度小）
# --------------------------------------------------------------------------- #
class MyMemoryEngine:
    name = "mymemory"
    label = "MyMemory"
    max_line = 400
    max_chars = 450
    _SRC = {"ja": "ja-JP", "ko": "ko-KR", "zh": "zh-CN", "en": "en-GB", "ru": "ru-RU"}

    def __init__(self, proxy: str | None = None):
        self.s = _make_session(proxy)
        self.proxy = proxy

    def _one(self, text: str, target: str) -> tuple[str, str]:
        src = guess_lang(text) or "en"
        src_code = self._SRC.get(src, src)
        tgt = normalize_target(target)
        if src == "zh" and lang_family(tgt) == "zh":
            return text, "zh-CN"
        use_env = self.proxy is None
        last_err: Exception | None = None
        for env in ([True] if self.proxy else [True, False]):
            s = self.s if env else _make_session(None)
            if not env:
                s.trust_env = False
            try:
                r = s.get("https://api.mymemory.translated.net/get",
                          params={"q": text, "langpair": f"{src_code}|{tgt}"}, timeout=25)
                j = r.json()
                t = ((j.get("responseData") or {}).get("translatedText") or "").strip()
                if j.get("responseStatus") not in (200, "200") or not t:
                    raise EngineError(f"MyMemory 返回异常：{str(j)[:100]}")
                if "MYMEMORY WARNING" in t.upper():
                    raise EngineError("MyMemory 今日匿名额度已用完")
                return t, src_code
            except Exception as e:
                last_err = e
        raise last_err if last_err else EngineError("MyMemory 翻译失败")

    def translate_lines(self, lines: list[str], target: str) -> tuple[list[str], str]:
        out = [""] * len(lines)
        detected = ""
        for i, ln in enumerate(lines):
            chunks = _split_long_line(ln, self.max_line)
            pieces = []
            for c in chunks:
                txt, det = self._one(c, target)
                pieces.append(txt)
                detected = detected or det
            out[i] = ("" if _is_cjk_target(target) else " ").join(pieces)
        return out, detected


_ENGINES = {"google": GoogleEngine, "bing": BingEngine, "mymemory": MyMemoryEngine}


# --------------------------------------------------------------------------- #
# 调度器：多行文档 → 行批次 → 引擎 → 还原多行文档
# --------------------------------------------------------------------------- #
class Translator:
    def __init__(self, target: str = "zh-CN", proxy: str | None = None,
                 engine: str | None = None):
        self.target = normalize_target(target)
        self.proxy = proxy
        self.force_engine = engine
        self.engine_used = ""
        self.detected = ""
        self.errors: list[str] = []

    def _candidates(self):
        if self.force_engine:
            cls = _ENGINES.get(self.force_engine)
            if not cls:
                raise ValueError(f"未知翻译引擎：{self.force_engine}，可选 {list(_ENGINES)}")
            return [cls(self.proxy)]
        order = ["google", "bing", "mymemory"] if self.proxy else ["bing", "mymemory"]
        return [_ENGINES[n](self.proxy) for n in order]

    def translate_docs(self, docs: list[str]) -> list[str]:
        """翻译若干段文本（可含换行），返回等长译文列表，空串原样返回。"""
        if not docs:
            return []
        split_docs = [d.split("\n") for d in docs]
        flat: list[str] = []
        slots: list[list[tuple[int, int] | None]] = []   # 每篇每行在 flat 里的下标，空行为 None
        for lines in split_docs:
            slot: list[tuple[int, int] | None] = []
            for ln in lines:
                if ln.strip():
                    slot.append((len(flat), 0))
                    flat.append(ln)
                else:
                    slot.append(None)
            slots.append(slot)
        if not flat:
            return [d for d in docs]
        last_err = ""
        for eng in self._candidates():
            try:
                # 用实际行文本长度去重建 slot（前面只存了占位）
                lines_out, det = eng.translate_lines(flat, self.target)
                if len(lines_out) != len(flat):
                    raise EngineError("译文行数与原文不符")
                self.engine_used = eng.label
                self.detected = det or self.detected
                result: list[str] = []
                pos = 0
                for slot in slots:
                    parts = []
                    for s in slot:
                        if s is None:
                            parts.append("")
                        else:
                            parts.append(lines_out[pos])
                            pos += 1
                    result.append("\n".join(parts))
                return result
            except Exception as e:
                last_err = f"{eng.label}: {str(e)[:120]}"
                self.errors.append(last_err)
        raise RuntimeError("翻译失败，所有引擎都不可用：" + "；".join(self.errors or [last_err]))


# --------------------------------------------------------------------------- #
# L1 数据翻译
# --------------------------------------------------------------------------- #
def _needs_translation(text: str, target: str, force: bool) -> bool:
    if not text or not text.strip():
        return False
    if force:
        return True
    g = guess_lang(text)
    if not g:
        return False
    return g != lang_family(target)


def translate_data(data: dict, target: str = "zh-CN", proxy: str | None = None,
                   force: bool = False) -> dict | None:
    """把 data 里的文本字段翻译到 target，写入 data['translation']。

    字段本身已是目标语言（或纯符号 / 空）时跳过该字段；所有字段都跳过时
    不写 translation，返回 None。翻译引擎全部失败时抛 RuntimeError。
    """
    target = normalize_target(target)
    jobs: list[tuple[str, ...]] = []      # 定位路径
    docs: list[str] = []

    def add(*path, text):
        if _needs_translation(text, target, force):
            jobs.append(path)
            docs.append(text)

    add("title", text=data.get("title") or "")
    add("desc", text=data.get("desc") or "")
    add("official_summary", text=data.get("official_summary") or "")
    add("quote_text", text=data.get("quote_text") or "")

    chapters = data.get("chapters") or []
    for i, c in enumerate(chapters):
        add("chapters", i, "name", text=c.get("name") or "")
        add("chapters", i, "desc", text=c.get("desc") or "")

    tr = data.get("transcript") or {}
    segments = tr.get("segments") or []
    for i, sg in enumerate(segments):
        add("transcript", i, text=sg.get("text") or "")

    comments = data.get("comments") or []
    for i, c in enumerate(comments):
        add("comments", i, text=c.get("text") or "")

    if not docs:
        return None

    translator = Translator(target=target, proxy=proxy)
    outs = translator.translate_docs(docs)

    tn: dict = {"target": target, "engine": translator.engine_used,
                "detected": translator.detected or "", "title": "", "desc": "",
                "official_summary": "", "quote_text": ""}
    if chapters:
        tn["chapters"] = [dict(c) for c in chapters]
        for c in tn["chapters"]:
            c.setdefault("name", "")
            c.setdefault("desc", "")
    if segments:
        tn["transcript"] = {"segments": [{"t": sg.get("t", 0), "text": sg.get("text", "")}
                                         for sg in segments]}
    if comments:
        tn["comments"] = [{"author": c.get("author", ""), "text": c.get("text", "")}
                          for c in comments]

    for path, txt in zip(jobs, outs):
        if path[0] in ("title", "desc", "official_summary", "quote_text"):
            tn[path[0]] = txt
        elif path[0] == "chapters":
            tn["chapters"][path[1]][path[2]] = txt
        elif path[0] == "transcript":
            tn["transcript"]["segments"][path[1]]["text"] = txt
        elif path[0] == "comments":
            tn["comments"][path[1]]["text"] = txt

    data["translation"] = tn
    return tn


# --------------------------------------------------------------------------- #
# 命令行：直接翻译一段文字或文件里的内容
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="把文字自动翻译成目标语言（默认简体中文）")
    ap.add_argument("text", nargs="?", help="要翻译的文字；传 - 表示从标准输入读取")
    ap.add_argument("--to", default="zh-CN", help="目标语言，默认 zh-CN")
    ap.add_argument("--proxy", default=None, help="代理地址；不传时海外引擎按环境变量")
    ap.add_argument("--engine", default=None, choices=list(_ENGINES), help="指定引擎")
    args = ap.parse_args()

    src = args.text
    if src == "-":
        src = sys.stdin.read()
    if not src:
        ap.error("请提供要翻译的文字，或用 - 从标准输入读取")
    try:
        tr = Translator(target=args.to, proxy=args.proxy, engine=args.engine)
        out = tr.translate_docs([src])[0]
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(1)
    print(f"[info] {tr.detected or '自动'} → {normalize_target(args.to)}（{tr.engine_used}）",
          file=sys.stderr)
    print(out)


if __name__ == "__main__":
    main()
