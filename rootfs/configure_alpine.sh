#!/bin/sh
set -e

# 1. Root password & SSH
echo "root:bonjour" | chpasswd
sed -i 's/^#PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config
sed -i 's/^PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config
ssh-keygen -A

# 2. Hostname & DNS
echo "bonjour-linux" > /etc/hostname
cat <<'EOF' > /etc/hosts
127.0.0.1 localhost bonjour-linux
::1       localhost bonjour-linux
EOF

# 3. Clean wpa_supplicant.conf keeping Android saved network blocks
if [ -f /etc/wpa_supplicant/wpa_supplicant.conf ]; then
  awk 'BEGIN{p=0} /^network=\{/{p=1} p{print} /^\}/{if(p){p=0}}' /etc/wpa_supplicant/wpa_supplicant.conf > /tmp/nets.conf
  cat <<'EOF' > /etc/wpa_supplicant/wpa_supplicant.conf
ctrl_interface=/var/run/wpa_supplicant
update_config=1
ap_scan=1
EOF
  cat /tmp/nets.conf >> /etc/wpa_supplicant/wpa_supplicant.conf
  rm -f /tmp/nets.conf
fi

# 4. udhcpd config for USB RNDIS (192.168.7.2 -> PC 192.168.7.10)
cat <<'EOF' > /etc/udhcpd.conf
start 192.168.7.10
end   192.168.7.20
interface rndis0
opt subnet 255.255.255.0
opt lease 86400
EOF

# 5. Hardware & Network boot script
cat <<'EOF' > /etc/init.d/bonjour-hw
#!/sbin/openrc-run
description="Load Bonjour A64 kernel modules, USB RNDIS, Wi-Fi, and status screen"

depend() {
  need localmount
  before net sshd
}

start() {
  ebegin "Loading Bonjour hardware modules"
  for m in \
    /lib/modules/3.10.65/ko/disp.ko \
    /lib/modules/3.10.65/ko/sunxi_tr.ko \
    /lib/modules/3.10.65/mali.ko \
    /lib/modules/3.10.65/ko/sunxi-keyboard.ko \
    /lib/modules/3.10.65/ko/iqs263.ko \
    /lib/modules/3.10.65/ko/hts221.ko \
    /lib/modules/3.10.65/ko/stm32.ko \
    /lib/modules/3.10.65/ko/gt82x.ko \
    /lib/modules/3.10.65/rtl_btlpm.ko \
    /lib/modules/3.10.65/8723bs.ko
  do
    [ -f "$m" ] && insmod "$m" 2>/dev/null || true
  done

  mkdir -p /dev/graphics
  [ -e /dev/fb0 ] && [ ! -e /dev/graphics/fb0 ] && ln -sf /dev/fb0 /dev/graphics/fb0

  # USB RNDIS fallback network (192.168.7.2)
  if [ -d /sys/class/android_usb/android0 ]; then
    echo 0 > /sys/class/android_usb/android0/enable 2>/dev/null || true
    echo 18d1 > /sys/class/android_usb/android0/idVendor 2>/dev/null || true
    echo 4ee3 > /sys/class/android_usb/android0/idProduct 2>/dev/null || true
    echo rndis > /sys/class/android_usb/android0/functions 2>/dev/null || true
    echo 1 > /sys/class/android_usb/android0/enable 2>/dev/null || true
    sleep 1
    for iface in rndis0 usb0; do
      if ip link show "$iface" >/dev/null 2>&1; then
        ip link set "$iface" up
        ip addr add 192.168.7.2/24 dev "$iface" 2>/dev/null || true
        sed -i "s/^interface .*/interface $iface/" /etc/udhcpd.conf
        udhcpd /etc/udhcpd.conf 2>/dev/null || true
        break
      fi
    done
  fi

  # Wi-Fi auto connect
  sleep 1
  if ip link show wlan0 >/dev/null 2>&1; then
    ip link set wlan0 up
    mkdir -p /var/run/wpa_supplicant
    wpa_supplicant -B -i wlan0 -c /etc/wpa_supplicant/wpa_supplicant.conf 2>/dev/null || true
    dhcpcd -b wlan0 2>/dev/null || true
  fi

  # Draw simple green-teal boot banner on fb0 so we visually know Linux booted
  python3 - <<'PY' 2>/dev/null || true
import os, fcntl, struct, mmap
fb = "/dev/fb0" if os.path.exists("/dev/fb0") else "/dev/graphics/fb0"
fd = os.open(fb, os.O_RDWR)
vinfo = bytearray(160)
finfo = bytearray(68)
fcntl.ioctl(fd, 0x4600, vinfo)
fcntl.ioctl(fd, 0x4602, finfo)
xres, yres = struct.unpack("<2I", vinfo[:8])
smem_len = struct.unpack("<I", finfo[24:28])[0]
m = mmap.mmap(fd, smem_len, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
# Dark teal background with bright green top/bottom bar
bar = b"\x80\xff\x00\xff" * xres
bg = b"\x30\x20\x10\xff" * xres
frame = bar * 12 + bg * (yres - 24) + bar * 12
m[0:len(frame)] = frame
vinfo[20:24] = struct.pack("<I", 0)
fcntl.ioctl(fd, 0x4606, vinfo)
m.close()
os.close(fd)
PY
  eend 0
}
EOF
chmod +x /etc/init.d/bonjour-hw

# 6. Enable OpenRC services
rc-update add devfs sysinit || true
rc-update add dmesg sysinit || true
rc-update add mdev sysinit || true
rc-update add hostname boot || true
rc-update add bootmisc boot || true
rc-update add bonjour-hw default || true
rc-update add sshd default || true

echo "Alpine configuration complete!"
