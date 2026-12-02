#!/bin/sh
# KindleKanban Kindle 端拉取脚本（PW1 / 越狱 + USBNetwork）
# 用法：
#   sh /mnt/us/kanban.sh once       # 刷一次（听服务端：全刷/局部刷）
#   sh /mnt/us/kanban.sh once full  # 强制全刷一次
#   sh /mnt/us/kanban.sh test       # 只诊断不刷屏
#   sh /mnt/us/kanban.sh         # 守护模式：RTC 唤醒 + 定时刷新
#                                # 间隔/休眠时段由服务端 /api/schedule 下发（默认 15 分钟，23:00-05:00 不刷新）

PATH="/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
export PATH

SERVER="http://192.168.31.191:8788"   # Mac 局域网地址（建议路由器做 DHCP 保留）
# 服务端地址覆盖：后台点「推送到 Kindle」时，服务端通过 SSH 把当前真正
# 可达的 Mac IP（USB=192.168.15.x / WiFi=192.168.31.x）写到这里。
# Kindle 插着 USB 且不开 WiFi 时，硬编码的 WiFi 地址会连不上 → http 000。
SERVER_OVERRIDE="/tmp/kanban.server"
if [ -f "$SERVER_OVERRIDE" ]; then
    _srv=$(tr -d '\r\n ' < "$SERVER_OVERRIDE" 2>/dev/null)
    [ -n "$_srv" ] && SERVER="$_srv"
fi
INTERVAL=1800                          # 默认 30 分钟（仅断网且无缓存时兜底）
SLEEP_START="23:00"                    # 默认休眠起点
SLEEP_END="05:00"                      # 默认休眠终点
FULL_EVERY=3                           # 每 N 次刷新做一次全刷（0/1 = 每次全刷，清残影）
CYCLE_FILE="/tmp/kanban.cycle"          # 自动刷新计数
LOG="/mnt/us/kanban.log"
TMP_IMG="/tmp/kanban.png"
ETAG_FILE="/tmp/kanban.etag"
LAYOUT_FILE="/tmp/kanban.layout"      # 服务端算出的版式签名，回传用于判断全刷/局部刷
SCHED_FILE="/tmp/kanban.schedule"      # 服务端下发的定时配置缓存
ORIENT_FILE="/tmp/kanban.orient"       # 当前排版方向（portrait/landscape/landscape_flip），触摸热区据此选择
LOCK="/tmp/kanban.lock"
ONCE_LOCK="/tmp/kanban_once.lock"
UPDATING="/tmp/kanban.updating"       # 刷新互斥哨兵（内容 = 开始时间戳）
UPDATING_TTL=120                      # 哨兵有效期，超时视为上次刷新异常残留
STOP="/mnt/us/stop_kanban"
DISPLAY_FILE="/mnt/us/kanban.display"  # 显示配置：BAR=0/1 状态栏显隐，FL=0-24 背光强度
BAR_STATE="/tmp/kanban.barstate"       # 已实际下发给 framework 的状态栏状态（避免重复 lpicset 触发重绘）
KIOSK="/tmp/kanban.kiosk"              # 独占态标记：framework(cvm) 已被 SIGSTOP 冻结
PAGE_FILE="/tmp/kanban.page"           # 当前页面：board=信息看板 / photo=照片页（触摸切页写这里）
PHOTO_IDX_FILE="/tmp/kanban.photo.idx" # 照片轮播：当前显示第几张（0-based，服务端按总数取模）
PHOTO_CNT_FILE="/tmp/kanban.photo.cnt" # 服务端下发的最新照片总数，供轮播取模

log() { echo "[$(date '+%m-%d %H:%M:%S')] $1" >> "$LOG"; }

# 是否已有刷新在跑：手动点图标与守护定时刷新并发时，两者会抢同一个
# /tmp/kanban.png 并同时调用 eips，导致花屏，因此后到的一方跳过。
# 用时间戳判断，进程被强杀留下的陈旧哨兵超过 TTL 后自动失效。
updating_busy() {
    [ -f "$UPDATING" ] || return 1
    T=$(cat "$UPDATING" 2>/dev/null)
    case "$T" in ''|*[!0-9]*) return 1 ;; esac
    NOW=$(date +%s)
    [ $((NOW - T)) -lt "$UPDATING_TTL" ]
}

