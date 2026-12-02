"""公众号草稿箱改稿与备份工具（通用版，适合班级号、社群号、协会号）。

命令：
  python gaigao.py list                       列草稿箱，刷新 文章总表.json
  python gaigao.py probe  <media_id>          改稿前必测：能不能用接口改（editable / locked / cover_broken）
  python gaigao.py edit   job.json            测 → 文字替换 → 读回核对 → 自动备份这一篇
  python gaigao.py backup [media_id ...]      导出备份到本地文件夹（不给 id 就全量）

边界：只用 draft/get、draft/batchget、draft/update、material/get_material。
绝不新建草稿、不发表、不群发、不上传新素材。

job.json 例子：
  {"media_id": "xxxx",
   "replacements": [{"before": "C队的张三，", "after": "C队的张三、李四，", "count": 1},
                    {"field": "title", "before": "王小明", "after": "王晓明", "count": 1}]}
count 是预期出现次数，不一致就停；before 要选足够长、只出现在目标位置的原句。

配置：~/.config/gzh/config.json  {"appid": "...", "secret": "...", "backup_dir": "~/公众号备份"}
"""
import hashlib, html, json, os, re, sys, time
from pathlib import Path

import requests

API = "https://api.weixin.qq.com/cgi-bin/"
CFG = json.load(open(os.path.expanduser(os.environ.get("GZH_CONFIG", "~/.config/gzh/config.json")), encoding="utf-8"))
HERE = Path(__file__).resolve().parent
LEDGER = HERE / "文章总表.json"
FIELDS = ("title", "author", "digest", "content", "content_source_url", "thumb_media_id", "need_open_comment", "only_fans_can_comment")
_T = {}


def token():
    if _T.get("exp", 0) < time.time():
        r = requests.post(API + "stable_token", json={"grant_type": "client_credential", "appid": CFG["appid"], "secret": CFG["secret"]}, timeout=20).json()
        if "access_token" not in r:
            raise SystemExit(f"拿不到 access_token：{r}（40164 = IP 不在白名单）")
        _T.update(t=r["access_token"], exp=time.time() + r["expires_in"] - 300)
    return _T["t"]


def call(path, body, raise_err=True):
    r = requests.post(API + path, params={"access_token": token()}, data=json.dumps(body, ensure_ascii=False).encode(), timeout=60).json()
    if r.get("errcode") and raise_err:
        raise SystemExit(f"{path} 失败：{r}")
    return r


def get(mid):
    items = call("draft/get", {"media_id": mid})["news_item"]
    if len(items) != 1:
        raise SystemExit("这个工具只改单篇草稿；多篇组合请在后台改")
    return items[0]


