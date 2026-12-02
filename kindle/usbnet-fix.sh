#!/bin/sh
# Kindle USB 网络（RNDIS）直连修复：Kindle 端 DHCP 不响应时，Mac 侧手动固定 IP
#
#   sudo sh kindle/usbnet-fix.sh            # 只修这一次（接口重连后会丢）
#   sudo sh kindle/usbnet-fix.sh persist    # 写入网络服务配置，以后插拔都保持
#
set -e

SVC="RNDIS/Ethernet Gadget"
MK_IP="192.168.15.201"
KD_IP="192.168.15.244"
MASK="255.255.255.0"

echo "== 1. 查找 $SVC 接口 =="
IF=$(networksetup -listallhardwareports | awk -v s="$SVC" '$0 ~ s {getline; print $2}')
if [ -z "$IF" ]; then
    echo "✗ 没找到 $SVC 设备。"
    echo "  请确认：① 数据线是数据线不是充电线  ② Kindle 已解锁亮屏  ③ 本脚本用 sudo 运行"
    exit 1
fi
echo "  接口：$IF"

if [ "$1" = "persist" ]; then
    echo "== 2. 写入静态配置（持久，重插线也生效）=="
    networksetup -setmanual "$SVC" "$MK_IP" "$MASK" ""
else
    echo "== 2. 固定 Mac 侧地址 $MK_IP（仅本次）=="
    ifconfig "$IF" inet "$MK_IP" netmask "$MASK" up
fi
sleep 2
echo "  当前：$(ifconfig "$IF" | awk '/inet /{print $2}')"

echo "== 3. 探测 Kindle（$KD_IP）=="
if ping -c 2 -t 3 "$KD_IP" >/dev/null 2>&1; then
    echo "  ✓ ping 通"
else
    echo "  ✗ ping 不通 —— Kindle 端 usbnet 可能没起来："
    echo "    在 Kindle 上 KUAL → USBNetwork → 关闭再打开（或 Restart usbnetwork），然后重跑本脚本"
    exit 1
fi

echo "== 4. 测试 SSH =="
KEY="$HOME/.ssh/id_ed25519"
if [ ! -f "$KEY" ]; then
    echo "  ✗ 找不到 $KEY，跳过 SSH 测试"
    exit 1
fi
# 必须显式 -i：Kindle 的 sshd 限制重试次数，默认多密钥轮询会直接 Permission denied
if ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 \
       -i "$KEY" "root@$KD_IP" 'echo "  ✓ SSH 免密登录成功：$(uname -a)"' ; then
    :
else
    echo "  ✗ SSH 不通（usbnet 网络已通，仅 sshd 未起）"
    exit 1
fi

echo
echo "搞定。可以直接跑："
echo "  ssh -i $KEY root@$KD_IP 'cd /mnt/us/extensions/kindlekanban && ./bin/refresh.sh'"