# 从服务端拉取定时配置（刷新间隔 / 休眠时段），落本地缓存；断网沿用缓存
load_schedule() {
    curl -s -m 10 "$SERVER/api/schedule" -o /tmp/kanban.sched.tmp 2>/dev/null
    if [ -s /tmp/kanban.sched.tmp ]; then
        cp /tmp/kanban.sched.tmp "$SCHED_FILE" 2>/dev/null
    fi
    [ -s "$SCHED_FILE" ] || return 1
    local sec start end full orient
    sec=$(sed -n 's/.*"interval_seconds"[[:space:]]*:[[:space:]]*\([0-9]*\).*/\1/p' "$SCHED_FILE")
    start=$(sed -n 's/.*"sleep_start"[[:space:]]*:[[:space:]]*"\([0-9:]*\)".*/\1/p' "$SCHED_FILE")
    end=$(sed -n 's/.*"sleep_end"[[:space:]]*:[[:space:]]*"\([0-9:]*\)".*/\1/p' "$SCHED_FILE")
    full=$(sed -n 's/.*"full_refresh_every"[[:space:]]*:[[:space:]]*\([0-9]*\).*/\1/p' "$SCHED_FILE")
    # 方向：页脚按钮/刷新图标的物理位置随旋转变化，落一份给 touch-watch.sh 选热区
    orient=$(sed -n 's/.*"orientation"[[:space:]]*:[[:space:]]*"\([a-z_-]*\)".*/\1/p' "$SCHED_FILE")
    [ -n "$sec" ]   && INTERVAL=$sec
    [ -n "$start" ] && SLEEP_START=$start
    [ -n "$end" ]   && SLEEP_END=$end
    [ -n "$full" ]  && FULL_EVERY=$full
    [ -n "$orient" ] && echo "$orient" > "$ORIENT_FILE"
    return 0
}

# 判断当前时间是否落在休眠时段（支持跨午夜，如 23:00-05:00）
min_of() { echo $((10#${1%%:*} * 60 + 10#${1##*:})); }
in_sleep() {
    local now start end n s e
    now=$(min_of "$(date '+%H:%M')")
    start=$(min_of "$SLEEP_START"); end=$(min_of "$SLEEP_END")
    n=$now; s=$start; e=$end
    if [ "$s" -lt "$e" ]; then
        [ "$n" -ge "$s" ] && [ "$n" -lt "$e" ] && return 0
    else
        # 跨午夜：now>=start 或 now<end
        [ "$n" -ge "$s" ] || [ "$n" -lt "$e" ] && return 0
    fi
    return 1
}

wifi_on() {
    lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null
    N=0
    while [ $N -lt 15 ]; do
        ip route | grep -q default && return 0
        sleep 1; N=$((N+1))
    done
    return 1
}
wifi_off() { lipc-set-prop com.lab126.cmd wirelessEnable 0 2>/dev/null; }

# 隐藏/恢复 Kindle 顶部状态栏（"xx的Kindle"、飞行/电池、时间）
# 注意：disable 后 framework 会重绘一次主界面，所以必须在画看板【之前】调用
bar_hide() { lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null; sleep 1; }
bar_show() { lipc-set-prop com.lab126.pillow disableEnablePillow enable 2>/dev/null; }

# ── 显示配置：状态栏显隐 + 背光强度（持久化到 /mnt/us/kanban.display）──
# BAR=1 显示状态栏（会盖住看板顶部），BAR=0 隐藏（看板全屏，默认）
# FL=0..24 背光强度，0=关背光（默认）；PW1 常见上限 24
SHOW_BAR=0
FL_LEVEL=0
load_display() {
    SHOW_BAR=0; FL_LEVEL=0
    [ -f "$DISPLAY_FILE" ] || return 0
    local bar fl
    bar=$(sed -n 's/^BAR=//p' "$DISPLAY_FILE" | head -1)
    fl=$(sed -n 's/^FL=//p' "$DISPLAY_FILE" | head -1)
    [ "$bar" = "1" ] && SHOW_BAR=1
    case "$fl" in ''|*[!0-9]*) FL_LEVEL=0 ;; *) FL_LEVEL=$fl ;; esac
}
# 立即应用显示设置（不写文件；由 display 命令负责落盘）
apply_display() {
    if [ "$SHOW_BAR" = "1" ]; then bar_show; else bar_hide; fi
    echo "$SHOW_BAR" > "$BAR_STATE"
    lipc-set-prop com.lab126.powerd flIntensity "$FL_LEVEL" 2>/dev/null
}
display_status() {
    load_display
    echo "BAR=$SHOW_BAR FL=$FL_LEVEL"
}
# 切换状态栏显隐并持久化，背光值保持不变（供 start/stop/刷新调用）
# 重要：pillow 属性一变，framework 就会重绘一次主界面，而这次重绘可能比我们的
# eips 晚几秒落到屏幕上，把看板盖成书库。所以只有状态真的变了才发 lpicset，
# 否则每轮刷新都会平白触发一次 framework 重绘。
set_bar() {
    load_display                       # 读出 FL_LEVEL（保留背光设置）
    local prev
    prev=$(cat "$BAR_STATE" 2>/dev/null)
    printf 'BAR=%s\nFL=%s\n' "$1" "$FL_LEVEL" > "$DISPLAY_FILE"
    SHOW_BAR=$1
    if [ "$SHOW_BAR" != "$prev" ]; then
        if [ "$SHOW_BAR" = "1" ]; then bar_show; else bar_hide; fi
        echo "$SHOW_BAR" > "$BAR_STATE"
        log "status bar -> $([ "$SHOW_BAR" = "1" ] && echo show || echo hide), FL=$FL_LEVEL"
    fi
    lipc-set-prop com.lab126.powerd flIntensity "$FL_LEVEL" 2>/dev/null
}

# 触摸监听：看板显示时挂一个独立进程，独占模式下只认「更新」/「退出」。
# 用 setsid 脱离会话，否则 once 这种一次性命令结束后监听会被一起回收。
# 幂等：PID 还活着就直接返回，RTC resume 后反复调它不会叠加多个监听。
TOUCH_WATCH="/mnt/us/touch-watch.sh"
TOUCH_PID="/tmp/kanban.touch.pid"
watch_start() {
    if [ -f "$TOUCH_PID" ] && kill -0 "$(cat "$TOUCH_PID" 2>/dev/null)" 2>/dev/null; then
        return 0
    fi
    watch_stop                         # 清掉陈旧/失效的 PID 文件
    local wait=$(( ${INTERVAL:-1800} + 60 ))
    setsid sh "$TOUCH_WATCH" "$wait" </dev/null >/dev/null 2>&1 &
    log "kiosk: touch watch started"
}
watch_stop() {
    # 不能只杀 PID 文件里那一个：早期版本的监听不会因 WAIT 超时退出，反复
    # watch_start 会遗留一堆孤儿，多个 cat 同时读 event0 会把一次点击的事件
    # 分流，表现为「按钮时灵时不灵」。按 cmdline 把全部监听清干净。
    local p c
    for p in /proc/[0-9]*; do
        c=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null) || continue
        case "$c" in
            *"$TOUCH_WATCH"*) kill "${p##*/}" 2>/dev/null ;;
        esac
    done
    rm -f "$TOUCH_PID"
}

