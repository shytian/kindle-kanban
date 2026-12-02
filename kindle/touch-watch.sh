#!/bin/sh
# KindleKanban 触摸监听 v7 —— 看板独占模式
#
# 看板显示时 kanban.sh 已把 framework 主进程 cvm 用 SIGSTOP 冻结（标记
# /tmp/kanban.kiosk）。framework 被挂起后既读不到触摸、也不会重绘主界面，
# 因此"点看板任意区域都不传给书库"是从根上成立的，不再需要事后抢屏守护。
#
# 本监听只识别两个按钮，其余一律忽略：
#   · 「更新」 → 局刷拉取一次服务器最新内容（kanban.sh once tap）
#   · 「退出」 → kanban.sh exit：清屏 → 解冻 framework → 回书库首页
#   · 翻页按钮（单页禁用）/ 页脚空白 / 屏幕任意其它位置 → 全部忽略
#
# 原理：Linux evdev 每个 input_event 固定 16 字节（小端，32 位 ARM）：
#       timeval(8) + u16 type + u16 code + s32 value
#       cat 旁路读取 event0；多个进程读同一 input 设备互不干扰，不抢 framework 事件。
#       用 hexdump 把字节流转成十进制，awk 解析 ABS_X/Y(0/1) 或
#       ABS_MT_POSITION_X/Y(53/54) 得到触点坐标。
# PW1 的 cyttsp 是 screen-direct：ABS_X 0..758、ABS_Y 0..1024 == 屏幕像素。
#
# 按钮画在页脚行；横屏会整体旋转，物理坐标随方向变化。方向由 kanban.sh
# 从 /frame.png 的 X-Kanban-Orient 头写入 /tmp/kanban.orient。**监听每次循环
# 都会重读该文件**：后台改了方向时，下一轮拉图会更新画面和标记，热区随即跟着
# 切换；只在启动时读一次会导致「画面已翻转、热区还在旧方向」，按钮全部点不动。
# 三方向物理热区按 board.py 的按钮 box 经旋转公式算出（非估算）：
#   portrait       更新 x16-96  / 翻页 x98-262 / 退出 x660-744（y950-1024）
#   landscape      更新 x702-746 y924-1000 / 翻页 y758-928 / 退出 y26-98
#   landscape_flip 更新 x11-55  y26-100   / 翻页 y96-264  / 退出 y925-997
# 三个方向的「更新/退出」在手持视角下都是左下/右下，与竖屏一致。
# 热区在按钮实测边界上再放宽约 10-16px 给手指误差。
#
# 用法： sh touch-watch.sh [最长等待秒数]    （由 kanban.sh 的 watch_start 拉起）
PATH="/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
export PATH
LOG="/mnt/us/kanban.log"
EV="/dev/input/event0"
CAP="/tmp/kanban.touch.cap"
SEG="/tmp/kanban.touch.seg"        # 本轮新事件片段（由 CAP 按字节偏移切出）
PIDF="/tmp/kanban.touch.pid"
KANBAN="/mnt/us/kanban.sh"
ORIENT_FILE="/tmp/kanban.orient"
KIOSK="/tmp/kanban.kiosk"
CACHE_IMG="/tmp/kanban.png"        # kanban.sh 每轮落盘的最新看板图
TAP_LAST="/tmp/kanban.tap.last"    # 上次点击操作按钮的时间戳，用于连点防抖
PAGE_FILE="/tmp/kanban.page"       # 当前页面：board / photo，切页按钮写这里
PHOTO_IDX_FILE="/tmp/kanban.photo.idx"
SWITCH_LAST="/tmp/kanban.switch.last"  # 上次切页时间：照片页首次渲染较慢，用长防抖防止等待中重复点击翻回
WAIT="${1:-180}"

# 按当前方向文件重算热区；每次循环都调用，方向切换后无需重启监听。
# 横屏两个按钮的上下位置和竖屏相反（逻辑左端旋转后落到手持视角的左下），
# 因此 landscape 的 UPDATE/EXIT 两个 y 段与此前的版本正好对调。
load_zones() {
    CUR_ORIENT=$(cat "$ORIENT_FILE" 2>/dev/null)
    case "$CUR_ORIENT" in
        landscape)
            UPDATE_ZONE="702 746 924 1000"; PAGER_ZONE="702 746 758 928"; EXIT_ZONE="702 746 26 98" ;;
        landscape_flip)
            UPDATE_ZONE="11 55 26 100";    PAGER_ZONE="11 55 96 264";    EXIT_ZONE="11 55 925 997" ;;
        *)
            CUR_ORIENT="portrait"
            # y 下界放宽到屏幕底边 1024：实测手指点页脚按钮时常落在 y≈1020 附近。
            UPDATE_ZONE="16 96 950 1024"; PAGER_ZONE="98 262 950 1024";  EXIT_ZONE="660 744 950 1024" ;;
    esac
}
load_zones
ORIENT="$CUR_ORIENT"

