"""公众号写稿排版与草稿工具（通用版）。

命令：
  python gzh.py check                          测试接口能不能连通（白名单、AppSecret 是否正确）
  python gzh.py lint  稿.md                    查稿子里的禁用标点（可在 config.json 的 banned 里改）
  python gzh.py html  稿.md                    出本地排版预览 HTML
  python gzh.py add   头条.md 封面.jpg [次条.md 封面.jpg ...]
                                               新建草稿（一篇或头条加次条组合），读回图片数和预览链接
  python gzh.py list                           列草稿箱标题

只建草稿：不调用发表、群发、定时接口。群发在公众号后台做，扫码由号主本人。

配置：~/.config/gzh/config.json（不要放进代码仓库）
  {"appid": "wx...", "secret": "...", "author": "你的名字",
   "footer": "文末一段介绍（可空）", "motto": "文末固定一句（可空）", "banned": ["——"]}
本机公网 IP 要先加进公众号后台「设置与开发 → 基本配置 → IP 白名单」。
"""
import html, json, os, re, sys, tempfile, time

import requests

API = "https://api.weixin.qq.com/cgi-bin/"
CFG_PATH = os.path.expanduser(os.environ.get("GZH_CONFIG", "~/.config/gzh/config.json"))


def cfg():
    with open(CFG_PATH, encoding="utf-8") as f:
        return json.load(f)


_TOKEN = {}


def token():
    if _TOKEN.get("exp", 0) > time.time():
        return _TOKEN["t"]
    c = cfg()
    r = requests.post(API + "stable_token", json={"grant_type": "client_credential", "appid": c["appid"], "secret": c["secret"]}, timeout=20).json()
    if "access_token" not in r:
        raise SystemExit(f"拿不到 access_token：{r}（40164 = IP 不在白名单；40125 = AppSecret 不对）")
    _TOKEN.update(t=r["access_token"], exp=time.time() + r["expires_in"] - 300)
    return _TOKEN["t"]


def call(path, body):
    r = requests.post(API + path, params={"access_token": token()}, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), timeout=60).json()
    if r.get("errcode"):
        raise SystemExit(f"{path} 失败：{r}")
    return r


def upload(path, kind):
    """kind=img 正文图片（返回 url）；kind=thumb 封面（返回 media_id）。失败重试 3 次。"""
    url = API + ("media/uploadimg" if kind == "img" else "material/add_material")
    params = {"access_token": token()} if kind == "img" else {"access_token": token(), "type": "image"}
    for k in range(4):
        try:
            with open(path, "rb") as fh:
                r = requests.post(url, params=params, files={"media": (os.path.basename(path), fh, "image/jpeg")}, timeout=90).json()
            if r.get("errcode"):
                raise RuntimeError(r)
            return r["url"] if kind == "img" else r["media_id"]
        except Exception:
            if k == 3:
                raise
            time.sleep(5 * (k + 1))


def shrink(src, max_w=1080, max_h=1440):
    """压到 900KB 以内（超过约 1MB 微信会断开连接）。"""
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    im.thumbnail((max_w, max_h), Image.LANCZOS)
    out = os.path.join(tempfile.gettempdir(), f"gzh_{abs(hash(src)) % 10**8}.jpg")
    for q in (86, 78, 70, 60, 50):
        im.save(out, quality=q)
        if os.path.getsize(out) < 900 * 1024:
            break
    return out, im.size


# ---------- 排版 ----------
S_P = "margin:0 0 18px;font-size:16px;line-height:1.9;letter-spacing:.04em;color:#333;text-align:justify;"
S_LEAD = "margin:6px 0 30px;padding:16px 18px;border-radius:8px;background:#f6f6f6;font-size:14px;line-height:1.85;color:#666;"
S_H2 = "margin:40px 0 18px;padding:10px 14px;border-left:5px solid #2f6f62;background:#f2f7f5;font-size:18px;font-weight:700;color:#222;"
S_NUM = "margin-right:10px;font-size:22px;font-weight:800;color:#2f6f62;font-family:Georgia,serif;"
S_CALL = "margin:22px 0;padding:16px 18px;border:1px dashed #9cc3b8;border-radius:6px;background:#f7fbfa;font-size:16px;line-height:1.85;font-weight:700;color:#24584e;text-align:center;"
S_FIG = "margin:24px 0;"
S_CAP = "margin:8px 0 0;font-size:12px;color:#888;text-align:center;"
S_END = "margin:36px 0 0;padding:20px;border-top:1px solid #e5e5e5;font-size:14px;line-height:1.9;color:#555;"


