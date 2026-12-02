# KindleKanban

轻量级 Kindle 墨水屏看板服务。Python 标准库 + Pillow 直接绘制 PNG，**无浏览器、无框架、无数据库**，为「看一眼」的墨水屏场景而生。

```
KindleKanban/
├── app.py            # HTTP 服务（默认 0.0.0.0:8788）
├── mcp_server.py     # MCP stdio 服务：把待办/便签操作暴露成 AI 可调用的工具
├── admin.html        # 管理后台（待办/便签/城市/短语/照片/刷新设置/设备，纯静态单文件）
├── board.py          # 按设备分辨率灰阶渲染（苹方字体 + 16 级灰阶 + 模块显隐 + 横竖屏 + 照片页）
├── weather.py        # Open-Meteo 免密钥天气（内存/磁盘双缓存 + 离线兜底）
├── geo.py            # 公网 IP 定位 + 城市搜索（ipwho.is / Open-Meteo）
├── config.json       # 全部配置 —— 后台页面改的就是它
├── kindle/kanban.sh        # Kindle 端拉取脚本（ETag + WiFi 按需 + 定时配置 + RTC 唤醒 + 冻结 framework 独占 + resume 重建）
├── kindle/touch-watch.sh   # 触摸监听：独占态认「更新」「切页」「退出」，其余触摸一律忽略
├── data/photos/            # 照片原图（上传后等比缩放存 JPEG）
├── data/photos.json        # 照片元数据与轮播顺序
└── requirements.txt
```

## 运行

```bash
uv venv .venv && uv pip install -r requirements.txt   # 或 pip install -r requirements.txt
.venv/bin/python app.py                                # PORT=9000 可改端口
```

- 实时预览：`http://localhost:8788`（60s 自动刷新）
- **管理后台**：`http://localhost:8788/admin`

## 管理后台

打开 `/admin` 就能改内容，不用碰 json，也不用重启。左侧导航共 7 项（待办 / 便签 / 城市与天气 / 每日短语 / 照片 / 刷新设置 / 设备设置），**点哪个才显示对应的配置页**，一次只显示一页；右侧看板预览始终常驻（切到照片页时预览第一张照片）。

**所有改动自动保存**：勾选/取消待办、增删待办、编辑文字、调序、增删便签、切换或手填城市、增删短语、改刷新设置、改设备模板——任何改动后 600ms 自动写盘并刷新右侧预览，不再需要点保存。右上角圆点显示状态：灰=已载入、黄=保存中、绿=已自动保存、红=失败。`⌘S` 可强制立即保存；关闭页面前若有未落盘改动会用 `sendBeacon` 补存一次。

导航栏支持直达：`/admin#todo` / `#note` / `#loc` / `#quote` / `#photo` / `#schedule` / `#device`。手机上导航自动变成顶部横向 tab。

| 区块 | 能做什么 |
|---|---|
| 待办 | 添加 / 编辑 / 勾选完成 / 上下调序 / 删除；**前后台统一最多 8 条、每条最多 25 字**，不做分页、不折叠——已完成和未完成全部上屏（已完成用实心勾框 + 删除线区分）。后台输入框 `maxlength=25`，满 8 条时再点「＋ 添加」会 toast 提示「超出数量限制」；开放 API 与后台保存同样做硬校验/截断（第 9 条返回 400）。顶部「显示」开关控制该板块在看板上的显隐 |
| 便签 | **前后台统一最多 1 条、每条最多 100 字**，且**不显示标签名/标题**——看板和管理页都只展示正文。后台只有一张卡片（textarea `maxlength=100` + 实时字数），删除后可重新添加；再点「＋ 添加」会 toast 提示「超出数量限制」。开放 API 与后台保存同样硬校验（第 2 条返回 400、文字截 100、`title` 字段已废弃）。带「显示」开关 |
| 城市与天气 | 「手动指定城市」可搜索城市名自动填经纬度，或直接填数字；「按公网 IP 自动」跟随网络出口。顶部两个开关分别控制**日期**和**天气**板块显隐 |
| 每日短语 | 页脚每日一句，可增删 / 编辑 / 调序；带「显示」开关，关闭后页脚不显示短语 |
| 照片 | 点击或拖拽上传照片（JPG/PNG/WEBP，单张≤20MB，最多 60 张），自动等比缩放、浏览器端压缩后上传；缩略图网格可 ←→ 调序 / 删除，右上角「推送照片到 Kindle」一键切到照片页并刷新。照片按列表顺序在 Kindle 上**自动轮播**，每轮刷新换下一张。详见下方「照片页」章节 |
| 刷新设置 | 自动刷新间隔（分钟，默认 15）+ 休眠时段（默认 23:00–05:00，支持跨午夜）+ 全屏刷新周期（默认每 3 次全刷一次，`0` = 每次全刷，用来清残影）+ **变更推送**开关。间隔/休眠/全刷周期保存后 Kindle 每轮从 `/api/schedule` 拉取自动生效；变更推送开关由服务端执行（见下） |