# ── 独占模式：冻结 framework 主进程 cvm ──────────────────────────────────
# 看板只是画在 framebuffer 上的覆盖层，framework(cvm, PID 见 pgrep cvm) 才是
# 书库 UI 的主人。以往 framework 一重绘就把书库盖上来，点「更新」时最明显，
# 只能靠屏幕守护事后重画。这里从根上断掉：给 cvm 发 SIGSTOP，它被挂起后
# 既收不到触摸、也不会重绘主界面，看板就成了真正的独占屏。
#
# 实测（PW1 / 5.3.x）：STOP 后 cvm 状态变 T，eips -g/-f -g、curl、lipc 属性、
# WiFi 开关全部照常工作（这些是各自独立的进程/驱动，不经过 cvm）；冻结 60s
# 内 cvm 未被看门狗重启；CONT 后状态回 S，framework 正常重绘书库首页。
# 幂等：已冻结就只补写标记，不重复发信号。
KIOSK_OK=0                         # 冻结是否真的生效；失败时降级回屏幕守护
kiosk_freeze() {
    local pid state
    KIOSK_OK=0
    pid=$(pgrep cvm | head -1)
    if [ -z "$pid" ]; then
        log "kiosk: cvm not found, fall back to screen guard"
        rm -f "$KIOSK"
        return 1
    fi
    state=$(grep '^State:' "/proc/$pid/status" 2>/dev/null | awk '{print $2}')
    echo 1 > "$KIOSK"
    [ "$state" = "T" ] && { KIOSK_OK=1; return 0; }
    /usr/bin/killall -s STOP cvm 2>/dev/null
    sleep 1
    state=$(grep '^State:' "/proc/$pid/status" 2>/dev/null | awk '{print $2}')
    if [ "$state" != "T" ]; then
        log "kiosk: SIGSTOP failed (state=$state), fall back to screen guard"
        rm -f "$KIOSK"             # 别让 touch-watch 误以为还在独占态
        return 1
    fi
    KIOSK_OK=1
    log "kiosk: framework frozen (cvm pid=$pid, SIGSTOP)"
    return 0
}

# 解冻：恢复 framework，让它重新接管屏幕（退出看板 / 停止守护时调用）
kiosk_release() {
    KIOSK_OK=0
    /usr/bin/killall -s CONT cvm 2>/dev/null
    rm -f "$KIOSK"
    log "kiosk: framework released (cvm, SIGCONT)"
}

