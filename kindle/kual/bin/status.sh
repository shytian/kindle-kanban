#!/bin/sh
# KUAL：查看状态（守护进程 / 电量 / 最近一次刷新），画在屏幕上
# 注意：eips 文字模式仅支持 ASCII，且不会自动截断长行
PATH="/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
export PATH

if [ -f /tmp/kanban.lock ] && kill -0 "$(cat /tmp/kanban.lock)" 2>/dev/null; then
    RUN="running (PID $(cat /tmp/kanban.lock))"
else
    RUN="stopped"
fi

BAT=$(lipc-get-prop com.lab126.powerd battLevel 2>/dev/null)
[ -z "$BAT" ] && BAT="?"

LAST=$(tail -1 /mnt/us/kanban.log 2>/dev/null | cut -c1-34)

lipc-set-prop com.lab126.pillow disableEnablePillow disable 2>/dev/null; sleep 1
eips -c
eips 1 1 "KindleKanban status"
eips 1 3 "daemon : $RUN"
eips 1 4 "battery: $BAT"
eips 1 5 "last   : $LAST"
eips 1 7 "refresh -> KUAL menu item 1"
