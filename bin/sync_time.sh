#!/bin/sh
LOG="/var/log/time_sync.log"
NTP_SERVERS="-p ntp.aliyun.com -p ntp.tencent.com -p pool.ntp.org"

do_sync() {
  timeout 25 ntpd -n -q $NTP_SERVERS >/dev/null 2>&1
}

trim_log() {
  if [ -f "$LOG" ] && [ "$(wc -l < "$LOG")" -gt 500 ]; then
    tail -n 200 "$LOG" > "${LOG}.tmp" && mv "${LOG}.tmp" "$LOG"
  fi
}

if [ "$1" = "--boot" ]; then
  i=0
  while [ $i -lt 18 ]; do
    if do_sync; then
      [ -e /dev/rtc0 ] && hwclock -w 2>/dev/null || true
      echo "$(date '+%Y-%m-%d %H:%M:%S') [boot] time synced" >> "$LOG"
      trim_log
      logger -t time_sync "Boot time sync succeeded"
      exit 0
    fi
    i=$((i + 1))
    sleep 5
  done
  echo "$(date '+%Y-%m-%d %H:%M:%S') [boot] time sync failed after retries" >> "$LOG"
  trim_log
  logger -t time_sync "Boot time sync failed after retries"
  exit 0
else
  if do_sync; then
    [ -e /dev/rtc0 ] && hwclock -w 2>/dev/null || true
    echo "$(date '+%Y-%m-%d %H:%M:%S') [cron] time synced" >> "$LOG"
    trim_log
    logger -t time_sync "Periodic time sync succeeded"
  else
    echo "$(date '+%Y-%m-%d %H:%M:%S') [cron] time sync failed" >> "$LOG"
    trim_log
    logger -t time_sync "Periodic time sync failed"
  fi
fi