# ── RTC suspend 回来后重建独占态 ────────────────────────────────────────
# suspend-to-RAM 时内核 freezer 会挂起所有用户态进程；cvm 本来就被 SIGSTOP
# 停住，内核把它视为"已不运行"，不会阻塞 suspend（设备上实测 echo mem 后
# 整机能正常睡下）。但 resume 路径不受我们控制：powerd 可能给 framework 发
# CONT、触发主界面重绘，或刷一屏屏保/解锁提示把看板盖掉；触摸监听也可能
# 因 /dev/input/event0 在 resume 时复位而退出。更麻烦的是 /tmp/kanban.kiosk
# 标记还在，touch-watch 会继续按独占态忽略一切，设备就成了"书库盖着看板、
# 点退出也失效"的僵局。
# 因此每次从 suspend 返回都无条件做三件幂等的事：重新冻结 cvm、确认监听
# 存活、用上一轮缓存图把画面重画回看板。/tmp 是 tmpfs，RAM 不掉电图还在。
kiosk_resume() {
    log "kiosk: resume -> rebuilding exclusive mode"
    # 冻结失败也继续往下重画：降级路径下 framework 可能已被 powerd 唤醒，
    # 至少要用缓存图把看板盖回来，别让屏幕停在书库/屏保上。
    kiosk_freeze && watch_start
    RSIZE=$(wc -c < "$TMP_IMG" 2>/dev/null || echo 0)
    case "$RSIZE" in ''|*[!0-9]*) RSIZE=0 ;; esac
    if [ "$RSIZE" -gt 5000 ]; then
        sleep 1                        # 等 e-ink 驱动从 suspend 恢复
        eips -g "$TMP_IMG" >/dev/null 2>&1
        log "kiosk: board repainted after resume"
    fi
    return 0
}

# ── 退出独占模式 → 回到书库首页 ────────────────────────────────────────
# 顺序很关键（已在设备上逐帧抓屏验证）：
#   1) 先 eips -c 物理全刷清屏，把 framebuffer 上的看板彻底擦掉。
#      若跳过这步直接解冻，framework 用局刷重绘书库，会和看板叠成
#      "书单 + 看板页脚" 的脏屏（probe_restored.png 就是反例）。
#   2) 再 CONT 解冻 cvm。
#   3) 恢复状态栏（pillow 属性变化触发 framework 重绘主界面），此时屏幕
#      底子是干净的，画出来的就是完整书库首页。
#   4) 兜底显式切回 home booklet，防止停在某个阅读/设置页面。
# 注意：调用前必须已 eips -c 清过屏（framework 冻结时不会重绘，不会抢屏）。
# 关键：必须做 disable→enable 的 toggle。只发一次 enable 时属性往往已经是
# enable，framework 收不到状态变化就不会全量重画主界面，实测会停在白屏。
framework_home() {
    kiosk_release
    sleep 1
    lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null
    sleep 1
    bar_show
    sleep 2
    load_display
    printf 'BAR=1\nFL=%s\n' "$FL_LEVEL" > "$DISPLAY_FILE"
    echo 1 > "$BAR_STATE"
}

# 完整退出：停监听/守护 → 清白屏 → 解冻 → 回书库首页。
# 「清白屏」必须在「停守护」之前：守护 trap 里的 kiosk_release 会抢先 CONT，
# 若当时屏幕还是看板，framework 就会把它和书库叠在一起。清成白底后，
# 无论谁先解冻，framework 重绘出来的都是干净界面。
leave_kiosk() {
    watch_stop
    guard_stop
    touch "$STOP"
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
    eips -c >/dev/null 2>&1
    sleep 2
    [ -f "$LOCK" ] && kill "$(cat $LOCK)" 2>/dev/null
    rm -f "$LOCK" "$UPDATING"
    sleep 1
    framework_home
    log "kiosk: left to library home"
}

# 每轮只调一次：递增计数，判断本轮是否该全刷。
# 手动推送时 FORCE_FULL=1，永远全刷，避免残影累积。
TAP_MODE=0                         # 触摸「更新」置 1，跳过周期全刷（见 once tap）
cycle_full() {
    N=$(cat "$CYCLE_FILE" 2>/dev/null || echo 0)
    case "$N" in ''|*[!0-9]*) N=0 ;; esac
    N=$((N + 1))
    echo "$N" > "$CYCLE_FILE"
    [ "$FORCE_FULL" = "1" ] && return 0
    # 触摸「更新」是轻触：跳过"每 N 次全刷"兜底，否则 1/3 概率仍会
    # eips -f -g 全刷 → framework 重绘 → 书库浮现。周期全刷交给定时拉取。
    [ "$TAP_MODE" = "1" ] && return 1
    case "$FULL_EVERY" in ''|*[!0-9]*) FULL_EVERY=3 ;; esac
    [ "$FULL_EVERY" -le 1 ] && return 0
    [ $((N % FULL_EVERY)) -eq 1 ]
}

# eips -g 默认是局部刷新（残影会叠）；-f 才是全刷（闪一下但干净）。
paint_image() {
    if [ "$FULL_NOW" = "1" ]; then
        eips -f -g "$TMP_IMG" >/dev/null
        echo "full"
    else
        eips -g "$TMP_IMG" >/dev/null
        echo "partial"
    fi
}

