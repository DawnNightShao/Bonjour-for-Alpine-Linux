#!/usr/bin/env python3
import os, fcntl, time, socket, threading, json, urllib.request, ctypes, math, struct, wave, subprocess, hashlib
from datetime import datetime

DISP_LCD_SET_BRIGHTNESS = 0x102
ALARMS_CFG = "/etc/bonjour_alarms.json"
ALARM_RING_WAV = "/tmp/alarm_ring.wav"
VOICE_STATE_FILE = "/run/bonjour_voice.txt"
TTS_CACHE_DIR = "/var/cache/bonjour_tts"
alarm_stop_event = threading.Event()
alarm_ringing = False

def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

WMO_MAP = {
    0: "晴", 1: "大部晴朗", 2: "多云", 3: "阴",
    45: "雾", 48: "冻雾",
    51: "小毛雨", 53: "毛毛雨", 55: "密毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    71: "小雪", 73: "中雪", 75: "大雪",
    80: "阵雨", 81: "强阵雨", 95: "雷阵雨",
}

HA_WEATHER_MAP = {
    "sunny": "晴",
    "clear-night": "晴",
    "partlycloudy": "多云",
    "cloudy": "阴",
    "overcast": "阴",
    "fog": "雾",
    "rainy": "小雨",
    "pouring": "大雨",
    "lightning-rainy": "雷阵雨",
    "snowy": "小雪",
    "snowy-rainy": "雨夹雪",
    "windy": "大风",
    "hail": "冰雹",
}


def fetch_ha_weather():
    ha = read_json("/etc/bonjour_ha.json")
    base = (ha.get("url") or "").rstrip("/")
    token = ha.get("token") or ""
    if not base or not token:
        return None
    hdrs = {"Authorization": f"Bearer {token}"}
    weather_id = (ha.get("weather_id") or "").strip()
    if not weather_id:
        return None
    temp_id = (ha.get("temp_id") or "").strip()
    hum_id = (ha.get("hum_id") or "").strip()

    def get_state(eid):
        req = urllib.request.Request(f"{base}/api/states/{eid}", headers=hdrs)
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    w_obj = get_state(weather_id)
    w_state = (w_obj.get("state") or "").lower()
    attrs = w_obj.get("attributes") or {}
    desc = HA_WEATHER_MAP.get(w_state)
    temp_val = attrs.get("temperature")
    hum_val = attrs.get("humidity")

    if temp_id:
        try:
            t_obj = get_state(temp_id)
            if t_obj.get("state") not in (None, "unknown", "unavailable"):
                temp_val = float(t_obj["state"])
        except Exception:
            pass
    if hum_id:
        try:
            h_obj = get_state(hum_id)
            if h_obj.get("state") not in (None, "unknown", "unavailable"):
                hum_val = float(h_obj["state"])
        except Exception:
            pass

    if temp_val is None or hum_val is None:
        return None
    return (desc or "多云", f"{round(float(temp_val))}", f"{round(float(hum_val))}%")

class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.city = "昌乐·营丘"
        self.w_desc = "获取中"
        self.temp = "--"
        self.hum = "--"
        self.auto_night = True
        self.manual_brightness = 210
        self.current_brightness = -1
        self.wake_boost_until = 0.0

st = State()

def set_backlight(val):
    val = max(15, min(255, int(val)))
    if val == st.current_brightness:
        return
    try:
        dfd = os.open("/dev/disp", os.O_RDWR)
        args = (ctypes.c_ulong * 4)(0, val, 0, 0)
        fcntl.ioctl(dfd, DISP_LCD_SET_BRIGHTNESS, args)
        os.close(dfd)
        st.current_brightness = val
    except Exception:
        pass

def weather_worker():
    last_w = 0
    while True:
        clk_cfg = read_json("/etc/bonjour_clock.json")
        lat = float(clk_cfg.get("lat", 36.49072))
        lon = float(clk_cfg.get("lon", 119.07286))
        city_name = clk_cfg.get("city", "昌乐·营丘")
        auto_n = bool(clk_cfg.get("auto_night", True))
        man_b = int(clk_cfg.get("manual_brightness", 210))

        with st.lock:
            st.city = city_name
            st.auto_night = auto_n
            st.manual_brightness = man_b

        if time.time() - last_w > 120:
            try:
                ha_res = fetch_ha_weather()
                if ha_res:
                    desc, temp_s, hum_s = ha_res
                else:
                    url = (
                        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                        "&current=temperature_2m,relative_humidity_2m,weather_code&timezone=Asia%2FShanghai&forecast_days=1"
                    )
                    wr = urllib.request.urlopen(url, timeout=6)
                    wd = json.loads(wr.read().decode())
                    cur = wd["current"]
                    code = int(cur.get("weather_code", 0))
                    desc = WMO_MAP.get(code, "多云")
                    temp_s = f"{round(cur['temperature_2m'])}"
                    hum_s = f"{int(cur['relative_humidity_2m'])}%"
                with st.lock:
                    st.w_desc = desc
                    st.temp = temp_s
                    st.hum = hum_s
                last_w = time.time()
            except Exception:
                pass
        time.sleep(10)