**变更推送**：打开「刷新设置」里的 **变更推送** 后，只要**待办或便签**有实质变化（新增 / 删除 / 改文字 / 勾选完成），服务端会在 3 秒防抖后通过 SSH 自动触发一次「推送到 Kindle」，不用再手动点预览卡上的按钮。连续多次改动合并成一次推送。改城市、短语、模块显隐、设备、刷新设置本身**不会**触发。开关状态存在 `config.json` 的 `schedule.change_push`，默认关闭；日志里可见 `[auto-push] scheduled` / `[auto-push] pushed`。前提：Mac 与 Kindle 在线、看板服务在 8788 运行。开放 API / MCP 改待办便签同样会触发（都走同一保存链路）。
| 设备设置 | 模板：Kindle PaperWhite 1 / 2 / 自定义；可改设备名、显示方向（竖/横/旋转180）、分辨率（宽×高）。换模板/方向实时改变 `/frame.png` 输出 |
| 预览卡 | 看板实时缩略图；「刷新预览」重拉图，「推送到 Kindle」通过 SSH 让设备立刻刷一屏 |

保存走 `POST /admin/api/save`：写入前备份为 `config.json.bak`，原子替换 `config.json`，同时清渲染缓存并立即重渲染，所以 Kindle 下一次拉取就能看到新内容。改城市时会同时按新坐标重新拉天气。

后台无鉴权，**只在内网使用**；要暴露到公网请自己在前面加反向代理和认证。

## 接口

| 路由 | 说明 |
|---|---|
| `GET /admin` | 管理后台页面 |
| `GET /frame.png` | 按设备分辨率 · 16 灰阶 PNG，支持 `If-None-Match` → 304；响应头带 `X-Kanban-Refresh` / `X-Kanban-Layout` 指导 Kindle 全刷或局部刷。`?page=photo&i=N` 出照片页（或请求头 `X-Kanban-Page: photo`）|
| `GET/POST /api/image` | **通用文本图**：任意文字 → Kindle 尺寸 PNG（见下） |
| `GET /` | 预览页 |
| `GET /health` | 天气来源/更新时间/缓存状态 JSON |
| `GET /refresh` | 强制重新拉取天气 |
| `GET /api/location` | 查看公网 IP 定位结果（加 `?force=1` 重探） |
| `GET /api/schedule` | Kindle 端读的刷新间隔 / 休眠时段 / 设备信息 |
| `GET /admin/api/state` | 后台首屏数据（配置 + 生效城市 + 天气摘要） |
| `POST /admin/api/save` | 保存 `todos` / `notes` / `location` / `quotes` / `modules` / `schedule` / `device` |
| `GET /admin/api/geocode?q=深圳` | 城市搜索，返回候选名字 + 经纬度 + 时区 |
| `POST /admin/api/push` | SSH 到 Kindle 触发一次刷新 |

## 开放 API（给 AI / MCP / 自动化用）

全部返回 JSON，写入共用同一把锁，改完立即落盘并让下一帧重新渲染。每条待办/便签都有稳定 `id`；不想记 id 时也可以直接传 `text` 定位（先精确后包含，匹配多条会报 409 让你说得更具体）。

### 待办

| 方法 | 路由 | 说明 |
|---|---|---|
| `GET` | `/api/v1/todos` | 列出待办，`?q=关键词` 可筛；返回 `total / pending / done` |
| `GET` | `/api/v1/todos/<id>` | 查单条 |
| `POST` | `/api/v1/todos` | 新增：`{"text":"买牛奶","done":false}` |
| `PATCH` | `/api/v1/todos/<id>` | 改文字 / 完成态：`{"text":"...","done":true}` |
| `DELETE` | `/api/v1/todos/<id>` | 按 id 删除 |
| `POST` | `/api/v1/todos/done` | 标记完成：`{"id":"..."}` 或 `{"text":"买牛奶"}` |
| `POST` | `/api/v1/todos/undone` | 标记未完成，参数同上 |
| `POST` | `/api/v1/todos/toggle` | 翻转完成态，参数同上 |
| `POST` | `/api/v1/todos/delete` | 按 id 或文字删除，参数同上 |