log() { echo "[$(date '+%m-%d %H:%M:%S')] $1" >> "$LOG"; }

# 解析一段事件字节流里第一段触摸的坐标，输出 "x y"；解析不到输出 "none"
read_xy() {
    hexdump -v -e '16/1 "%u " "\n"' "$1" 2>/dev/null | awk '
        NF >= 16 {
            t = $9  + $10 * 256
            c = $11 + $12 * 256
            v = $13 + $14 * 256 + $15 * 65536 + $16 * 16777216
            if (v > 2147483647) v -= 4294967296
            if (t == 3 && (c == 0 || c == 53) && !hx) { x = v; hx = 1 }
            if (t == 3 && (c == 1 || c == 54) && !hy) { y = v; hy = 1 }
        }
        END { if (hx && hy) print x, y; else print "none" }
    '
}

# in_zone "xmin xmax ymin ymax" X Y
in_zone() {
    printf '%s\n' "$1" | awk -v x="$2" -v y="$3" '
        NF >= 4 && x >= $1 && x <= $2 && y >= $3 && y <= $4 { f = 1 }
        END { exit f ? 0 : 1 }'
}

# 读取进程整 lifetime 只起一个：反复「杀掉 cat → 截断 → 重启」实测会出现
# 重启后的 cat 立刻消失、之后所有点击都收不到的情况（按钮时灵时不灵）。
# 改为持续把事件追加进 CAP，用 MARK 字节偏移只解析本轮新增的部分。
: > "$CAP" 2>/dev/null
cat "$EV" >> "$CAP" 2>/dev/null &
CPID=$!
MARK=0
echo $$ > "$PIDF"
# 退出时只清理读事件的 cat 子进程：pid 文件由 watch_stop 统一删除，
# 避免旧监听退出时误删「刚被 watch_start 拉起的新监听」写的 pid 文件。
trap 'kill "$CPID" 2>/dev/null; exit 0' INT TERM
log "touch watch start (pid $$, orient=${ORIENT}, update=[${UPDATE_ZONE}] pager=[${PAGER_ZONE}] exit=[${EXIT_ZONE}])"

