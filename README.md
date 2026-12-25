# DropShare · 自己的公网文件传输

一个零依赖（只用 Python 标准库）的文件传输服务，跑在你自己的电脑上：

- **网页端**：浏览器打开就能拖拽上传、下载、删除、建文件夹，手机也能用
- **命令行端**：`client.py` 提供 `put / get / ls / rm`，用法接近 scp
- **大文件友好**：全程流式读写，不占内存；上传下载都支持断点续传
- **单口令认证**：一条口令管住所有访问，Cookie / 请求头 / URL 三种带法都支持
- **公网可达**：本机没有公网 IP 也没关系，配一条内网穿透就能给外部用（见下文）

```
dropshare/
├─ server.py     服务端（网页 + HTTP API）
├─ client.py     命令行客户端
├─ start.bat     Windows 一键启动
├─ shared/       默认的文件存储目录
└─ README.md
```

---

## 一、30 秒上手

**Windows 直接双击 `start.bat`**（或右键「以管理员身份运行」，一般不需要）。

`start.bat` 会自动做这些事，不需要你懂 Python：

1. 依次寻找可用的 Python 3：本目录 `runtime\python.exe`（便携版）→ 已安装的 Python 3（用户目录 / `C:\Python3x`）→ 系统 PATH 里的 `python`（跳过应用商店占位别名）→ 豆包/LarkShell 自带的运行时
2. 找到就启动服务，并自动帮你打开浏览器
3. 端口 8000 被占用时自动换 8001、8002……（终端里会打印实际端口）
4. 一个都找不到时，窗口不会闪退，而是停住并告诉你怎么装

想手动起（或部署到 Linux）：

```bat
cd /d 这个文件夹
python server.py --root .\shared --port 8000
```

启动后终端会打印：

```
 目录    : ...\shared
 口令    : xxxxxxxxxxx        <- 首次运行自动生成，存在 .dropshare_token
 本机    : http://127.0.0.1:8000/?token=xxxxxxxxxxx
 局域网  : http://192.168.1.8:8000
```

浏览器打开「本机」那行链接即可（带 `?token=` 会自动登录并写 Cookie，之后直接访问根地址就行）。

常用参数：

| 参数 | 说明 |
| --- | --- |
| `--root 路径` | 文件的存放目录，默认 `./shared` |
| `--port 8000` | 监听端口 |
| `--host 0.0.0.0` | 监听地址；只想本机用就写 `127.0.0.1` |
| `--token 口令` | 指定口令，不用自动生成的那个 |
| `--no-auth` | 关闭认证（**只能本机测试**，千万别带进公网） |

---

## 二、网页端怎么用

- **上传**：点「上传文件」或把文件直接拖进虚线框，支持多选；上传时顶部有实时进度和速度
- **断点续传**：同名文件如果上次没传完，会从服务器已有的字节处接着写
- **进目录**：点文件夹名进入，点 `..` 返回上级；当前路径会写进地址栏 `#`，刷新或复制链接都能回到同一目录
- **下载**：点文件名或「下载」按钮；大文件中断后重下同一路径会自动续传（浏览器需支持 Range）
- **删除**：行尾「删除」，目录会连同内容一起删
- **新建文件夹**：右上「新建文件夹」

---

## 三、命令行客户端（scp 风格）

服务端其实就是个 HTTP 接口，`client.py` 是它的客户端。先配地址和口令：

```bat
set DROPSHARE_URL=http://127.0.0.1:8000
set DROPSHARE_TOKEN=你的口令
```

（也可以每次带 `--url` / `--token`；如果不设，客户端会读脚本同目录的 `.dropshare_token`。）

```bat
python client.py ls                        :: 列根目录
python client.py ls 资料\2026              :: 列子目录
python client.py put D:\报告.pdf            :: 上传到根目录，同名
python client.py put D:\大文件.iso 备份\     :: 上传到指定目录
python client.py get 备份\大文件.iso D:\     :: 下载
python client.py rm  备份\旧文件.zip        :: 删除
python client.py mkdir 备份\2026            :: 新建目录
python client.py info                      :: 看服务器信息
```

传输时会显示百分比、已传/总量和速度；中断后**重跑同一条命令**就会从断点继续，加 `--no-resume` 可强制整文件重传。

> 批量/脚本里用很方便，比如定时备份：
> `python client.py put D:\data\dump.sql 备份\dump_%date:~0,4%%date:~5,2%%date:~8,2%.sql`

---

## 四、怎么让公网访问到（关键一步）

家用/办公网络一般没有公网 IP，靠三种方式之一打通。**推荐顺序：Tailscale（最安全）→ Cloudflare Tunnel（最省事）→ frp/SSH（已有服务器）**。

### 方案 A：Cloudflare Tunnel —— 免公网 IP、免账号、自带 HTTPS

```bat
winget install --id Cloudflare.cloudflared
cloudflared tunnel --url http://127.0.0.1:8000
```

命令会打印一个 `https://随机词.trycloudflare.com` 的地址，把它发给别人就能访问，流量走 HTTPS。（临时域名每次重启都变；要固定域名就 `cloudflared tunnel login` 后创建命名隧道。）

### 方案 B：Tailscale —— 组成私有虚拟局域网，不暴露给陌生人

```bat
winget install --id Tailscale.Tailscale
tailscale up
tailscale ip -4        :: 记下 100.x.x.x
```