### 便签

| 方法 | 路由 | 说明 |
|---|---|---|
| `GET` | `/api/v1/notes` | 列出便签（最多 1 条），`?q=关键词` 可按正文筛 |
| `GET` | `/api/v1/notes/<id>` | 查单条 |
| `POST` | `/api/v1/notes` | 新增：`{"text":"路由器..."}`（已有 1 条返回 400，正文截 100 字；`title` 已废弃、不展示） |
| `PATCH` | `/api/v1/notes/<id>` | 改 `text`（截 100 字） |
| `DELETE` | `/api/v1/notes/<id>` | 按 id 删除 |
| `POST` | `/api/v1/notes/delete` | 按 id 或标题/正文删除：`{"text":"..."}` 或 `{"title":"网络"}` |

```bash
# 加一条待办
curl -X POST http://localhost:8788/api/v1/todos \
  -H 'Content-Type: application/json' -d '{"text":"下午交周报"}'

# 语音里说“把下午交周报标记完成”——不用先查 id
curl -X POST http://localhost:8788/api/v1/todos/done \
  -H 'Content-Type: application/json' -d '{"text":"下午交周报"}'

# 删一条便签（最多 1 条，用 text 或 id 定位；title 已废弃）
curl -X POST http://localhost:8788/api/v1/notes/delete \
  -H 'Content-Type: application/json' -d '{"text":"路由器..."}'
```

错误统一是 `{"ok":false,"error":"..."}`：`400` 参数缺失，`404` 没找到，`409` 匹配到多条，`405` 方法不支持。后台 `/admin` 仍可正常编辑，这些 id 会被原样保留。

### MCP：让语音里的 AI 直接调用

`mcp_server.py` 是一个零依赖的 MCP stdio 服务，内部调用上面的 HTTP API。暴露 10 个工具：

`list_todos` / `add_todo` / `update_todo` / `mark_todo_done` / `mark_todo_undone` / `delete_todo` /
`list_notes` / `add_note` / `update_note` / `delete_note`

在 `~/.workbuddy/mcp.json` 加一项（文件不存在就新建；已有则合并进 `mcpServers`，不要覆盖别的 server）：

```json
{
  "mcpServers": {
    "kindlekanban": {
      "command": "/Users/zhouchu/Projects/KindleKanban/.venv/bin/python",
      "args": ["/Users/zhouchu/Projects/KindleKanban/mcp_server.py"],
      "env": { "KANBAN_API_BASE": "http://127.0.0.1:8788" }
    }
  }
}
```

写完**不会自动生效**：在 WorkBuddy 左下角连接器管理页顶部进入自定义连接器入口，对这个新 server 点「信任」启用。之后语音里说「记一条待办：明天带伞」「把带伞那条标记完成」「删掉网络那条便签」，AI 就能直接调工具了。

### ESP32 小智（xiaozhi.me）接入

ESP32 小智不能直连本机 stdio MCP，需要在 Mac 上跑 `xiaozhi-client`：它一边连小智云的 MCP 接入点，一边拉起 `mcp_server.py`。实测版本 v2.3.0，步骤与踩坑如下。

**1. 安装（macOS 别直接 `-g`，会 EACCES）**

系统 npm 的全局目录 `/usr/local` 属 root，而 sudo 未必可用。把全局前缀改到用户目录一次即可：

```bash
npm config set prefix "$HOME/.npm-global"
echo 'export PATH="$HOME/.npm-global/bin:$PATH"' >> ~/.zshrc   # bash 用户改 ~/.bash_profile
source ~/.zshrc
npm install -g xiaozhi-client
xiaozhi --version    # 应输出版本号
```

若安装卡在 `@discordjs/opus` 编译并报 `safe-delete` 之类错误，是执行环境注入了文件删除钩子干扰编译，在**你自己的普通终端**里重装即可（不是包本身的问题）。

**2. 初始化配置**

配置必须在 HOME 目录下操作（CLI 从当前目录找 `xiaozhi.config.json`）：

```bash
cd ~ && xiaozhi config init
```

