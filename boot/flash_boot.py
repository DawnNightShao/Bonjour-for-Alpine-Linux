import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("192.168.7.2", username="root", password="bonjour", timeout=5)

# 1. Create OpenRC service for bonjour-clock
setup_cmd = r"""
cat <<'EOF' > /etc/init.d/bonjour-clock
#!/sbin/openrc-run
description="Bonjour Circular Clock UI"
command="/usr/bin/python3"
command_args="/usr/local/bin/circle_clock.py"
command_background=true
pidfile="/run/bonjour-clock.pid"

depend() {
  need bonjour-hw
}
EOF
chmod +x /etc/init.d/bonjour-clock
rc-update add bonjour-clock default
"""
_, out, err = c.exec_command(setup_cmd)
print(out.read().decode())
print(err.read().decode())

# 2. Upload linux-boot.img and flash /dev/mmcblk0p6
sftp = c.open_sftp()
sftp.put("linux_dev/linux-boot.img", "/tmp/linux-boot.img")
sftp.close()

flash_cmd = "dd if=/tmp/linux-boot.img of=/dev/mmcblk0p6 bs=4096 && sync && rm -f /tmp/linux-boot.img && echo FLASH_OK"
_, out, err = c.exec_command(flash_cmd)
print(out.read().decode())
print(err.read().decode())
c.close()
