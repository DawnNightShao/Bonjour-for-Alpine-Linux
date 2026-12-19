#!/bin/sh
set -e

DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
echo "==> Installing Bonjour Smart Clock bundle from $DIR"

# 1. Runtime packages (Alpine 3.20 aarch64)
if command -v apk >/dev/null 2>&1; then
  echo "==> Installing runtime apk packages..."
  apk update || true
  apk add --no-cache \
    python3 alsa-utils alsa-lib mpg123 mpv shairport-sync freetype \
    flac libvorbis opus faad2 soxr openssl \
    dbus hostapd dnsmasq iw wpa_supplicant curl || true
fi

# 2. Install binaries and Python daemons
echo "==> Installing /usr/local/bin files..."
mkdir -p /usr/local/bin
cp -f "$DIR/bin/"* /usr/local/bin/
chmod +x /usr/local/bin/bonjour_*.py /usr/local/bin/sync_time.sh /usr/local/bin/squeezelite

# 3. Install LVGL clock/music/voice UI
echo "==> Installing /opt/lvgl_app files..."
mkdir -p /opt/lvgl_app
cp -f "$DIR/lvgl_app/"* /opt/lvgl_app/
chmod +x /opt/lvgl_app/bonjour_lvgl

# 4. Install OpenRC init scripts
echo "==> Installing /etc/init.d/bonjour-* scripts..."
cp -f "$DIR/init.d/"* /etc/init.d/
chmod +x /etc/init.d/bonjour-*

# 5. Install audio configs
echo "==> Installing ALSA & AirPlay configs..."
cp -f "$DIR/config/asound.conf" /etc/asound.conf
cp -f "$DIR/config/shairport-sync.conf" /etc/shairport-sync.conf

# 6. Install default JSON configs (only if missing)
for name in bonjour_ai.json bonjour_ha.json bonjour_clock.json; do
  if [ ! -f "/etc/$name" ]; then
    cp -f "$DIR/config/$name.example" "/etc/$name"
    echo "    Created default /etc/$name (please configure via Web UI)"
  else
    echo "    Keeping existing /etc/$name"
  fi
done

# 7. Ensure TTS cache dir & time sync cron
mkdir -p /var/cache/bonjour_tts
mkdir -p /etc/crontabs
touch /etc/crontabs/root
if ! grep -q "/usr/local/bin/sync_time.sh" /etc/crontabs/root; then
  echo "*/30 * * * * /usr/local/bin/sync_time.sh" >> /etc/crontabs/root
fi

# 8. Register & start OpenRC services
echo "==> Enabling OpenRC services..."
for svc in dbus crond bonjour-hw bonjour-timesync bonjour-backend bonjour-clock \
           bonjour-airplay bonjour-dlna bonjour-squeezelite bonjour-voice \
           bonjour-web bonjour-wifi; do
  if [ -f "/etc/init.d/$svc" ]; then
    rc-update add "$svc" default || true
  fi
done

echo "==> Starting services..."
for svc in dbus crond bonjour-backend bonjour-clock bonjour-airplay \
           bonjour-dlna bonjour-squeezelite bonjour-voice bonjour-web bonjour-wifi; do
  if [ -f "/etc/init.d/$svc" ]; then
    rc-service "$svc" restart || true
  fi
done

echo "==> Done! Open http://<device-ip>/ to configure AI, Home Assistant, Wi-Fi and location."
echo "==> Note: Copy /opt/vosk-cn and /usr/lib/libvosk.so from an existing device if offline wake-word is needed."