生成 `~/xiaozhi.config.json`。在 `mcpServers` 里加入（用系统 python，稳）：

```json
"kindlekanban": {
  "command": "/usr/bin/python3",
  "args": ["/Users/zhouchu/Projects/KindleKanban/mcp_server.py"]
}
```

`command` 用 `/usr/bin/python3` 而非 `.venv/bin/python`——后者是软链到工具私有 Python，脱离该环境可能失效；`mcp_server.py` 零依赖，系统 Python 3.9+ 即可。

**3. 填小智云接入点 + 启动**

登录 xiaozhi.me → MCP 配置 → 复制形如 `wss://api.xiaozhi.me/mcp/?token=xxx` 的接入点：

```bash
cd ~ && xiaozhi config set mcpEndpoint "wss://api.xiaozhi.me/mcp/?token=你的TOKEN"
xiaozhi start -d        # 后台启动
xiaozhi status          # 看是否 running
```

启动日志应出现 `kindlekanban 服务加载了 10 个工具`。之后在 xiaozhi.me 后台刷新接入点，ESP32 小智即可语音调用。

**注意**：`mcp_server.py` 内部请求 `127.0.0.1:8788`，所以**看板服务必须常开**；Mac 要醒着且网络可达。

**v2.3.0 的 daemon 路径 bug（已修复，重装/升级后需重做）**：自定义 prefix（`~/.npm-global`）下，`getProjectRoot()` 少算一层，daemon 拉起的 `dist/WebServerLauncher.js` 只是个 `export * from './backend/...'` 空壳，没有自启动逻辑，导致 `start -d` 显示"已启动"但随即秒退、`xiaozhi status` 变"未运行"。软链到空壳无效（ESM 的 `import.meta.url` 会被 realpath，与 `argv[1]` 不等，`main()` 不执行）。正确修法是改 `dist/cli/index.js` 的 `getWebServerLauncherPath()`，直接返回带 `main()` 的真实入口：

```bash
# 编辑 ~/.npm-global/lib/node_modules/xiaozhi-client/dist/cli/index.js
# 把 getWebServerLauncherPath() 里的 return 改为（先备份）：
#   return path5.join(projectRoot, "xiaozhi-client", "dist", "backend", "WebServerLauncher.js");
```

修完 `xiaozhi start -d` 后 `xiaozhi status` 应持续 running，`xiaozhi.log` 出现 `[WEBSERVER_STANDALONE] WebServer 启动成功`。备份文件为 `dist/cli/index.js.bak.kanban`。

### 城市：手填 或 按公网 IP 自动判断

`config.json` 里 `location.auto` 控制：

```jsonc
"location": {
  "auto": false,          // false = 用下面的手填坐标；true = 每次按公网 IP 探测
  "city": "深圳",
  "latitude": 22.5431,
  "longitude": 114.0579,
  "timezone": "Asia/Shanghai"
}
```

改完**不用重启**（配置按 mtime 热加载，最多 60 秒生效；急的话打开一次 `/refresh`）。

自动定位用 `ipwho.is`（中文城市名 + 经纬度 + 时区），失败回退 `ipinfo.io`，结果缓存 24 小时到 `data/geo.json`。

两点限制，所以默认关着：

- **精度只到城市级**，且看的是「公网出口 IP」。走代理 / VPN / 公司出口时，探到的往往是出口城市而不是你所在地（例：出口在杭州的线路会得到「杭州」）。
- 结果不对就直接 `auto: false` + 手填坐标，最稳。

想先看探测结果再决定：

```bash
curl http://localhost:8788/api/location          # 同时给出 configured / detected / effective
```


### /api/image —— 生成适合 Kindle 的图片

输出默认 758×1024、16 灰阶、Floyd-Steinberg 抖动，Kindle 端 `eips` 可直接上屏；带 `ETag` / 304 支持。