# ── 屏幕守护 ────────────────────────────────────────────────────────────
# 看板只是画在 framebuffer 上的覆盖层，framework 完全不知道它的存在。只要
# framework 有一次重绘（点了"更新"按钮、翻页动画收尾、书架缩略图解码完），
# 它就会按脏区域把看板盖掉——墨水屏上的表现就是"点完更新，冒出书库内容"。
# 这台 PW1 上没有 evtest --grab、没有 uinput、也没有编译器，无法在内核层
# 截获触摸，所以改用"事后守护"：定期校验 framebuffer，发现被改就立刻重画。
GUARD="/tmp/kanban.guard.pid"

fb_hash() { dd if=/dev/fb0 bs=786432 count=1 2>/dev/null | md5sum | cut -c1-16; }

guard_stop() {
    [ -f "$GUARD" ] && kill "$(cat "$GUARD" 2>/dev/null)" 2>/dev/null
    rm -f "$GUARD"
}

# guard_start <看板图> [检查轮数]
#
# 兜底机制：framework 偶尔会重绘把看板盖掉（点屏幕、切状态栏、书目缩略图解码
# 完成等），盖掉后如果没人管，屏幕就一直停在"书库 + 看板残留"的叠加态。
#
# 分两阶段：前 40 轮密集采样（连续 4 次采样约 320ms + 睡 1 秒 ≈ 1.3 秒/轮），
# 之后 30 轮稀疏（2 次采样 + 睡 3 秒 ≈ 3.2 秒/轮）。合计约 148 秒。
# busybox 的 sleep 不支持小数，所以"高频"靠一轮内连续采样实现，而不是小数 sleep。
guard_start() {
    guard_stop
    local ref
    ref=$(fb_hash)
    [ -z "$ref" ] && return 0
    setsid sh -c '
        ref="$1"; img="$2"; n="$3"; i=0; fixes=0
        chk() {
            cur=$(dd if=/dev/fb0 bs=786432 count=1 2>/dev/null | md5sum | cut -c1-16)
            if [ "$cur" != "$ref" ]; then
                echo "[$(date "+%m-%d %H:%M:%S")] screen covered by framework -> repaint board" >> /mnt/us/kanban.log
                eips -g "$img" >/dev/null 2>&1 || return 1
                ref=$(dd if=/dev/fb0 bs=786432 count=1 2>/dev/null | md5sum | cut -c1-16)
                fixes=$((fixes+1))
            fi
            return 0
        }
        while [ "$i" -lt "$n" ]; do
            if [ "$i" -lt 40 ]; then samples=4; pause=1; else samples=2; pause=3; fi
            k=0
            while [ "$k" -lt "$samples" ]; do
                chk || exit 0
                k=$((k+1))
            done
            grep -q "^BAR=0" /mnt/us/kanban.display 2>/dev/null || exit 0
            [ -f /mnt/us/stop_kanban ] && exit 0
            # 防御性上限：万一 framework 在反复重绘，别让守护跟着空转烧电
            [ "$fixes" -ge 12 ] && exit 0
            sleep "$pause"
            i=$((i+1))
        done
        rm -f /tmp/kanban.guard.pid
    ' sh "$ref" "$1" "${2:-70}" </dev/null >/dev/null 2>&1 &
    echo $! > "$GUARD"
}

fetch_frame() {
    set -- -s -m 25 -D /tmp/kanban.hdr -o "$TMP_IMG" -w '%{http_code}'
    [ -f "$ETAG_FILE" ]   && set -- "$@" -H "If-None-Match: $(cat "$ETAG_FILE")"
    [ -f "$LAYOUT_FILE" ] && set -- "$@" -H "X-Kanban-Layout: $(cat "$LAYOUT_FILE")"
    # 上报当前页面与照片序号：服务端据此渲染看板或对应照片；页面/照片切换
    # 会让版式签名变化 → 服务端下发 full 全刷，整屏图干净无残影。
    CUR_PAGE=$(cat "$PAGE_FILE" 2>/dev/null || echo board)
    case "$CUR_PAGE" in photo) ;; *) CUR_PAGE=board ;; esac
    PHOTO_IDX=$(cat "$PHOTO_IDX_FILE" 2>/dev/null || echo 0)
    case "$PHOTO_IDX" in ''|*[!0-9]*) PHOTO_IDX=0 ;; esac
    set -- "$@" -H "X-Kanban-Page: $CUR_PAGE"
    # 手动点「更新」时加 ?force=1 跳过服务端 60 秒帧缓存，
    # 否则同一分钟内的点击会拿到旧图/304，页脚「更新于」纹丝不动。
    QS="page=$CUR_PAGE"
    [ "$CUR_PAGE" = "photo" ] && QS="$QS&i=$PHOTO_IDX"
    [ "$TAP_MODE" = "1" ] && QS="$QS&force=1"
    URL="$SERVER/frame.png?$QS"
    curl "$@" "$URL"
}

