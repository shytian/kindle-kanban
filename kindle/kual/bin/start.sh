#!/bin/sh
# KUAL：后台启动守护（脚本内部 nohup 脱离，立刻返回）
PATH="/usr/sbin:/usr/bin:/sbin:/bin:$PATH"
export PATH
sh /mnt/us/kanban.sh start