def fp(n):
    return hashlib.sha256(json.dumps({k: n.get(k) for k in FIELDS}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def text_sig(s):
    return hashlib.sha256(re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", html.unescape(s))).encode()).hexdigest()


def cover_err(mid):
    if not mid:
        return "empty"
    r = requests.post(API + "material/get_material", params={"access_token": token()}, json={"media_id": mid}, timeout=60)
    return None if not r.content.startswith(b"{") else r.json().get("errcode")


def update(mid, n, title, content):
    p = {k: n[k] for k in FIELDS if k in n}
    p.update(title=title, content=content.replace("data-src=", "src="))
    for cr in n.get("cover_info", {}).get("crop_percent_list", []):
        p["pic_crop_235_1" if cr["ratio"] == "2.35_1" else "pic_crop_1_1"] = "_".join(cr[k] for k in ("x1", "y1", "x2", "y2"))
    r = call("draft/update", {"media_id": mid, "index": 0, "articles": p}, raise_err=False)
    return str(r["errcode"]) if r.get("errcode") else None


ADVICE = {"locked": "草稿被锁（多半后台人工改过或排了定时）：别再用接口试，把“第几节、原句、改成什么”交给管理员在后台改；排了定时要先取消。",
          "cover_broken": "封面引用失效（多半后台换过封面）：本工具不传新素材，请管理员在后台重新选一次封面，或直接后台改。"}


def probe(mid):
    n = get(mid)
    if cover_err(n.get("thumb_media_id")) is not None:
        return "cover_broken", n
    code = update(mid, n, n["title"], n["content"])  # 正文不变的空改
    return {None: "editable", "53407": "locked", "40007": "cover_broken"}.get(code, f"error {code}"), n


def backup(mids=None):
    rows, off = [], 0
    while True:
        d = call("draft/batchget", {"offset": off, "count": 20, "no_content": 0})
        rows += d.get("item", []); off += len(d.get("item", []))
        if not d.get("item") or off >= d["total_count"]:
            break
    if mids:
        rows = [r for r in rows if r["media_id"] in mids]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = Path(os.path.expanduser(CFG.get("backup_dir", "~/公众号备份"))) / stamp
    for it in rows:
        a = it["content"]["news_item"][0]
        p = root / (time.strftime("%Y%m%d", time.localtime(it["update_time"])) + "_" + re.sub(r'[\\/:*?"<>|\s]+', "_", a["title"])[:50])
        (p / "图片").mkdir(parents=True, exist_ok=True)
        body = local = a["content"]
        for i, u in enumerate(dict.fromkeys(re.findall(r'(?:data-src|src)="(https?://mmbiz[^"]+)"', body)), 1):
            try:
                c = requests.get(html.unescape(u).replace("http://", "https://"), timeout=30).content
                (p / "图片" / f"{i:02d}.jpg").write_bytes(c); local = local.replace(u, f"图片/{i:02d}.jpg")
            except Exception:
                pass
        (p / "文章.html").write_text(f"<meta charset=utf-8><div style='max-width:640px;margin:auto'><h1>{html.escape(a['title'])}</h1>{local.replace('data-src=', 'src=')}</div>", encoding="utf-8")
        txt = re.sub(r"\n\s*\n+", "\n\n", html.unescape(re.sub(r"<[^>]+>", "\n", body))).strip()
        (p / "正文.txt").write_text(a["title"] + "\n\n" + txt, encoding="utf-8")
        (p / "信息.json").write_text(json.dumps({"title": a["title"], "author": a.get("author"), "media_id": it["media_id"]}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已备份 {len(rows)} 篇到 {root}")
    return root


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "list":
        rows, off = [], 0
        while True:
            d = call("draft/batchget", {"offset": off, "count": 20, "no_content": 1})
            for it in d.get("item", []):
                a = it["content"]["news_item"][0]
                rows.append({"media_id": it["media_id"], "title": a["title"], "author": a.get("author", ""),
                             "update": time.strftime("%m-%d %H:%M", time.localtime(it["update_time"]))})
            off += len(d.get("item", []))
            if not d.get("item") or off >= d["total_count"]:
                break
        LEDGER.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        for r in rows:
            print(r["update"], r["title"], r["media_id"])
    elif cmd == "probe":
        v, n = probe(args[0]); print(v, "｜", n["title"], "｜", ADVICE.get(v, "可以改"))
    elif cmd == "edit":
        job = json.load(open(args[0], encoding="utf-8")); mid = job["media_id"]
        v, n = probe(mid)
        if v != "editable":
            raise SystemExit(f"{v}：{ADVICE.get(v, '停止')}")
        title, s = n["title"], n["content"]
        for r in job["replacements"]:
            src = title if r.get("field") == "title" else s
            c = src.count(r["before"])
            if c != r.get("count", 1):
                raise SystemExit(f"“{r['before']}”出现 {c} 次，预期 {r.get('count', 1)} 次；停止")
            if r.get("field") == "title":
                title = title.replace(r["before"], r["after"])
            else:
                s = s.replace(r["before"], r["after"])
        if fp(get(mid)) != fp(n):
            raise SystemExit("读取后草稿被别人改过，停止")
        code = update(mid, n, title, s)
        if code:
            raise SystemExit(f"接口拒绝 {code}")
        after = get(mid)
        ok = after["title"] == title and text_sig(after["content"]) == text_sig(s) and after["content"].count("<img") == n["content"].count("<img")
        print("读回核对", "✓" if ok else "✗ 不一致，请人工看", "｜", after["title"])
        backup([mid])
    elif cmd == "backup":
        backup(args or None)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