# 从响应头里取服务端给的刷新意图和版式签名
read_headers() {
    SRV_REFRESH=$(grep -i '^x-kanban-refresh:' /tmp/kanban.hdr \
                  | sed 's/^[^:]*: *//' | tr -d '\r' | tail -1)
    SRV_LAYOUT=$(grep -i '^x-kanban-layout:' /tmp/kanban.hdr \
                 | sed 's/^[^:]*: *//' | tr -d '\r' | tail -1)
    [ -n "$SRV_LAYOUT" ] && echo "$SRV_LAYOUT" > "$LAYOUT_FILE"
    # 方向以服务端响应头为准（每次拉图都同步，304 也带），供 touch-watch.sh 选热区
    SRV_ORIENT=$(grep -i '^x-kanban-orient:' /tmp/kanban.hdr \
                 | sed 's/^[^:]*: *//' | tr -d '\r' | tail -1)
    [ -n "$SRV_ORIENT" ] && echo "$SRV_ORIENT" > "$ORIENT_FILE"
    # 照片总数：用于轮播取模（服务端保证下界，缺头则保留上次值）
    SRV_PHOTO_CNT=$(grep -i '^x-photo-count:' /tmp/kanban.hdr \
                    | sed 's/^[^:]*: *//' | tr -d '\r' | tail -1)
    case "$SRV_PHOTO_CNT" in
        ''|*[!0-9]*) ;;
        *) echo "$SRV_PHOTO_CNT" > "$PHOTO_CNT_FILE" ;;
    esac
}