def ma_call_service(service, extra=None):
    try:
        ha = read_json("/etc/bonjour_ha.json")
        base = (ha.get("url") or "").rstrip("/")
        token = ha.get("token") or ""
        pid = (ha.get("media_player_id") or "").strip() or _discover_ma_pid(ha)
        if not base or not token or not pid:
            return
        payload = {"entity_id": pid}
        if extra:
            payload.update(extra)
        req = urllib.request.Request(
            f"{base}/api/services/media_player/{service}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass


def udp_wake_worker():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    while True:
        try:
            sock.bind(("127.0.0.1", 19999))
            break
        except OSError:
            time.sleep(1)
    while True:
        raw, _ = sock.recvfrom(128)
        msg = raw.decode("utf-8", errors="ignore").strip()
        with st.lock:
            st.wake_boost_until = time.time() + 15
        if msg == "ALARM_STOP":
            alarm_stop_event.set()
        elif msg == "MA_PLAY_PAUSE":
            if alarm_ringing:
                alarm_stop_event.set()
            else:
                threading.Thread(target=ma_call_service, args=("media_play_pause",), daemon=True).start()
        elif msg.startswith("MA_SET_VOL:"):
            try:
                v = max(0, min(100, int(msg.split(":", 1)[1])))
                threading.Thread(target=ma_call_service, args=("volume_set", {"volume_level": round(v / 100.0, 2)}), daemon=True).start()
            except Exception:
                pass
        elif msg == "MA_VOL_UP":
            threading.Thread(target=ma_call_service, args=("volume_up",), daemon=True).start()
        elif msg == "MA_VOL_DOWN":
            threading.Thread(target=ma_call_service, args=("volume_down",), daemon=True).start()


def _resolve_ma_pid(ha):
    pid = (ha.get("media_player_id") or "").strip()
    if pid:
        return pid
    return "media_player.squeezelite"


def _discover_ma_pid(ha):
    try:
        base = (ha.get("url") or "").rstrip("/")
        token = ha.get("token") or ""
        req = urllib.request.Request(f"{base}/api/states", headers={"Authorization": f"Bearer {token}"})
        states = json.loads(urllib.request.urlopen(req, timeout=3).read().decode("utf-8"))
        for kw in ("bonjour", "squeezelite"):
            for s in states:
                eid = s.get("entity_id", "")
                if eid.startswith("media_player.") and kw in eid.lower():
                    return eid
    except Exception:
        pass
    return ""


def ma_player_worker():
    out_path = "/run/bonjour_ma.txt"
    tmp_path = out_path + ".tmp"
    cached_pid = ""
    while True:
        state_str = "STOPPED"
        title = ""
        pos = 0
        dur = 0
        vol = 80
        try:
            ha = read_json("/etc/bonjour_ha.json")
            base = (ha.get("url") or "").rstrip("/")
            token = ha.get("token") or ""
            pid = (ha.get("media_player_id") or cached_pid or "").strip()
            if base and token:
                obj = None
                if pid:
                    try:
                        req = urllib.request.Request(
                            f"{base}/api/states/{pid}",
                            headers={"Authorization": f"Bearer {token}"},
                        )
                        with urllib.request.urlopen(req, timeout=3) as r:
                            obj = json.loads(r.read().decode("utf-8"))
                    except Exception:
                        cached_pid = ""
                        obj = None
                if obj is None:
                    found = _discover_ma_pid(ha)
                    if found:
                        cached_pid = found
                        req = urllib.request.Request(
                            f"{base}/api/states/{found}",
                            headers={"Authorization": f"Bearer {token}"},
                        )
                        with urllib.request.urlopen(req, timeout=3) as r:
                            obj = json.loads(r.read().decode("utf-8"))
                if obj is not None:
                    raw_st = (obj.get("state") or "").lower()
                    attrs = obj.get("attributes") or {}
                    if raw_st == "playing":
                        state_str = "PLAYING"
                    elif raw_st == "paused":
                        state_str = "PAUSED_PLAYBACK"
                    t = (attrs.get("media_title") or "").strip()
                    a = (attrs.get("media_artist") or "").strip()
                    title = f"{t} - {a}" if (t and a) else t
                    pos = int(float(attrs.get("media_position") or 0))
                    dur = int(float(attrs.get("media_duration") or 0))
                    if attrs.get("volume_level") is not None:
                        vol = max(0, min(100, round(float(attrs["volume_level"]) * 100)))
        except Exception:
            pass
        try:
            clean_title = title.replace("\r", " ").replace("\n", " ").strip()
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(f"state={state_str}\ntitle={clean_title}\npos={pos}\ndur={dur}\nvol={vol}\n")
            os.replace(tmp_path, out_path)
        except Exception:
            pass
        time.sleep(2)


def ensure_alarm_wav():
    if os.path.exists(ALARM_RING_WAV):
        return ALARM_RING_WAV
    sr = 16000
    dur = 1.2
    n = int(sr * dur)
    with wave.open(ALARM_RING_WAV, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            t = i / sr
            seg = t % 0.3
            if seg < 0.16:
                freq = 1046.5 if int(t / 0.3) % 2 == 0 else 1318.5
                env = min(1.0, seg * 40.0) * math.exp(-seg * 6.0)
                val = int(18000 * env * math.sin(2 * math.pi * freq * t))
            else:
                val = 0
            frames += struct.pack("<h", max(-32768, min(32767, val)))
        wf.writeframes(bytes(frames))
    return ALARM_RING_WAV


def set_voice_banner(status, text):
    try:
        tmp = VOICE_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"status={status}\ntext={text}\nts={int(time.time())}\n")
        os.replace(tmp, VOICE_STATE_FILE)
    except Exception:
        pass


def play_alarm_tts(text):
    try:
        ai_cfg = read_json("/etc/bonjour_ai.json")
        voice = ai_cfg.get("tts_voice") or "zh-CN-XiaoxiaoNeural"
        os.makedirs(TTS_CACHE_DIR, exist_ok=True)
        key = hashlib.md5(f"{voice}|{text}".encode("utf-8")).hexdigest()
        p = os.path.join(TTS_CACHE_DIR, f"{key}.mp3")
        if not (os.path.exists(p) and os.path.getsize(p) > 0):
            subprocess.run(
                ["edge-tts", "--text", text, "--voice", voice, "--write-media", p],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
            )
        if os.path.exists(p) and os.path.getsize(p) > 0:
            subprocess.run(
                ["mpg123", "-q", "-a", "default", p],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )
    except Exception:
        pass


def trigger_alarm_ring(label):
    global alarm_ringing
    if alarm_ringing:
        return
    alarm_ringing = True
    alarm_stop_event.clear()
    with st.lock:
        st.wake_boost_until = time.time() + 120
    msg = f"闹钟提醒：{label}" if label else "闹钟时间到了"
    set_voice_banner("speaking", msg)
    wav_path = ensure_alarm_wav()
    start_ts = time.time()
    try:
        play_alarm_tts(msg)
        while not alarm_stop_event.is_set() and (time.time() - start_ts) < 60:
            subprocess.run(["aplay", "-q", "-D", "default", wav_path], check=False)
            if alarm_stop_event.wait(0.35):
                break
    finally:
        alarm_ringing = False
        set_voice_banner("idle", "")


def alarm_worker():
    fired_minutes = set()
    while True:
        try:
            alarms = read_json(ALARMS_CFG)
            if not isinstance(alarms, list):
                alarms = []
            now = datetime.now()
            now_ts = time.time()
            hm = now.strftime("%H:%M")
            day_key = now.strftime("%Y-%m-%d %H:%M")
            wd = now.weekday()
            changed = False
            to_fire = []

            for a in alarms:
                if not a.get("enabled", True):
                    continue
                once_ts = a.get("once_ts")
                if once_ts:
                    if now_ts >= float(once_ts):
                        to_fire.append(a.get("label") or "提醒时间到了")
                        a["enabled"] = False
                        changed = True
                    continue
                if a.get("time") == hm:
                    days = a.get("days") or []
                    if (not days) or (wd in days):
                        fkey = f"{a.get('id')}|{day_key}"
                        if fkey not in fired_minutes:
                            fired_minutes.add(fkey)
                            to_fire.append(a.get("label") or "起床")
                            if not days:
                                a["enabled"] = False
                                changed = True

            if changed:
                tmp = ALARMS_CFG + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(alarms, f, ensure_ascii=False, indent=2)
                os.replace(tmp, ALARMS_CFG)

            if len(fired_minutes) > 50:
                fired_minutes = {k for k in fired_minutes if k.endswith(day_key)}

            for lbl in to_fire:
                threading.Thread(target=trigger_alarm_ring, args=(lbl,), daemon=True).start()
        except Exception:
            pass
        time.sleep(1)


def main():
    threading.Thread(target=weather_worker, daemon=True).start()
    threading.Thread(target=udp_wake_worker, daemon=True).start()
    threading.Thread(target=ma_player_worker, daemon=True).start()
    threading.Thread(target=alarm_worker, daemon=True).start()
    while True:
        now = datetime.now()
        dt_now = time.time()
        with st.lock:
            is_night = (now.hour >= 22 or now.hour < 7)
            if dt_now < st.wake_boost_until:
                target_b = max(160, st.manual_brightness)
            elif st.auto_night and is_night:
                target_b = 110
            else:
                target_b = st.manual_brightness
            lines = [
                f"city={st.city}",
                f"w_desc={st.w_desc}",
                f"temp={st.temp}",
                f"hum={st.hum}",
            ]
        set_backlight(target_b)
        tmp_path = "/run/bonjour_state.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp_path, "/run/bonjour_state.txt")
        time.sleep(1)

if __name__ == "__main__":
    main()