i=0
while :; do
    # 独占标记消失（有人执行了 exit/stop）→ 结束值守。
    # 独占态下不因 WAIT 超时退出：framework 冻结时 KUAL 也打不开，若监听
    # 超时退出，用户就再也没有「退出」按钮可点，设备会锁死在看板。
    [ -f "$KIOSK" ] || { log "kiosk flag gone, watch exits"; break; }

    # 后台改方向后，下一轮拉图会重写 orient 标记并翻转画面；这里同步重算热区。
    # 只在启动时读一次会导致「画面已翻、热区没翻」——按钮全部点不动的根因。
    FILE_ORIENT=$(cat "$ORIENT_FILE" 2>/dev/null)
    [ -z "$FILE_ORIENT" ] && FILE_ORIENT="portrait"
    if [ "$FILE_ORIENT" != "$CUR_ORIENT" ]; then
        log "orientation changed ($CUR_ORIENT -> $FILE_ORIENT), reload touch zones"
        load_zones
    fi

    sleep 1
    SZ=$(wc -c < "$CAP" 2>/dev/null)
    case "$SZ" in ''|*[!0-9]*) SZ=0 ;; esac
    if [ "$SZ" -gt "$MARK" ]; then
        # 等手指抬起、这一帧事件写完，再按 MARK 切出本轮新增的字节
        sleep 1
        SZ=$(wc -c < "$CAP" 2>/dev/null)
        case "$SZ" in ''|*[!0-9]*) SZ=$MARK ;; esac
        if [ "$SZ" -gt "$MARK" ]; then
            dd if="$CAP" of="$SEG" bs=1 skip="$MARK" count=$((SZ - MARK)) 2>/dev/null
        else
            : > "$SEG"
        fi
        MARK=$SZ
        XY=$(read_xy "$SEG")
        X=${XY%% *}
        Y=${XY##* }
        case "$X" in ''|*[!0-9]*) X=-1; Y=-1; XY=none ;; esac

        # 连点防抖：3 秒内只认一次操作，避免手指没抬干净被解释成多次点击
        now=$(date +%s)
        last=$(cat "$TAP_LAST" 2>/dev/null || echo 0)
        case "$last" in ''|*[!0-9]*) last=0 ;; esac
        if [ $((now - last)) -lt 3 ]; then
            log "tap (x=$X y=$Y) -> debounced"
            continue
        fi

        # ── 退出：唯一能离开看板、回到书库首页的入口 ──
        if [ "$XY" != "none" ] && in_zone "$EXIT_ZONE" "$X" "$Y"; then
            echo "$now" > "$TAP_LAST"
            log "EXIT button tapped (x=$X y=$Y) -> leaving kiosk to library home"
            # 独立会话拉起 exit，它会清屏/解冻/回首页/停守护，并 watch_stop 掉本监听。
            # 这里立刻结束自己，避免与 exit 里的 watch_stop 竞态。
            setsid sh "$KANBAN" exit </dev/null >/dev/null 2>&1 &
            kill "$CPID" 2>/dev/null
            exit 0
        fi

        # ── 更新：局刷拉取一次（内容没变则 304 跳过，画面不动）──
        if [ "$XY" != "none" ] && in_zone "$UPDATE_ZONE" "$X" "$Y"; then
            echo "$now" > "$TAP_LAST"
            log "UPDATE button tapped (x=$X y=$Y) -> manual pull (partial only)"
            [ -f "$CACHE_IMG" ] && eips -g "$CACHE_IMG" >/dev/null 2>&1
            setsid sh "$KANBAN" once tap </dev/null >/dev/null 2>&1 &
            continue
        fi

        # ── 切页：原「翻页」热区现在是「照片 / 看板」切换按钮 ──
        # 翻转页面标记并拉一次新页：版式签名变化 → 服务端下发 full 全刷，
        # 整屏图干净无残影。切到照片页时从第 1 张开始。
        if [ "$XY" != "none" ] && in_zone "$PAGER_ZONE" "$X" "$Y"; then
            # 切页专用防抖：SERVER 地址修好后，切页端到端实测约 4 秒
            # （点击→全刷完成）。防抖 10 秒既覆盖整个切换周期、挡住等待中的
            # 重复点击，又不会长到让用户觉得"点了没反应、过很久突然跳回去"。
            # 注：0-3 秒内重复点击已由上方 TAP_LAST 防抖挡住，这里管 3-10 秒。
            sw_now=$(date +%s)
            sw_last=$(cat "$SWITCH_LAST" 2>/dev/null || echo 0)
            case "$sw_last" in ''|*[!0-9]*) sw_last=0 ;; esac
            if [ $((sw_now - sw_last)) -lt 10 ]; then
                log "SWITCH ignored: within 10s debounce (last=$sw_last)"
                echo "$now" > "$TAP_LAST"
                continue
            fi
            echo "$sw_now" > "$SWITCH_LAST"
            echo "$now" > "$TAP_LAST"
            CUR_PAGE=$(cat "$PAGE_FILE" 2>/dev/null || echo board)
            case "$CUR_PAGE" in
                photo) NEW_PAGE=board ;;
                *)     NEW_PAGE=photo; echo 0 > "$PHOTO_IDX_FILE" ;;
            esac
            echo "$NEW_PAGE" > "$PAGE_FILE"
            log "SWITCH button tapped (x=$X y=$Y) -> $CUR_PAGE => $NEW_PAGE"
            # 用 full 模式拉新页：整屏切换必须全刷清残影（framework 已冻结，安全）
            setsid sh "$KANBAN" once full </dev/null >/dev/null 2>&1 &
            continue
        fi

        # ── 其余一切：页脚空白、屏幕任意位置 ──
        # 全部忽略。framework 已被冻结，这些触摸本来也到不了书库。
        log "tap (x=${X:-?} y=${Y:-?}) -> ignored (kiosk mode)"
        continue
    fi
    i=$((i+1))
    # WAIT 只用于日志计数，不再作为退出条件（见上方 KIOSK 判断）
    [ "$i" -ge "$WAIT" ] && { log "touch watch heartbeat (${WAIT}s, still on duty)"; i=0; }
done
kill "$CPID" 2>/dev/null
# 只删属于自己的 PID 文件：旧监听退出时若删掉新监听写的文件，
# watch_start 会误判「没有监听」而再起一个，最终叠加多个监听分流点击事件。
[ "$(cat "$PIDF" 2>/dev/null)" = "$$" ] && rm -f "$PIDF"
log "touch watch end"
exit 0