update() {
    # 与另一次刷新（守护定时 / 手动点图标）互斥，避免抢同一张图、同时刷屏
    if updating_busy; then
        log "update skipped: another refresh in progress"
        return 0
    fi
    date +%s > "$UPDATING"
    FORCE_FULL="${1:-0}"       # 只有显式 `once full` 才为 1
    # 这里故意不写 "Refreshing..." 提示文字：它是一次额外的 eips 绘制，
    # 若本轮 304 不重画就会残留在屏幕上。当年为擦它把手动刷新升级成
    # `once full`（eips -f -g 全刷），全刷会惊动 framework 重绘主界面，
    # 于是点「更新」时书库内容冒了出来。去掉文字即可让触摸刷新回到局刷。
    SRV_REFRESH=""
    SRV_LAYOUT=""
    FULL_NOW=0
    PAINTED=0
    log "cycle start (force_full=$FORCE_FULL)"
    lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null
    # 显示看板时强制隐藏状态栏（写配置，刷新不还原）；背光按用户设置保留。
    # 若状态栏刚从"显示"切到"隐藏"，framework 会重绘主界面，本轮必须强制重画覆盖。
    BAR_BEFORE=$(sed -n 's/^BAR=//p' "$DISPLAY_FILE" 2>/dev/null | head -1)
    BAR_JUST_HIDDEN=0
    [ "$BAR_BEFORE" = "1" ] && BAR_JUST_HIDDEN=1
    set_bar 0

    # 先探测当前网络是否已能连到服务端（USBNetwork 直连时无需开 WiFi，
    # 省掉 wifi_on 白等 15 秒）；不通再尝试唤醒 WiFi。
    if curl -s -m 3 -o /dev/null "$SERVER/health"; then
        :
    else
        wifi_on || log "wifi timeout, try current network (usbnet?)"
    fi

    CODE=$(fetch_frame)
    read_headers
    if cycle_full; then FULL_NOW=1; fi
    # 服务端说版式变了就无条件全刷；否则沿用本地的每 N 次全刷兜底
    [ "$SRV_REFRESH" = "full" ] && FULL_NOW=1
    # 状态栏刚隐藏 → framework 重绘了主界面，必须重画看板（即使内容 304 没变）
    [ "$BAR_JUST_HIDDEN" = "1" ] && FULL_NOW=1
    log "server refresh=${SRV_REFRESH:-none} layout=${SRV_LAYOUT:-none} full_now=$FULL_NOW bar_just_hidden=$BAR_JUST_HIDDEN"

    case "$CODE" in
        200)
            ETAG=$(grep -i '^etag:' /tmp/kanban.hdr | sed 's/^[Ee][Tt][Aa][Gg]: *//' | tr -d '\r')
            [ -n "$ETAG" ] && echo "$ETAG" > "$ETAG_FILE"
            SIZE=$(wc -c < "$TMP_IMG" 2>/dev/null || echo 0)
            if [ "$SIZE" -gt 5000 ]; then
                MODE=$(paint_image); PAINTED=1
                log "screen updated (${SIZE} bytes, ${MODE})"
            else
                log "image invalid ($SIZE bytes)"
            fi
            ;;
        304)
            # 内容没变：默认不重画（局部重画正是残影来源）；
            # 服务端判定版式变化、或到了本地全刷周期时，才用全刷清残影。
            CSIZE=$(wc -c < "$TMP_IMG" 2>/dev/null || echo 0)
            if [ "$CSIZE" -gt 5000 ]; then
                if [ "$FULL_NOW" = "1" ]; then
                    MODE=$(paint_image); PAINTED=1
                    log "304 unchanged, full redraw (${MODE})"
                else
                    log "304 unchanged, skip refresh (avoid ghosting)"
                fi
            else
                log "304 unchanged, no cached image, skip"
            fi
            ;;
        *)   log "http $CODE" ;;
    esac

    # ── 照片轮播：成功取到照片页后，把序号 +1，下一轮显示下一张 ──
    # 只在 photo 模式、且本轮确实拿到图（200 或 304 有缓存）时推进；
    # 服务端渲染时按总数取模，所以这里只管单调递增即可。
    # 注意：fetch_frame 在 $(...) 子 shell 里跑，它设的 CUR_PAGE/PHOTO_IDX
    # 传不出来，这里直接读状态文件。
    NOW_PAGE=$(cat "$PAGE_FILE" 2>/dev/null || echo board)
    case "$NOW_PAGE" in photo) ;; *) NOW_PAGE=board ;; esac
    if [ "$NOW_PAGE" = "photo" ] && { [ "$CODE" = "200" ] || [ "$CODE" = "304" ]; }; then
        CNT=$(cat "$PHOTO_CNT_FILE" 2>/dev/null || echo 0)
        case "$CNT" in ''|*[!0-9]*) CNT=0 ;; esac
        CUR_IDX=$(cat "$PHOTO_IDX_FILE" 2>/dev/null || echo 0)
        case "$CUR_IDX" in ''|*[!0-9]*) CUR_IDX=0 ;; esac
        if [ "$CNT" -gt 0 ]; then
            NEXT=$(( (CUR_IDX + 1) % CNT ))
            echo "$NEXT" > "$PHOTO_IDX_FILE"
            log "carousel advance: $CUR_IDX -> $NEXT (of $CNT)"
        fi
    fi

    # 先冻结 framework 再挂触摸监听：kiosk_freeze 负责写 /tmp/kanban.kiosk，
    # 而 touch-watch.sh 一启动就检查该标记，不存在会立刻退出。顺序反了会导致
    # 首次进入看板时没有监听，「退出」按钮失效、设备锁死。
    # 冻结成功时 framework 根本不会重绘，屏幕守护是多余的（每 1-3 秒 dd
    # 786KB 算 md5 很费电），独占模式下不启它；只有冻结失败才降级兜底。
    if kiosk_freeze; then
        watch_start
    else
        # 降级：framework 没被冻住，靠屏幕守护事后重画兜底；不挂触摸监听
        #（kiosk 标记已清，监听启动后会立刻退出，挂了也没意义）。
        [ "$PAINTED" = "1" ] && guard_start "$TMP_IMG"
    fi
    wifi_off
    rm -f "$UPDATING"
    return 0
}

# 显示设置：状态栏 + 背光
#   sh kanban.sh display            # 查看当前设置
#   sh kanban.sh display bar on     # 显示状态栏（off=隐藏）
#   sh kanban.sh display light 10   # 设背光 0-24（0=关）
[ "$1" = "display" ] && {
    load_display
    if [ "$2" = "bar" ]; then
        case "$3" in
            on)  SHOW_BAR=1 ;;
            off) SHOW_BAR=0 ;;
            *)   echo "usage: display bar on|off"; exit 1 ;;
        esac
    elif [ "$2" = "light" ]; then
        case "$3" in
            ''|*[!0-9]*) echo "usage: display light 0-24"; exit 1 ;;
            *) FL_LEVEL=$3 ;;
        esac
    elif [ -n "$2" ]; then
        echo "usage: display [bar on|off] [light 0-24]"; exit 1
    fi
    if [ -n "$2" ]; then
        printf 'BAR=%s\nFL=%s\n' "$SHOW_BAR" "$FL_LEVEL" > "$DISPLAY_FILE"
        log "display set: BAR=$SHOW_BAR FL=$FL_LEVEL"
    fi
    apply_display
    echo "BAR=$SHOW_BAR FL=$FL_LEVEL (saved to $DISPLAY_FILE)"
    exit 0
}

[ "$1" = "test" ] && {
    echo "wifi: $(wifi_on && echo ok || echo FAIL)"
    echo "frame: $(fetch_frame)"
    wifi_off; exit 0
}

