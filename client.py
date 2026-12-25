#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DropShare 命令行客户端 —— 像 scp 一样收发文件

    python client.py put  ./report.pdf              # 上传到服务器根目录
    python client.py put  ./report.pdf docs/         # 上传到指定目录
    python client.py get  docs/report.pdf ./         # 下载
    python client.py ls   docs                       # 列目录
    python client.py rm   docs/report.pdf            # 删除
    python client.py mkdir docs/2026                  # 新建目录
    python client.py info                             # 服务器信息

服务器地址/口令来源（优先级从高到低）：
    --url / --token  参数
    DROPSHARE_URL / DROPSHARE_TOKEN  环境变量
    脚本目录下的 .dropshare_token 文件
    默认 http://127.0.0.1:8000

大文件自动断点续传：上传时先比对远端已有大小，从断点接着写；
下载时用 HTTP Range 从本地已有字节处继续。
"""

import argparse
import http.client
import json
import os
import sys
import time
import urllib.parse

CHUNK = 1024 * 1024
BLOCK = 64 * 1024


# ---------------------------------------------------------------- 显示
def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return ("%.0f %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
        n /= 1024.0


def progress(done, total, t0, label=""):
    pct = (done * 100.0 / total) if total else 100.0
    secs = max(time.time() - t0, 1e-6)
    speed = done / secs / 1048576.0
    line = "\r  %-3s %5.1f%%  %s / %s  %5.1f MB/s" % (
        label, pct, human(done), human(total), speed)
    if len(line) > 78:
        line = line[:78]
    sys.stdout.write(line)
    sys.stdout.flush()


def finish_line(msg):
    sys.stdout.write("\r" + " " * 78 + "\r" + msg + "\n")
    sys.stdout.flush()


# ---------------------------------------------------------------- 客户端
class Client(object):
    def __init__(self, url, token=None):
        if "://" not in url:
            url = "http://" + url
        u = urllib.parse.urlsplit(url)
        self.https = (u.scheme == "https")
        self.host = u.hostname or "127.0.0.1"
        self.port = u.port or (443 if self.https else 8000)
        self.prefix = u.path.rstrip("/")
        self.token = token or ""

    # -- 底层 --
    def _conn(self, timeout=60):
        cls = http.client.HTTPSConnection if self.https else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=timeout)

    def _headers(self, extra=None):
        h = {"X-Token": self.token, "Accept": "application/json"}
        if extra:
            h.update(extra)
        return h

    def _api(self, path, method="GET", body=None, timeout=60):
        conn = self._conn(timeout)
        try:
            data = None
            h = self._headers()
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                h["Content-Type"] = "application/json"
            conn.request(method, self.prefix + path, body=data, headers=h)
            resp = conn.getresponse()
            raw = resp.read()
            try:
                return resp.status, json.loads(raw.decode("utf-8"))
            except Exception:
                return resp.status, {"raw": raw.decode("utf-8", "replace")}
        finally:
            conn.close()

    # -- 业务 --
    def stat(self, remote):
        code, data = self._api("/api/stat?path=" + urllib.parse.quote(remote))
        if code == 401:
            raise SystemExit("认证失败：口令不对，检查 --token 或 DROPSHARE_TOKEN")
        return data if code == 200 else {}

    def ls(self, remote=""):
        code, data = self._api("/api/list?path=" + urllib.parse.quote(remote))
        if code == 401:
            raise SystemExit("认证失败：口令不对")
        if code != 200:
            raise SystemExit("错误：%s" % data.get("error"))
        entries = data.get("entries", [])
        if not entries:
            print("(空目录)")
            return
        print("%-46s %10s  %s" % ("名称", "大小", "修改时间"))
        print("-" * 76)
        for e in entries:
            name = e["name"] + ("/" if e["type"] == "dir" else "")
            if len(name) > 44:
                name = name[:41] + "..."
            size = "-" if e["type"] == "dir" else human(e.get("size"))
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("mtime") or 0))
            print("%-46s %10s  %s" % (name, size, ts))
        free = data.get("disk_free")
        print("-" * 76)
        print("%d 项%s" % (len(entries), ("   服务器剩余 %s" % human(free)) if free else ""))

    def put(self, local, remote=None, resume=True):
        if not os.path.isfile(local):
            raise SystemExit("本地文件不存在：%s" % local)
        size = os.path.getsize(local)
        remote = (remote or os.path.basename(local)).replace("\\", "/")
        if remote.endswith("/"):
            remote += os.path.basename(local)

        offset = 0
        if resume and size > 0:
            st = self.stat(remote)
            if st.get("exists") and not st.get("is_dir"):
                have = st.get("size") or 0
                if 0 < have < size:
                    offset = have
                elif have == size:
                    print("远端已有同名同大小文件，跳过：%s" % remote)
                    return

        if offset:
            print("断点续传：远端已有 %s，从该处继续" % human(offset))

        conn = self._conn(timeout=300)
        try:
            conn.putrequest("POST", self.prefix + "/api/upload?path=" + urllib.parse.quote(remote))
            conn.putheader("Content-Length", str(size - offset))
            conn.putheader("X-Append", "1" if offset else "0")
            conn.putheader("Content-Type", "application/octet-stream")
            for k, v in self._headers().items():
                if k not in ("X-Token",):
                    conn.putheader(k, v)
            conn.putheader("X-Token", self.token)
            conn.endheaders()

            sent = offset
            t0 = time.time()
            try:
                with open(local, "rb") as f:
                    f.seek(offset)
                    while sent < size:
                        chunk = f.read(CHUNK)
                        if not chunk:
                            break
                        conn.send(chunk)
                        sent += len(chunk)
                        progress(sent - offset, size - offset, t0, "↑")
            except (BrokenPipeError, ConnectionResetError):
                finish_line("传输中断")
                raise SystemExit("连接被断开（服务端返回了错误或网络中断）")

            resp = conn.getresponse()
            raw = resp.read()
            if resp.status not in (200, 201):
                finish_line("失败")
                raise SystemExit("上传失败 HTTP %d：%s" % (resp.status, raw.decode("utf-8", "replace")))
            finish_line("完成   %s  ->  %s   (%s)" % (local, remote, human(size)))
        finally:
            conn.close()

    def get(self, remote, local=None, resume=True):
        remote = remote.replace("\\", "/")
        local = local or os.path.basename(remote)
        if os.path.isdir(local):
            local = os.path.join(local, os.path.basename(remote))

        offset = 0
        if resume and os.path.exists(local):
            offset = os.path.getsize(local)

        conn = self._conn(timeout=300)
        try:
            h = self._headers()
            if offset:
                h["Range"] = "bytes=%d-" % offset
            conn.request("GET", self.prefix + "/api/download?path=" + urllib.parse.quote(remote), headers=h)
            resp = conn.getresponse()

            if resp.status == 416:            # 已经下完了
                finish_line("本地文件已完整：%s" % local)
                return
            if resp.status == 401:
                raise SystemExit("认证失败：口令不对")
            if resp.status == 404:
                raise SystemExit("远端文件不存在：%s" % remote)
            if resp.status not in (200, 206):
                raise SystemExit("下载失败 HTTP %d" % resp.status)

            if resp.status == 200:
                offset = 0                     # 服务端没走续传，从头写
                mode = "wb"
            else:
                mode = "ab"
                if offset:
                    print("断点续传：本地已有 %s，继续下载" % human(offset))

            total = int(resp.getheader("Content-Length") or 0) + offset
            done = offset
            t0 = time.time()
            tmp = local
            with open(tmp, mode) as f:
                while True:
                    chunk = resp.read(BLOCK)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    progress(done - offset, total - offset, t0, "↓")
            finish_line("完成   %s  ->  %s   (%s)" % (remote, local, human(done)))
        finally:
            conn.close()

    def rm(self, remote):
        code, data = self._api("/api/delete", "POST", {"path": remote})
        if code != 200:
            raise SystemExit("删除失败：%s" % data.get("error"))
        print("已删除 %s" % remote)

    def mkdir(self, remote):
        code, data = self._api("/api/mkdir", "POST", {"path": remote})
        if code != 200:
            raise SystemExit("创建失败：%s" % data.get("error"))
        print("已创建 %s" % remote)

    def info(self):
        code, data = self._api("/api/info")
        if code != 200:
            raise SystemExit("无法连接：%s" % data)
        print("服务器  : %s:%d%s" % (self.host, self.port, self.prefix or "/"))
        print("应用    : %s" % data.get("app"))
        print("认证    : %s" % ("已开启" if data.get("auth") else "未开启"))
        print("存储目录: %s" % data.get("root"))


# ---------------------------------------------------------------- 入口
def default_token():
    env = os.environ.get("DROPSHARE_TOKEN")
    if env:
        return env
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".dropshare_token")
    if os.path.isfile(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def main():
    ap = argparse.ArgumentParser(
        prog="dropshare", description="DropShare 命令行客户端（类似 scp）")
    ap.add_argument("--url", default=os.environ.get("DROPSHARE_URL", "http://127.0.0.1:8000"),
                    help="服务器地址，如 https://xxx.trycloudflare.com")
    ap.add_argument("--token", default=default_token(), help="访问口令")
    ap.add_argument("--no-resume", action="store_true", help="禁用断点续传，整文件重传")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("ls", help="列目录")
    p.add_argument("path", nargs="?", default="")

    p = sub.add_parser("put", help="上传文件")
    p.add_argument("local")
    p.add_argument("remote", nargs="?")

    p = sub.add_parser("get", help="下载文件")
    p.add_argument("remote")
    p.add_argument("local", nargs="?")

    p = sub.add_parser("rm", help="删除文件或目录")
    p.add_argument("path")

    p = sub.add_parser("mkdir", help="新建目录")
    p.add_argument("path")

    sub.add_parser("info", help="服务器信息")

    args = ap.parse_args()
    if not args.cmd:
        ap.print_help()
        return

    c = Client(args.url, args.token)
    resume = not args.no_resume

    try:
        if args.cmd == "ls":
            c.ls(args.path)
        elif args.cmd == "put":
            c.put(args.local, args.remote, resume=resume)
        elif args.cmd == "get":
            c.get(args.remote, args.local, resume=resume)
        elif args.cmd == "rm":
            c.rm(args.path)
        elif args.cmd == "mkdir":
            c.mkdir(args.path)
        elif args.cmd == "info":
            c.info()
    except ConnectionRefusedError:
        raise SystemExit("连不上 %s —— 服务端启动了吗？" % c.host + ":%d" % c.port)
    except KeyboardInterrupt:
        print("\n已取消")
        sys.exit(130)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    main()