对方也装 Tailscale 并加入同一个网络（tailnet），然后访问 `http://100.x.x.x:8000`。文件不经过第三方明文代理，安全性最好，适合团队内部传文件。

### 方案 C：有公网服务器 —— frp 或 SSH 反向隧道

SSH 最快，服务器上执行一次即可把你本机的 8000 端口映射出去：

```bat
ssh -N -R 8000:127.0.0.1:8000 user@你的服务器
```

服务器端若要让外部访问，需要 `sshd_config` 里 `GatewayPorts yes`（或前面挂 Nginx 反代）。长期用建议上 frp（frps 在服务器、frpc 在本机），配置示例：

```ini
# frpc.ini（本机）
[common]
server_addr = 你的服务器IP
server_port = 7000
token = 自己设的token

[dropshare]
type = tcp
local_ip = 127.0.0.1
local_port = 8000
remote_port = 18000
```

之后访问 `http://服务器IP:18000`。

---

## 五、安全须知（请务必读）

1. **口令就是全部防线**。请在公网场景使用 16 位以上随机口令（`python -c "import secrets;print(secrets.token_urlsafe(16))"`），别用 `123456`。
2. 明文 HTTP 下口令和文件都是裸奔的。**公网请走 HTTPS**：Cloudflare Tunnel 自带；frp/SSH 建议在服务器上挂 Nginx + 证书；纯内网自用可不管。
3. **不要用 `--no-auth` 暴露到公网**，那等于把硬盘交出去。
4. 服务只提供「一个共享口令」级别的隔离，**没有多用户、没有操作审计、没有防暴力破解限速**。它是自用/小团队工具，不是企业网盘。需要多账号、权限、日志，请直接上 Nextcloud / Seafile / FileBrowser。
5. 存储目录就是 `--root` 指向的文件夹，删文件是真的删，没有回收站；重要数据请自行备份。
6. 用完就 `Ctrl+C` 停掉服务，长期挂机记得限制端口暴露面。

---

## 六、HTTP 接口（想自己写客户端时看）

所有接口都需要口令，三种传法任选：`X-Token: 口令`、`Authorization: Bearer 口令`、Cookie `ds_token=口令`；GET 也可用 `?token=口令`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/list?path=子目录` | 列目录，返回 `entries[]`（name / type / size / mtime）与磁盘剩余 |
| GET | `/api/stat?path=文件` | 探文件是否存在、大小（续传前用它算偏移） |
| POST | `/api/upload?path=目录/文件名` | 请求体就是文件原始字节；带 `X-Append: 1` 表示追加（续传） |
| GET | `/api/download?path=文件` | 下载，支持 `Range: bytes=起点-` |
| POST | `/api/delete` | JSON `{"path":"..."}`，文件或目录 |
| POST | `/api/mkdir` | JSON `{"path":"..."}` |
| GET | `/api/info` | 版本与认证状态 |

例：

```bat
curl -H "X-Token: 你的口令" "http://127.0.0.1:8000/api/list"
curl -H "X-Token: 你的口令" --data-binary "@D:\a.zip" "http://127.0.0.1:8000/api/upload?path=incoming/a.zip"
```

---

## 七、常见问题

**双击没反应 / 窗口一闪就没？** 旧版本的 `start.bat` 直接调 `python`，机器上没装 Python 时就会一闪而过。现在这版会自己找解释器，找不到会停住并提示。如果仍然闪退，在该目录按住 Shift 右键 →「在此处打开 PowerShell 窗口」，执行 `.\start.bat`，就能看到完整报错。

**提示没找到 Python 3？** 装一个（约 25 MB，一次解决）：PowerShell 里执行 `winget install Python.Python.3.12`，装完重新双击。装了 Python 以后，`python server.py` 也能直接在命令行用。

**端口被占用？** 不用管，会自动顺延到 8001、8002；想固定端口就编辑 `start.bat` 最后一行的 `--port 8000`，或手动 `python server.py --port 8001`。

**手机连不上？** 手机和电脑要在同一个 Wi-Fi；用终端日志里「局域网」那行的地址；Windows 防火墙第一次会弹窗询问，选「允许」（专用网络）。

**传大文件会卡内存吗？** 不会，服务端和客户端都是 1 MB 分块流式读写。

**别人传上来的文件在哪？** `--root` 指向的目录（默认 `dropshare\shared`），网页和资源管理器里看到的是同一批文件。

**怎么停服务？** 在启动它的那个黑窗口里按 `Ctrl+C`，或直接关掉那个窗口。

**能不能只让别人上传、不许下载？** 当前版本没做细粒度权限，可以考虑把 shared 分成 `inbox`（给别人上传）和 `private`（自己取），只把 inbox 的分享链接发出去——但口令是共享的，对方仍能看全盘，请按第五节权衡。

---

## 八、如果你其实想要现成的

不想自己维护代码，这几个成熟的也能满足「公网传文件」：

- **croc**：命令行点对点传，一条命令收发，跨平台，不落地服务器
- **FileBrowser**：单文件 Go 程序，网页网盘体验，多用户/权限齐全
- **Tailscale + 系统共享 / Syncthing**：组私有网络后直接同步文件

本项目的优势是：纯 Python 标准库、代码就两个文件、想改就改、能顺便当 HTTP 接口用。