# 在 Kindle 屏幕上直接显示诊断结果（KUAL 菜单用）
[ "$1" = "diag" ] && {
    bar_hide
    eips -c
    eips 1 1 "KindleKanban diag"
    eips 1 2 "wifi : $(wifi_on && echo ok || echo FAIL)"
    eips 1 3 "frame: $(fetch_frame)"
    eips 1 4 "server: $SERVER"
    wifi_off
    exit 0
}

# 后台启动 / 停止守护（KUAL 菜单用，命令必须立刻返回）
[ "$1" = "start" ] && {
    rm -f "$STOP"      # 清掉可能残留的停止标记，否则守护一启动就退出
    set_bar 0          # 进看板模式：隐藏状态栏（写配置，刷新不会还原）
    if [ -f "$LOCK" ] && kill -0 "$(cat $LOCK)" 2>/dev/null; then
        eips 1 1 "kanban: already running"
    else
        # 用 setsid 脱离会话：SSH 里执行时裸 nohup 的子进程会在会话结束时被
        # SIGHUP 回收，守护根本起不来；从 KUAL 启动同样更安全。
        setsid sh /mnt/us/kanban.sh </dev/null >/dev/null 2>&1 &
        sleep 2
        eips 1 1 "kanban: daemon started"
    fi
    exit 0
}

# KUAL：停止守护（解冻 framework，让用户能重新打开 KUAL 菜单）
[ "$1" = "stop" ] && {
    leave_kiosk
    exit 0
}

# 看板「退出」按钮：干净地回到书库首页（由 touch-watch.sh 用 setsid 拉起）
# 与 stop 走同一套流程：清屏 → 解冻 → 回首页 → 状态栏，且都停掉守护，
# 否则下一轮定时刷新又会把看板画回来。
[ "$1" = "exit" ] && {
    leave_kiosk
    exit 0
}

if [ "$1" = "once" ]; then
    [ -f "$ONCE_LOCK" ] && kill -0 "$(cat "$ONCE_LOCK")" 2>/dev/null && exit 0
    echo $$ > "$ONCE_LOCK"
    MANUAL_REFRESH=1
    # 三种模式：
    #   once        KUAL / 普通手动刷新，保留"每 N 次全刷"兜底
    #   once full   显式清残影，强制全刷（KUAL 菜单用）
    #   once tap    触摸「更新」专用：永不周期全刷，只允许局刷
    # eips -f -g 全刷会惊动 framework 重绘主界面，书库内容会浮出来。
    case "$2" in
        full) TAP_MODE=0; update 1 ;;
        tap)  TAP_MODE=1; update 0 ;;
        *)    TAP_MODE=0; update 0 ;;
    esac
    rm -f "$ONCE_LOCK"; exit 0
fi

# ── 守护模式 ──
[ -f "$LOCK" ] && kill -0 "$(cat $LOCK)" 2>/dev/null && { echo "already running"; exit 0; }
echo $$ > "$LOCK"; rm -f "$STOP"
log "daemon start (PID $$)"
# 兜底：即使守护被 kill -9 / 断电重启后残留冻结标记，退出时也保证解冻。
# 正常路径由 stop / exit 命令负责；这里防的是守护自身异常退出。
trap 'kiosk_release 2>/dev/null; rm -f "$LOCK"' INT TERM

while true; do
    [ -f "$STOP" ] && {
        watch_stop
        guard_stop
        kiosk_release
        lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null
        rm -f "$STOP" "$LOCK"; log "stopped"; exit 0
    }
    # 每轮从服务端同步定时配置（断网沿用缓存/默认值）
    load_schedule && log "schedule: interval=${INTERVAL}s sleep=${SLEEP_START}-${SLEEP_END}" \
                   || log "schedule: use cache/default interval=${INTERVAL}s"
    if in_sleep; then
        log "in sleep window ($SLEEP_START-$SLEEP_END), skip"
        SLEEP=600
    else
        update
        SLEEP=$INTERVAL
    fi
    START=$(date +%s)
    if [ -e /sys/class/rtc/rtc1/wakealarm ]; then
        echo 0 > /sys/class/rtc/rtc1/wakealarm
        echo "+$SLEEP" > /sys/class/rtc/rtc1/wakealarm
        echo mem > /sys/power/state
    else
        rtcwake -d /dev/rtc1 -m mem -s "$SLEEP" 2>/dev/null || sleep "$SLEEP"
    fi
    ELAPSED=$(( $(date +%s) - START ))
    REST=$(( SLEEP - ELAPSED ))
    # 从 suspend 回来先重建独占态（幂等），再补睡剩余时间。若 resume 时
    # powerd 把 framework 唤醒或刷了屏保，看板会被盖掉且不再自行恢复。
    kiosk_resume
    [ "$REST" -gt 30 ] && sleep "$REST"
done
