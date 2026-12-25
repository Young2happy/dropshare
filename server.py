#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DropShare 服务端 —— 单文件、零依赖的公网文件传输服务

    python server.py --root ./shared --port 8000

提供：
  * 网页界面：浏览器上传 / 下载 / 删除 / 新建文件夹（手机可用）
  * HTTP API ：命令行客户端 client.py 通过它实现 put / get / ls / rm
  * 大文件流式读写、HTTP Range 断点续传
  * 单口令认证（Cookie / X-Token 头 / ?token= 三种方式均可）

安全提醒：本服务只做了"一个共享口令"这一层防护，公网暴露时请务必
使用强口令，并优先走 HTTPS（见 README 的穿透方案）。
"""

import argparse
import hmac
import json
import mimetypes
import os
import secrets
import socket
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "DropShare 1.0"
ROOT = None
TOKEN = None
CHUNK = 1024 * 1024  # 1 MiB


# ---------------------------------------------------------------- 工具函数
def human_size(n):
    if n is None:
        return "-"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%.0f %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def fmt_time(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def safe_join(root, rel):
    """把客户端给的相对路径安全地拼到 root 下，越界直接拒绝。"""
    rel = (rel or "").replace("\\", "/").strip()
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError("非法路径")
    target = os.path.abspath(os.path.join(root, *parts))
    if target != root and not target.startswith(root + os.sep):
        raise ValueError("路径越界")
    return target


def rel_of(abs_path):
    r = os.path.relpath(abs_path, ROOT).replace(os.sep, "/")
    return "" if r == "." else r


# ---------------------------------------------------------------- 页面
LOGIN_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DropShare 登录</title>
<style>
  *{box-sizing:border-box}
  body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
       background:#0f1115;color:#e6e8ee;font:15px/1.6 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
  .card{width:min(92vw,360px);background:#171a21;border:1px solid #262b36;border-radius:14px;padding:28px}
  h1{font-size:19px;margin:0 0 4px}
  p.sub{margin:0 0 20px;color:#8b93a5;font-size:13px}
  input{width:100%;padding:11px 13px;border-radius:9px;border:1px solid #2c3240;
        background:#0f1115;color:#e6e8ee;font-size:15px;outline:none}
  input:focus{border-color:#4c7dff}
  button{width:100%;margin-top:14px;padding:11px;border:0;border-radius:9px;
         background:#3d6bff;color:#fff;font-size:15px;cursor:pointer}
  button:hover{background:#2f5cf0}
  .err{color:#ff6b6b;font-size:13px;min-height:18px;margin-top:10px}
</style></head><body>
<form class="card" method="post" action="/login">
  <h1>DropShare</h1>
  <p class="sub">请输入访问口令</p>
  <input name="token" type="password" placeholder="访问口令" autofocus autocomplete="current-password">
  <button type="submit">进入</button>
  <div class="err">__ERR__</div>
</form></body></html>
"""

INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DropShare</title>
<style>
  *{box-sizing:border-box}
  body{margin:0;background:#0f1115;color:#e6e8ee;
       font:14px/1.5 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
  .wrap{max-width:960px;margin:0 auto;padding:18px 16px 60px}
  header{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:16px}
  .brand{font-weight:700;font-size:17px;letter-spacing:.3px}
  .brand i{color:#3d6bff;font-style:normal}
  .crumb{flex:1;min-width:120px;color:#8b93a5;font-size:13px;overflow:hidden;
         text-overflow:ellipsis;white-space:nowrap}
  .crumb a{color:#9fb4e8;text-decoration:none;cursor:pointer}
  .crumb a:hover{text-decoration:underline}
  .btns{display:flex;gap:8px;flex-wrap:wrap}
  button,a.btn{display:inline-flex;align-items:center;gap:6px;padding:8px 13px;border-radius:9px;
        border:1px solid #2c3240;background:#1b1f28;color:#dfe3ec;font-size:13px;
        cursor:pointer;text-decoration:none;white-space:nowrap}
  button:hover,a.btn:hover{background:#232833;border-color:#3a4254}
  button.primary{background:#3d6bff;border-color:#3d6bff;color:#fff}
  button.primary:hover{background:#2f5cf0}
  button.danger:hover{background:#3a1e22;border-color:#7a2b33;color:#ff8b8b}
  .drop{border:1.5px dashed #2c3240;border-radius:12px;padding:22px;text-align:center;
        color:#7f879a;font-size:13px;margin-bottom:14px;transition:.15s}
  .drop.hot{border-color:#3d6bff;background:#141a2b;color:#9fb4e8}
  .prog{display:none;align-items:center;gap:10px;margin-bottom:14px;font-size:12px;color:#9aa3b5}
  .prog.on{display:flex}
  .track{flex:1;height:6px;border-radius:99px;background:#1e232d;overflow:hidden}
  .bar{height:100%;width:0;background:linear-gradient(90deg,#3d6bff,#5f8bff);transition:width .1s}
  table{width:100%;border-collapse:collapse}
  th,td{text-align:left;padding:10px 8px;border-bottom:1px solid #1c212b;font-size:13px}
  th{color:#79818f;font-weight:500;font-size:12px}
  td.name{max-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  td.name a{color:#e6e8ee;text-decoration:none}
  td.name a:hover{color:#7aa0ff}
  td.num{color:#8b93a5;white-space:nowrap;font-variant-numeric:tabular-nums}
  td.op{text-align:right;white-space:nowrap}
  .icon{display:inline-block;width:18px;text-align:center;margin-right:8px;opacity:.85}
  .empty{text-align:center;color:#5d6577;padding:44px 0;font-size:13px}
  .up{color:#5d6577;font-size:12px;text-align:center;margin-top:34px}
  @media(max-width:560px){
    th.h,s{display:none}
    td.num{font-size:12px}
    .wrap{padding:14px 12px 50px}
  }
</style></head><body>
<div class="wrap">
  <header>
    <div class="brand">Drop<i>Share</i></div>
    <div class="crumb" id="crumb"></div>
    <div class="btns">
      <button class="primary" id="btnPick">上传文件</button>
      <button id="btnDir">新建文件夹</button>
      <a class="btn" href="/logout">退出</a>
    </div>
  </header>

  <div class="drop" id="drop">把文件拖到这里上传 &nbsp;·&nbsp; 支持多选、大文件</div>

  <div class="prog" id="prog">
    <div class="track"><div class="bar" id="bar"></div></div>
    <span id="ptxt"></span>
  </div>

  <table>
    <thead><tr><th>名称</th><th class="h">大小</th><th class="h">修改时间</th><th></th></tr></thead>
    <tbody id="tbody"></tbody>
  </table>
  <div class="empty" id="empty" style="display:none">这个文件夹是空的</div>
  <div class="up" id="up"></div>
</div>
<input type="file" id="picker" multiple hidden>

<script>
const S = { path: decodeURIComponent((location.hash || "").slice(1)) };
const $ = id => document.getElementById(id);

function fmtSize(n){
  if(n === null || n === undefined) return "-";
  const u = ["B","KB","MB","GB","TB"]; let i = 0; n = Number(n);
  while(n >= 1024 && i < u.length-1){ n /= 1024; i++; }
  return (i === 0 ? n.toFixed(0) : n.toFixed(1)) + " " + u[i];
}
function joinPath(dir, name){ return dir ? dir + "/" + name : name; }
function iconOf(e){ return e.type === "dir" ? "📁" : "📄"; }

async function api(url, opt){
  const r = await fetch(url, Object.assign({ credentials: "same-origin" }, opt || {}));
  if(r.status === 401){ location.href = "/login"; throw new Error("unauthorized"); }
  return r;
}

async function load(){
  const r = await api("/api/list?path=" + encodeURIComponent(S.path));
  const data = await r.json();
  if(!r.ok){
    // 目录不存在（比如手改了地址栏），退回根目录
    if(S.path){ S.path = ""; return load(); }
    alert("加载失败：" + (data.error || ("HTTP " + r.status)));
    return;
  }
  renderCrumb();
  const tb = $("tbody"); tb.innerHTML = "";
  $("empty").style.display = data.entries.length ? "none" : "block";

  if(S.path){
    tb.appendChild(row({ name: "..", type: "up" }));
  }
  for(const e of data.entries) tb.appendChild(row(e));

  const free = data.disk_free !== null ? " · 剩余 " + fmtSize(data.disk_free) : "";
  $("up").textContent = data.entries.length + " 项" + free;

  // 把当前目录写进地址栏，刷新或复制链接都能回到这里
  const want = S.path ? "#" + encodeURIComponent(S.path) : "#";
  if(location.hash !== want) history.replaceState(null, "", want);
}

function renderCrumb(){
  const c = $("crumb"); c.innerHTML = "";
  const mk = (label, p) => {
    const a = document.createElement("a");
    a.textContent = label; a.onclick = () => { S.path = p; load(); };
    return a;
  };
  c.appendChild(mk("根目录", ""));
  let acc = "";
  for(const seg of S.path.split("/").filter(Boolean)){
    acc = acc ? acc + "/" + seg : seg;
    c.appendChild(document.createTextNode(" / "));
    c.appendChild(mk(seg, acc));
  }
}

function row(e){
  const tr = document.createElement("tr");

  const td1 = document.createElement("td");
  td1.className = "name";
  const ico = document.createElement("span");
  ico.className = "icon"; ico.textContent = e.type === "up" ? "⬆️" : iconOf(e);
  const a = document.createElement("a");
  a.textContent = e.name;
  if(e.type === "dir") a.onclick = () => { S.path = joinPath(S.path, e.name); load(); };
  else if(e.type === "up"){
    a.onclick = () => {
      const parts = S.path.split("/"); parts.pop(); S.path = parts.join("/"); load();
    };
  } else a.href = "/api/download?path=" + encodeURIComponent(e.path);
  td1.append(ico, a);

  const td2 = document.createElement("td");
  td2.className = "num h"; td2.textContent = e.type === "file" ? fmtSize(e.size) : "";
  const td3 = document.createElement("td");
  td3.className = "num h"; td3.textContent = e.mtime ? new Date(e.mtime*1000).toLocaleString() : "";

  const td4 = document.createElement("td");
  td4.className = "op";
  if(e.type === "file"){
    const d = document.createElement("a");
    d.className = "btn"; d.textContent = "下载"; d.href = "/api/download?path=" + encodeURIComponent(e.path);
    td4.appendChild(d);
  }
  if(e.type !== "up"){
    const b = document.createElement("button");
    b.className = "danger"; b.textContent = "删除"; b.style.marginLeft = "6px";
    b.onclick = async () => {
      if(!confirm("确定删除 " + e.name + " ?")) return;
      await api("/api/delete", { method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({ path: e.path }) });
      load();
    };
    td4.appendChild(b);
  }

  tr.append(td1, td2, td3, td4);
  return tr;
}

/* ---------------- 上传 ---------------- */
const queue = [];
let busy = false;

function enqueue(files){
  const now = performance.now();
  for(const f of files){
    let dir = S.path;
    // 保留 webkit 拖拽文件夹时的相对路径
    const rel = f.webkitRelativePath || f.name;
    queue.push({ file: f, dir: dir, name: rel });
  }
  pump();
}

async function pump(){
  if(busy) return;
  const job = queue.shift();
  if(!job){ return; }
  busy = true;
  const prog = $("prog"), bar = $("bar"), txt = $("ptxt");
  prog.classList.add("on");
  txt.textContent = "准备上传 " + job.name;

  const target = joinPath(job.dir, job.name).replace(/\\/g, "/");
  try{
    // 断点续传：远端已有同名且小于本地，就接着写
    let offset = 0;
    try{
      const st = await (await api("/api/stat?path=" + encodeURIComponent(target))).json();
      if(st.exists && !st.is_dir && st.size > 0 && st.size < job.file.size) offset = st.size;
    }catch(_){}

    const blob = job.file.slice(offset);
    await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/upload?path=" + encodeURIComponent(target));
      xhr.setRequestHeader("X-Append", offset > 0 ? "1" : "0");
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      const t0 = performance.now();
      xhr.upload.onprogress = ev => {
        if(!ev.lengthComputable) return;
        const done = offset + ev.loaded, pct = done / job.file.size * 100;
        const secs = (performance.now() - t0) / 1000;
        const speed = secs > 0 ? (ev.loaded / 1048576 / secs) : 0;
        bar.style.width = pct.toFixed(1) + "%";
        txt.textContent = job.name + "  " + pct.toFixed(1) + "%  "
          + fmtSize(done) + " / " + fmtSize(job.file.size)
          + "  " + speed.toFixed(1) + " MB/s";
      };
      xhr.onload = () => (xhr.status >= 200 && xhr.status < 300)
        ? resolve() : reject(new Error("HTTP " + xhr.status + " " + xhr.responseText));
      xhr.onerror = () => reject(new Error("网络错误"));
      xhr.send(blob);
    });
  }catch(err){
    alert("上传失败：" + err.message);
  }

  busy = false;
  if(queue.length) pump();
  else {
    txt.textContent = "完成";
    bar.style.width = "100%";
    setTimeout(() => { prog.classList.remove("on"); bar.style.width = "0"; }, 700);
    load();
  }
}

/* ---------------- 交互 ---------------- */
$("btnPick").onclick = () => $("picker").click();
$("picker").onchange = e => { enqueue(e.target.files); e.target.value = ""; };

$("btnDir").onclick = async () => {
  const name = prompt("新文件夹名称");
  if(!name) return;
  const r = await api("/api/mkdir", { method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ path: joinPath(S.path, name) }) });
  if(!r.ok) alert("创建失败：" + await r.text());
  load();
};

const drop = $("drop");
["dragenter","dragover"].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); drop.classList.add("hot");
}));
["dragleave","drop"].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); if(ev === "dragleave" && e.relatedTarget) return; drop.classList.remove("hot");
}));
drop.addEventListener("drop", e => {
  if(e.dataTransfer && e.dataTransfer.files.length) enqueue(e.dataTransfer.files);
});
drop.addEventListener("click", () => $("picker").click());
window.addEventListener("dragover", e => e.preventDefault());
window.addEventListener("drop", e => e.preventDefault());
window.addEventListener("hashchange", () => {
  const p = decodeURIComponent(location.hash.slice(1));
  if(p !== S.path){ S.path = p; load(); }
});

load();
</script></body></html>
"""


# ---------------------------------------------------------------- 请求处理
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "DropShare/1.0"
    sys_version = ""

    # ---------- 日志 ----------
    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s  %s\n" % (
            time.strftime("%H:%M:%S"), self.client_address[0], fmt % args))
        sys.stderr.flush()

    # ---------- 响应 ----------
    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _err(self, code, msg):
        self._json({"ok": False, "error": msg}, code)

    # ---------- 认证 ----------
    def _token_from_request(self, qs):
        tok = self.headers.get("X-Token") or ""
        if not tok:
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                tok = auth[7:].strip()
        if not tok:
            cookie = self.headers.get("Cookie") or ""
            for item in cookie.split(";"):
                k, _, v = item.strip().partition("=")
                if k == "ds_token":
                    tok = v.strip()
                    break
        if not tok:
            tok = (qs.get("token") or [""])[0]
        return tok

    def _auth_ok(self, qs):
        if not TOKEN:
            return True
        tok = self._token_from_request(qs)
        return bool(tok) and hmac.compare_digest(tok, TOKEN)

    def _gate(self, qs, is_api=True):
        """返回 True 表示已通过认证；否则已经写出 401/302 响应。"""
        if self._auth_ok(qs):
            # 用 ?token= 打开页面时，顺手种下 cookie，并把 URL 清理干净
            if TOKEN and (qs.get("token") or [""])[0] and self.command == "GET":
                self._send(302, b"", headers={
                    "Location": "/",
                    "Set-Cookie": "ds_token=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800" % TOKEN,
                })
                return False
            return True
        if is_api:
            self._err(401, "需要访问口令")
        else:
            self._send(302, b"", headers={"Location": "/login"})
        return False

    # ---------- GET ----------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)

        if path == "/favicon.ico":
            return self._send(204, b"")

        if path == "/login":
            return self._send(200, LOGIN_HTML.replace("__ERR__", ""), "text/html; charset=utf-8")

        if path == "/logout":
            return self._send(302, b"", headers={
                "Location": "/login",
                "Set-Cookie": "ds_token=; Path=/; Max-Age=0",
            })

        if not self._gate(qs, is_api=(path.startswith("/api/"))):
            return

        try:
            if path in ("/", "/index.html"):
                return self._send(200, INDEX_HTML, "text/html; charset=utf-8")

            if path == "/api/list":
                return self._list(qs)

            if path == "/api/stat":
                return self._stat(qs)

            if path == "/api/download":
                return self._download(qs)

            if path == "/api/info":
                return self._json({"ok": True, "app": APP_NAME, "root": rel_of(ROOT) or "/",
                                   "auth": bool(TOKEN)})
        except ValueError as e:
            return self._err(400, str(e))
        except FileNotFoundError:
            return self._err(404, "不存在")
        except Exception as e:  # noqa
            return self._err(500, "%s: %s" % (type(e).__name__, e))

        self._err(404, "未找到")

    def _list(self, qs):
        rel = (qs.get("path") or [""])[0]
        d = safe_join(ROOT, rel)
        if not os.path.isdir(d):
            return self._err(404, "目录不存在")
        entries = []
        try:
            names = os.listdir(d)
        except PermissionError:
            return self._err(403, "无权限读取")
        for name in names:
            if name.startswith(".dropshare"):
                continue
            full = os.path.join(d, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            is_dir = os.path.isdir(full)
            entries.append({
                "name": name,
                "path": rel_of(full),
                "type": "dir" if is_dir else "file",
                "size": None if is_dir else st.st_size,
                "mtime": st.st_mtime,
            })
        entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
        try:
            du = __import__("shutil").disk_usage(ROOT)
            free = du.free
        except Exception:
            free = None
        self._json({"ok": True, "path": rel, "entries": entries, "disk_free": free})

    def _stat(self, qs):
        rel = (qs.get("path") or [""])[0]
        p = safe_join(ROOT, rel)
        if not os.path.exists(p):
            return self._json({"ok": True, "exists": False, "size": 0, "is_dir": False})
        st = os.stat(p)
        self._json({"ok": True, "exists": True, "is_dir": os.path.isdir(p),
                    "size": st.st_size, "mtime": st.st_mtime})

    def _download(self, qs):
        rel = (qs.get("path") or [""])[0]
        p = safe_join(ROOT, rel)
        if not os.path.isfile(p):
            return self._err(404, "文件不存在")

        size = os.path.getsize(p)
        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
        start, end = 0, size - 1
        status = 200

        rng = self.headers.get("Range") or ""
        if rng.startswith("bytes="):
            spec = rng[6:].split(",")[0].strip()
            a, _, b = spec.partition("-")
            try:
                if a == "":                       # bytes=-500 尾部
                    start = max(0, size - int(b))
                else:
                    start = int(a)
                    if b: end = min(int(b), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
            except ValueError:
                start, end, status = 0, size - 1, 200

        length = end - start + 1
        fname = os.path.basename(p)
        disp = "attachment; filename*=UTF-8''%s" % urllib.parse.quote(fname)

        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", disp)
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()

        if self.command == "HEAD":
            return
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(CHUNK, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- POST ----------
    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)

        if path == "/login":
            return self._login()

        if not self._gate(qs, is_api=True):
            return

        try:
            if path == "/api/upload":
                return self._upload(qs)
            if path == "/api/delete":
                return self._delete()
            if path == "/api/mkdir":
                return self._mkdir()
        except ValueError as e:
            return self._err(400, str(e))
        except Exception as e:  # noqa
            return self._err(500, "%s: %s" % (type(e).__name__, e))

        self._err(404, "未找到")

    def _login(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace") if n else ""
        form = urllib.parse.parse_qs(raw)
        tok = (form.get("token") or [""])[0]
        if not TOKEN or (tok and hmac.compare_digest(tok, TOKEN)):
            return self._send(302, b"", headers={
                "Location": "/",
                "Set-Cookie": "ds_token=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800" % (tok or TOKEN or ""),
            })
        return self._send(403, LOGIN_HTML.replace("__ERR__", "口令不正确"),
                          "text/html; charset=utf-8")

    def _upload(self, qs):
        rel = (qs.get("path") or [""])[0]
        if not rel:
            return self._err(400, "缺少 path 参数")
        target = safe_join(ROOT, rel)
        if os.path.isdir(target):
            return self._err(400, "目标是一个目录")

        parent = os.path.dirname(target)
        os.makedirs(parent, exist_ok=True)

        length = int(self.headers.get("Content-Length") or 0)
        append = (self.headers.get("X-Append") == "1")
        mode = "ab" if append else "wb"

        written = 0
        with open(target, mode) as f:
            remaining = length
            while remaining > 0:
                chunk = self.rfile.read(min(CHUNK, remaining))
                if not chunk:
                    break
                f.write(chunk)
                written += len(chunk)
                remaining -= len(chunk)

        total = os.path.getsize(target)
        self.log_message("上传 %s (%s)", rel, human_size(total))
        self._json({"ok": True, "path": rel, "received": written, "size": total,
                    "complete": (written == length)})

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8", "replace"))

    def _delete(self):
        body = self._read_json()
        rel = body.get("path") or ""
        if not rel:
            return self._err(400, "缺少 path")
        p = safe_join(ROOT, rel)
        if p == ROOT:
            return self._err(400, "不能删除根目录")
        if os.path.isdir(p):
            import shutil
            shutil.rmtree(p)
        elif os.path.exists(p):
            os.remove(p)
        else:
            return self._err(404, "不存在")
        self.log_message("删除 %s", rel)
        self._json({"ok": True})

    def _mkdir(self):
        body = self._read_json()
        rel = body.get("path") or ""
        if not rel:
            return self._err(400, "缺少 path")
        p = safe_join(ROOT, rel)
        os.makedirs(p, exist_ok=True)
        self._json({"ok": True, "path": rel_of(p)})


# ---------------------------------------------------------------- 启动
def make_token(path):
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            tok = f.read().strip()
        if tok:
            return tok
    tok = secrets.token_urlsafe(9)
    with open(path, "w", encoding="utf-8") as f:
        f.write(tok)
    return tok


def port_free(port):
    """显式探测端口是否空闲：Windows 下 SO_REUSEADDR 会让重复绑定也'成功'，
    所以这里用一个不带 SO_REUSEADDR 的 socket 真正试探一次。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    return sorted(ips)


def main():
    global ROOT, TOKEN

    ap = argparse.ArgumentParser(description="DropShare —— 公网文件传输服务")
    ap.add_argument("--root", default="./shared", help="文件存放目录，默认 ./shared")
    ap.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    ap.add_argument("--port", type=int, default=8000, help="监听端口，默认 8000")
    ap.add_argument("--token", default=None,
                    help="访问口令；不填则自动生成并保存在 .dropshare_token")
    ap.add_argument("--no-auth", action="store_true", help="关闭口令认证（危险，仅本机测试）")
    ap.add_argument("--open", action="store_true", help="启动后自动用默认浏览器打开页面")
    args = ap.parse_args()

    ROOT = os.path.abspath(args.root)
    os.makedirs(ROOT, exist_ok=True)

    here = os.path.dirname(os.path.abspath(__file__))
    TOKEN = None if args.no_auth else (args.token or make_token(os.path.join(here, ".dropshare_token")))

    httpd = None
    port = args.port
    for _ in range(12):
        if not port_free(port):
            print("端口 %d 已被占用，尝试 %d ..." % (port, port + 1))
            port += 1
            continue
        httpd = ThreadingHTTPServer((args.host, port), Handler)
        break
    if httpd is None:
        print("连续 12 个端口都被占用，请用 --port 手动指定一个空闲端口")
        sys.exit(1)
    if port != args.port:
        print("（原端口 %d 已被占用，实际使用 %d）" % (args.port, port))
        args.port = port
    httpd.daemon_threads = True

    print("=" * 58)
    print(" %s 已启动" % APP_NAME)
    print("=" * 58)
    print(" 目录    : %s" % ROOT)
    if TOKEN:
        print(" 口令    : %s" % TOKEN)
        print(" 本机    : http://127.0.0.1:%d/?token=%s" % (args.port, TOKEN))
        for ip in lan_ips():
            print(" 局域网  : http://%s:%d" % (ip, args.port))
    else:
        print(" 口令    : 未启用（--no-auth）")
        print(" 本机    : http://127.0.0.1:%d/" % args.port)
        for ip in lan_ips():
            print(" 局域网  : http://%s:%d" % (ip, args.port))
    print("-" * 58)
    print(" 公网访问请配合内网穿透，见 README.md")
    print(" 按 Ctrl+C 停止")
    print("=" * 58)
    sys.stdout.flush()

    if args.open:
        import threading
        import webbrowser
        local_url = "http://127.0.0.1:%d/%s" % (
            args.port, ("?token=" + TOKEN) if TOKEN else "")

        def _open():
            try:
                webbrowser.open(local_url)
            except Exception:
                pass

        threading.Timer(1.2, _open).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        httpd.server_close()


if __name__ == "__main__":
    try:
        main()
    except OSError as e:
        print("启动失败：%s（端口被占用？换一个 --port 试试）" % e)
        sys.exit(1)