def parse(md):
    title = md.splitlines()[0].lstrip("# ").strip()
    m = re.search(r"^摘要：(.+)$", md, re.M)
    body = md.split("\n---", 1)[1] if "\n---" in md else md
    return title, (m.group(1).strip() if m else ""), body.strip()


def inline(s):
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html.escape(s, quote=False))


def to_html(md, base_dir, upload_images=True):
    c = cfg() if os.path.exists(CFG_PATH) else {}
    title, digest, body = parse(md)
    parts = [f'<section style="{S_LEAD}">{html.escape(digest)}</section>'] if digest else []
    n, imgs = 0, 0
    for blk in re.split(r"\n\s*\n", body):
        blk = blk.strip()
        if not blk:
            continue
        m = re.fullmatch(r"!\[(.*)\]\((.+)\)", blk)
        if m:
            cap, p = m.groups()
            p = p if os.path.isabs(p) else os.path.join(base_dir, p)
            small, (w, h) = shrink(p)
            src = upload(small, "img") if upload_images else "file://" + small
            parts.append(f'<section style="{S_FIG}"><img src="{src}" data-ratio="{h / w:.4f}" data-w="{w}" style="display:block;width:100%;height:auto;border-radius:6px;" />'
                         + (f'<p style="{S_CAP}">{html.escape(cap)}</p>' if cap else "") + "</section>")
            imgs += 1
        elif blk.startswith("## "):
            n += 1
            parts.append(f'<h2 style="{S_H2}"><span style="{S_NUM}">{n:02d}</span>{html.escape(blk[3:].strip())}</h2>')
        elif blk.startswith("> "):
            parts.append(f'<section style="{S_CALL}">{inline(blk[2:].replace(chr(10), ""))}</section>')
        else:
            parts.append(f'<p style="{S_P}">{inline(blk.replace(chr(10), ""))}</p>')
    if c.get("motto"):
        parts.append(f'<p style="{S_CALL}">{html.escape(c["motto"])}</p>')
    if c.get("footer"):
        parts.append(f'<section style="{S_END}">{html.escape(c["footer"])}</section>')
    return title, digest, "\n".join(parts), imgs


def lint(md):
    banned = (cfg().get("banned") if os.path.exists(CFG_PATH) else None) or []
    return [(i, b, line[:50]) for i, line in enumerate(md.splitlines(), 1) for b in banned if b in line]


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "check":
        token(); print("接口连通 ✓"); return
    if cmd == "lint":
        probs = lint(open(args[0], encoding="utf-8").read())
        for p in probs:
            print(p)
        print("问题", len(probs)); return
    if cmd == "html":
        md = open(args[0], encoding="utf-8").read()
        title, _, content, _ = to_html(md, os.path.dirname(os.path.abspath(args[0])), upload_images=False)
        out = os.path.splitext(args[0])[0] + "_预览.html"
        open(out, "w", encoding="utf-8").write(f"<meta charset=utf-8><div style='max-width:600px;margin:auto'><h1>{html.escape(title)}</h1>{content}</div>")
        print(out); return
    if cmd == "add":
        arts, want = [], []
        for k in range(0, len(args), 2):
            md = open(args[k], encoding="utf-8").read()
            if lint(md):
                raise SystemExit(f"{args[k]} 有禁用标点，先跑 lint 改掉")
            title, digest, content, imgs = to_html(md, os.path.dirname(os.path.abspath(args[k])))
            cover, _ = shrink(args[k + 1], 1440, 1440)
            arts.append({"title": title, "author": cfg().get("author", ""), "digest": digest[:120], "content": content,
                         "thumb_media_id": upload(cover, "thumb"), "need_open_comment": 1, "only_fans_can_comment": 0})
            want.append(imgs)
        mid = call("draft/add", {"articles": arts})["media_id"]
        items = call("draft/get", {"media_id": mid})["news_item"]
        for g, w in zip(items, want):
            got = g["content"].count("<img")
            print(f"{'✓' if got == w else '✗'} {g['title']}  图 {got}/{w}  预览 {g.get('url', '')}")
        print("草稿 media_id:", mid); return
    if cmd == "list":
        off = 0
        while True:
            d = call("draft/batchget", {"offset": off, "count": 20, "no_content": 1})
            for it in d.get("item", []):
                print(" | ".join(n["title"] for n in it["content"]["news_item"]))
            off += len(d.get("item", []))
            if not d.get("item") or off >= d["total_count"]:
                return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