```bash
# GET：query 传参，换行用 %0A
curl "http://localhost:8788/api/image?title=今日安排&sub=星期三&body=买牛奶%0A写周报&footer=来自%20KindleKanban"

# POST：JSON 传参，适合长文本
curl -X POST http://localhost:8788/api/image -H 'Content-Type: application/json' -d '{
  "title": "课堂", "sub": "周三 第3-4节",
  "body": "线性代数 · 教三 302\n\n作业：习题 4.1 / 4.7\n截止：本周五 23:59",
  "footer": "KindleKanban", "align": "center"
}'
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `title` / `sub` | 空 | 标题 / 副标题（超宽自动缩字号） |
| `body` | 空 | 正文，`\n` 分段；自动换行、自动缩字号、超高截断加 `…` |
| `footer` | 空 | 页脚小字 |
| `align` | `left` | `center` 可选（整页居中排版） |
| `size` | 28 | 正文字号（12–72） |
| `w` / `h` | 758 / 1024 | 输出尺寸（适配其他墨水屏） |
| `invert` | 0 | `1` = 黑底白字 |
| `dither` | 1 | `0` = 关闭抖动（直接 16 灰阶量化） |

不带任何参数访问 `/api/image` 会返回一页接口用法示例。


## Kindle 端（PW1 已越狱 + USBNetwork）

```bash
# Mac 上分发（Kindle 走 WiFi 时）
scp kindle/kanban.sh kindle/touch-watch.sh root@<kindle_ip>:/mnt/us/
chmod +x /mnt/us/kanban.sh /mnt/us/touch-watch.sh
# Kindle 上
sh /mnt/us/kanban.sh once     # 立即刷一次
sh /mnt/us/kanban.sh          # 守护模式：间隔/休眠时段由服务端 /api/schedule 下发
sh /mnt/us/kanban.sh display  # 查看状态栏/背光设置
sh /mnt/us/kanban.sh start    # 启动守护（进看板模式：自动隐藏状态栏）
sh /mnt/us/kanban.sh stop     # 停止守护（退回 Kindle 界面：自动恢复状态栏）
```

脚本内的 `SERVER` 需改成 Mac 的局域网地址；建议在路由器为 Mac 做 DHCP 保留。

**状态栏 / 背光**：这两项不再写死。看板全屏时需要隐藏顶部状态栏（否则盖住日期），背光也可用命令行直接开——两者独立、且刷新不会重置。用 `display` 子命令设置，配置持久化到 `/mnt/us/kanban.display`：

```bash
sh /mnt/us/kanban.sh display bar on     # 显示状态栏（会盖住看板顶部）
sh /mnt/us/kanban.sh display bar off    # 隐藏状态栏（看板全屏，默认）
sh /mnt/us/kanban.sh display light 10   # 开背光，0-24（0=关背光，默认设 10）
sh /mnt/us/kanban.sh display            # 查看当前 BAR / FL
```

- `BAR=1` 显示 Kindle 原生状态栏（能看时间/电量、下拉调亮度），但会遮挡看板顶部；`BAR=0` 隐藏，看板全屏。
- `FL` 是前光强度（PW1 约 0-24），与状态栏无关——命令行即可开关背光，不必先显示状态栏。
- 两项都写进配置文件，每轮刷新自动加载，不会被重新关掉。
- **只要显示看板就隐藏状态栏**：三个入口（KUAL「立即刷新一屏」=`once`、「启动守护」=`start`、后台「推送到 Kindle」）最终都走 `update()`，开头会强制隐藏状态栏。点页脚「退出」按钮、或在 SSH 里 `sh kanban.sh stop` 会恢复状态栏；注意独占态下 framework 被冻结，KUAL 菜单本身打不开，所以「退出」按钮是设备上的唯一出口。切换只动状态栏，背光值不变。
- **看板独占模式（核心）**：看板显示时，`kanban.sh` 会给 framework 主进程 `cvm` 发 `SIGSTOP` 把它冻结（`/usr/bin/killall -s STOP cvm`，标记 `/tmp/kanban.kiosk`）。`cvm` 是 Kindle 书库 UI 的主人，被挂起后**既收不到触摸、也不会重绘主界面**，于是「点看板任意区域都不传给书库」从根上成立——不再靠事后抢屏。实测 STOP 后 `cvm` 状态为 `T`，`eips -g`/`eips -f -g`、`curl`、`lipc` 属性、WiFi 开关全部照常工作（这些是各自独立的进程/驱动，不经过 `cvm`），冻结 60s 内未被看门狗重启，`SIGCONT` 后状态回 `S`、framework 正常重绘书库。
- **只有「退出」按钮能回书库**：页脚新增「退出」按钮（竖屏最右下、横屏旋转后在另一端，与「更新」分居两端避免误触）。点它会执行 `kanban.sh exit`：停监听/守护 → `eips -c` 物理全刷把看板擦成白底 → `SIGCONT` 解冻 → `disable→enable` toggle 触发 framework 全量重绘 → 回到干净的书库首页并恢复状态栏。顺序不能改：不清屏就解冻，framework 局刷会把书库和看板叠成脏屏；只发一次 `enable`（属性本就是 enable）则收不到状态变化，屏幕会停在白屏，必须 toggle。
- **其余触摸一律忽略**：`touch-watch.sh` 用 `setsid` 独立读 `/dev/input/event0`，只认两个热区——「更新」（`once tap` 局刷拉取最新内容）和「退出」。翻页按钮（单页禁用）、页脚空白、屏幕任意其它位置全部记日志后忽略，不恢复状态栏、不回书库。3 秒内连点防抖。监听在独占态下**常驻值守**（`WAIT` 只用于心跳日志），因为 framework 冻结时 KUAL 也打不开，若监听超时退出，用户就没有「退出」按钮可点、设备会锁死在看板。监听**每轮重读** `/tmp/kanban.orient`，后台换方向后热区自动跟着切换；事件读取进程只起一个并长期运行（按字节偏移切新事件），`watch_stop()` 按 cmdline 清掉全部旧监听，避免多个进程同时读 `event0` 把一次点击分流成「时灵时不灵」。
- **屏幕守护只在冻结失败时启用**：`kiosk_freeze()` 会读 `/proc/<cvm pid>/status` 校验 `SIGSTOP` 真的把状态变成 `T`（`KIOSK_OK=1`）。冻结成功时 framework 根本不会重绘，采样 `/dev/fb0` md5 的守护既多余又费电（每 1–3 秒 dd 786KB），独占模式下不启动；只有找不到 `cvm`、或 SIGSTOP 未生效时才降级挂上约 148 秒的守护兜底。`stop`/`exit` 都会先停掉它再解冻。
- **为什么「更新」仍只用局刷**：`once tap` 的 `TAP_MODE=1` 让 `cycle_full()` 跳过「每 N 次全刷一次」，内容没变时 304 直接跳过、一次绘制都不做，屏幕始终停在干净看板。虽然冻结后全刷已不会惊动 framework，但局刷更快、无闪烁，手动刷新没必要全刷。周期全刷仍由定时拉取负责，`once full` 保留给 KUAL 菜单显式清残影。
- **页脚布局**：三个方向统一为「更新」（左下）→「上一页 / 下一页」→ 中间每日短语 → 靠右「更新于 HH:MM:SS」→「退出」（右下），整行压在屏幕底部。「待办」徽标是**未完成 / 总数**（勾完成一项数字就减一）。「更新于」取**看板本次渲染时间**，不再是天气抓取时间；手动点「更新」时设备请求带 `?force=1`，跳过服务端 60 秒帧缓存，所以同一分钟内连点也能看到秒数前进。「退出」用次墨色（`INK6`）描边与「更新」区分。翻页按钮使能态由 `render(page, total_pages)` 决定——当前只有一页（`1/1`），两个按钮都是浅灰禁用态。三个方向的热区不是估的，而是由 `board.py` 的按钮 box 经旋转公式精确算出（`landscape`: `x'=y, y'=1023-x`；`landscape_flip`: `x'=757-y, y'=x`），再各放宽约 10–16px 给手指误差；服务端在 `/frame.png` 响应头下发 `X-Kanban-Orient`（200 与 304 都带），`kanban.sh` 落到 `/tmp/kanban.orient` 供触摸脚本选热区，切换横竖屏无需改脚本。
- 监听和 framework 读同一 input 设备互不干扰；用 `setsid` 是为了让 `once` 这种一次性命令结束后监听仍能存活。
- **安全兜底**：`stop` / `exit`、守护收到 STOP 标记、以及守护被信号终止时的 `trap`，都会调用 `kiosk_release()` 解冻，**任何路径都不会把 `cvm` 永久留在 T 状态**。万一脚本异常退出导致设备锁在看板，SSH 里执行 `/usr/bin/killall -s CONT cvm` 即可恢复；最坏长按电源键重启（重启后 `cvm` 自然恢复）。`start` 用 `setsid` 启动守护，避免 SSH 会话结束时子进程被 SIGHUP 回收。
- **RTC 休眠 / 唤醒后自动重建独占态**：守护每轮 `echo mem > /sys/power/state` 进 suspend-to-RAM。内核 freezer 把已被 `SIGSTOP` 停住的 `cvm` 视为「本来就不运行」，不会阻塞休眠（设备上实测能正常睡下）。但 resume 路径不受脚本控制：powerd 可能给 framework 发 `CONT`、触发主界面重绘或刷一屏屏保，触摸监听也可能随 `/dev/input/event0` 复位而退出；而 `/tmp/kanban.kiosk` 还在，监听会继续按独占态忽略一切，设备就可能停在「书库盖着看板、点退出也没反应」的僵局。因此循环在 suspend 返回后立刻调 `kiosk_resume()`，幂等地做三件事：重新冻结 `cvm`（已是 `T` 就只补标记）、确认触摸监听存活（死了才重启，`watch_start()` 幂等不会叠加多个监听）、用 `/tmp/kanban.png` 缓存图局刷把看板重画回来（`/tmp` 是 tmpfs，RAM 不掉电）。休眠窗口内每 10 分钟唤醒一次也会走这套，所以按电源键唤醒看到的仍是看板。

**定时配置同步**：守护模式每轮开始都会请求 `/api/schedule` 读取刷新间隔、休眠时段和全刷周期，存到 `/tmp/kanban.schedule` 作断网兜底。所以后台「刷新设置」页改完设置，Kindle 下一轮自动生效，无需重新分发脚本。默认值：15 分钟一轮、23:00–05:00 休眠（休眠时每 10 分钟检查一次是否出时段）、每 3 次做一次全屏刷新。

**残影 / 全屏刷新**：`eips -g` 默认是局部刷新，快但会累积残影。现在的策略是**服务端给意图、设备端做兜底**：

- 服务端渲染 `/frame.png` 时，把「模块显隐 + 显示方向 + 分辨率 + **便签有/无**」算成版式签名（增删待办、改文字、换短语不算；但便签的**新增/删空**算），通过响应头下发：
  - `X-Kanban-Refresh: full` —— 版式签名和 Kindle 上次回传的不一致（首次拉取也算），必须全刷；
  - `X-Kanban-Refresh: partial` —— 只是内容变了，局部刷即可；
  - `X-Kanban-Refresh: none` —— 内容没变（304），不需要重画。
  - `X-Kanban-Layout` —— 当前版式签名，Kindle 存到 `/tmp/kanban.layout`，下次请求带回，所以多台设备各自判断，互不干扰。
- Kindle 端收到 `full` 就无条件 `eips -f -g` 全刷；收到 `partial` 才用 `eips -g` 局部刷；同时仍保留「每 N 次全刷一次」的兜底，防止长期局部刷新累积残影。
- **便签删空会全刷（v2）**：便签卡片是浅灰底（`PANEL=242`），局部刷擦不干净会留下一个空「白框」残影。所以便签从有到无（或反过来）时签名变化 → 服务端下发 `full` → 全刷清掉残影；单纯改便签文字仍只局刷。签名算法加了 `v2` 标记，升级后所有旧设备下一次拉取都会强制全刷一次，把历史遗留的便签白框一并清掉（只需在设备上点一次「更新」或等一轮自动刷新）。
- 手动「立即刷新」有三种：`once`（KUAL / 普通，保留「每 3 次全刷一次」兜底）、`once full`（显式清残影，强制全刷）、`once tap`（触摸「更新」专用，永不周期全刷、只局刷）。三者差别见上一条；真想强制全刷用 `sh /mnt/us/kanban.sh once full`。

全刷会有一次黑白闪烁，属于正常现象。残影还是重就把后台「全屏刷新周期」改成 `0`（每次都全刷）；想更省闪烁就调大，比如 `5`。

**模块显隐 / 设备方向**：后台开关写在 `config.json` 的 `modules` / `device`，服务端渲染时生效，Kindle 只管拉图，无需改动设备端。

**显示方向说明**：PW1/PW2 物理屏是竖的（758×1024），`eips` 无法旋转。因此无论选哪种方向，`/frame.png` 始终输出「短边×长边」的竖屏画布，保证内容不被裁切：
- **竖屏**：按竖版正常排版，文字正立，直接阅读（日常推荐）。
- **横屏**：按横向两栏排版（左日期天气、右待办便签），再整体旋转 90° 填进竖屏画布。内容完整，但需把 Kindle **横过来拿**阅读——相当于把设备当横向看板用。
自定义分辨率同理，输出恒为竖屏画布。

## 内容维护

- 日常改内容用 `/admin`；也可以直接改 `config.json`（无需重启，`/frame.png` 渲染缓存 60s 自动过期）。
- 天气 10 分钟缓存，缓存 key 带坐标（换城市一定重新拉）；断网时自动用最近一次缓存，从未成功过则用示例数据。页脚只显示「更新于 HH:MM:SS」（看板渲染时间，不是天气抓取时间），不再标注离线状态（避免和短语抢位置、也不符合用户对“离线”的直觉）——需要看数据来源时查 `/health` 的 `source` / `stale` 字段。

## 照片页（相册）

信息看板之外新增第二屏「照片页」，在 Kindle 上以电子相框方式**自动轮播**上传的照片。页面切换完全在设备上用触摸完成，无需回后台。

**上传与管理**（`/admin` → 照片）：
- 点击虚线框选图，或直接把图片拖进去；支持多选、JPG/PNG/WEBP、单张 ≤ 20MB、最多 60 张。
- 浏览器端先用 canvas 把长边压到 2000px、JPEG 0.86 再上传，服务端再等比缩到长边 ≤ 2600px 存 `data/photos/`，元数据（id / 名称 / 顺序 / 时间）在 `data/photos.json`。
- 缩略图网格用 ← → 调顺序（即轮播顺序）、✕ 删除。上传/删除/调序都即时生效，不需要点保存，也不走自动保存链路。
- 右侧预览切到照片面板时显示第一张；「刷新预览」跟随当前面板。

**Kindle 上的交互**（独占态触摸）：
- 页脚中间的「照片 / 看板」按钮（复用原翻页热区 `PAGER_ZONE`，坐标不变）点击即切换两屏。
- 照片页页脚：左下「更新」、中间「看板」（切回信息页）、「照片 N/M」计数、右下「退出」。照片等比居中、不裁切（letterbox 白边）。
- **自动轮播**：设备每成功刷新一次，照片序号 +1 并存到 `/tmp/kanban.photo.idx`，服务端按总数取模回绕。刷新间隔就是换片间隔（刷新设置里改，默认 15 分钟）。手动点「更新」也会推进一张。
- 当前页面存 `/tmp/kanban.page`（`board` / `photo`），由请求头 `X-Kanban-Page` 上报；照片页强制竖屏排版，服务端下发 `X-Kanban-Orient: portrait` 让触摸热区跟着切回竖屏，避免对不上按钮。

**渲染与全刷**：照片用 `board.render_photo()` 等比缩放居中，`to_eink_png(dither=True)` 走 Floyd-Steinberg 抖动转 16 灰阶，渐变过渡比直接量化自然。切页、换照片都会让版式签名变化（`layout_signature` 含 `page` 与当前照片 id）→ 服务端下发 `X-Kanban-Refresh: full` → Kindle `eips -f -g` 全刷，整屏图干净无残影。照片页始终全刷，闪一下属正常。

**推送**：后台通用「推送到 Kindle」只刷新当前页；照片面板右上角「推送照片到 Kindle」会先通过 SSH 写设备端 `/tmp/kanban.page=photo`、`/tmp/kanban.photo.idx=0`，再触发刷新，直接切到第 1 张照片。

**接口**（均需本机）：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/frame.png?page=photo&i=0` | 第 i 张照片的 Kindle 帧（响应头带 `X-Photo-Count` / `X-Photo-Index` / `X-Kanban-Page`）|
| GET | `/photo.png?i=0` | 单张照片灰阶预览（浏览器直看）|
| GET | `/admin/api/photo/file?id=<id>` | 缩略图原图（JPEG）|
| POST | `/admin/api/photo/upload` | JSON `{data: dataURL, name}`，上传一张 |
| POST | `/admin/api/photo/delete` | JSON `{id}` |
| POST | `/admin/api/photo/move` | JSON `{id, delta: ±1}` |
| POST | `/admin/api/push` | JSON `{page: 'photo'}` 切到照片页并刷新 |

> **注意**：照片页触摸切换依赖新版 `kindle/kanban.sh` 与 `kindle/touch-watch.sh`，升级时要把这两个脚本重新分发到 Kindle（见下方分发命令）。服务端 `/frame.png` 已兼容旧客户端：旧脚本不上报 `X-Kanban-Page` 时默认仍是信息看板页。

## 已知限制

- 信息看板 + 照片页两屏已实现；课程表页待加。
- 农历依赖 `zhdate`（纯 Python，1900-2100 年数据）。
- 字体取自 macOS 系统苹方（PingFang.ttc），迁到 Linux 需替换字体文件。
