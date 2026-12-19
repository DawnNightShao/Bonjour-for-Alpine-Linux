#!/usr/bin/env python3
import ctypes
import hashlib
import json
import math
import os
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.request
import wave
from datetime import datetime

AI_CFG = "/etc/bonjour_ai.json"
HA_CFG = "/etc/bonjour_ha.json"
ALARMS_CFG = "/etc/bonjour_alarms.json"
DING_WAV = "/tmp/wake_ding.wav"
VOICE_WAV = "/tmp/voice_in.wav"
REPLY_MP3 = "/tmp/ai_reply.mp3"
TTS_CACHE_DIR = "/var/cache/bonjour_tts"
STATE_FILE = "/run/bonjour_state.txt"
VOICE_STATE_FILE = "/run/bonjour_voice.txt"
VOSK_LIB = "/usr/lib/libvosk.so"
VOSK_MODEL = "/opt/vosk-cn"

COMMON_PHRASES = (
    "已暂停播放。",
    "已继续播放。",
    "已切换到下一首。",
    "已切换到上一首。",
    "已调高音量。",
    "已调低音量。",
    "没听清，请再说一次。",
    "已打开空调。",
    "已关闭空调。",
    "好的。",
)


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def ensure_ding_wav():
    if os.path.exists(DING_WAV):
        return DING_WAV
    sr = 16000
    dur = 0.22
    n = int(sr * dur)
    with wave.open(DING_WAV, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            t = i / sr
            freq = 880.0 if t < 0.1 else 1320.0
            env = math.exp(-t * 10.0)
            val = int(14000 * env * math.sin(2 * math.pi * freq * t))
            frames += struct.pack("<h", max(-32768, min(32767, val)))
        wf.writeframes(bytes(frames))
    return DING_WAV


def wake_screen():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(b"WAKE", ("127.0.0.1", 19999))
        s.close()
    except Exception:
        pass


def set_voice_ui(status, text=""):
    try:
        clean_text = (text or "").replace("\r", " ").replace("\n", " ").strip()
        if len(clean_text) > 80:
            clean_text = clean_text[:80] + "..."
        tmp = VOICE_STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"status={status}\ntext={clean_text}\nts={int(time.time())}\n")
        os.replace(tmp, VOICE_STATE_FILE)
    except Exception:
        pass


def _tts_cache_path(text, voice):
    os.makedirs(TTS_CACHE_DIR, exist_ok=True)
    key = hashlib.md5(f"{voice}|{text}".encode("utf-8")).hexdigest()
    return os.path.join(TTS_CACHE_DIR, f"{key}.mp3")


def _synth_tts(text, voice, out_path):
    tmp_path = out_path + ".tmp"
    subprocess.run(
        ["edge-tts", "--text", text, "--voice", voice, "--write-media", tmp_path],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
    )
    if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
        os.replace(tmp_path, out_path)
        return True
    return False


def prewarm_tts_cache():
    cfg = read_json(AI_CFG)
    voice = cfg.get("tts_voice") or "zh-CN-XiaoxiaoNeural"
    for phrase in COMMON_PHRASES:
        p = _tts_cache_path(phrase, voice)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            continue
        try:
            _synth_tts(phrase, voice, p)
        except Exception:
            pass


def speak(text, voice="zh-CN-XiaoxiaoNeural"):
    if not text:
        return
    try:
        cache_path = _tts_cache_path(text, voice)
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
            play_path = cache_path
        elif _synth_tts(text, voice, cache_path if len(text) <= 24 else REPLY_MP3):
            play_path = cache_path if len(text) <= 24 else REPLY_MP3
        else:
            return
        subprocess.run(
            ["mpg123", "-q", "-a", "default", play_path],
            check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20
        )
    except Exception as e:
        print("TTS err:", repr(e), flush=True)


def multipart_post_audio(url, api_key, model, wav_path):
    boundary = "----BonjourVoiceBoundary7MA4YWxkTrZu0gW"
    with open(wav_path, "rb") as f:
        wav_data = f.read()
    parts = [
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{model}\r\n".encode("utf-8"),
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"voice.wav\"\r\n"
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8"),
        wav_data,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    body = b"".join(parts)
    hdrs = {
        "User-Agent": "curl/8.0",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(body)),
    }
    if api_key:
        hdrs["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        res = json.loads(r.read().decode("utf-8"))
    return (res.get("text") or "").strip()


def vosk_transcribe(lib, model, wav_path):
    rec = lib.vosk_recognizer_new(model, 16000.0)
    try:
        with wave.open(wav_path, "rb") as wf:
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                lib.vosk_recognizer_accept_waveform(rec, data, len(data))
        res = json.loads(lib.vosk_recognizer_final_result(rec).decode("utf-8", errors="ignore"))
        return (res.get("text") or "").replace(" ", "").strip()
    finally:
        lib.vosk_recognizer_free(rec)


def ha_request(ha_cfg, path, data=None):
    base = (ha_cfg.get("url") or "").rstrip("/")
    token = ha_cfg.get("token") or ""
    if not base or not token:
        return None
    hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(f"{base}{path}", data=body, headers=hdrs, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=6) as r:
        raw = r.read().decode("utf-8")
        return json.loads(raw) if raw else {}


def resolve_player_id(ha_cfg):
    pid = (ha_cfg.get("media_player_id") or "").strip()
    if pid:
        return pid
    try:
        states = ha_request(ha_cfg, "/api/states") or []
        for kw in ("bonjour", "squeezelite"):
            for s in states:
                eid = s.get("entity_id", "")
                if eid.startswith("media_player.") and kw in eid.lower():
                    return eid
        for s in states:
            eid = s.get("entity_id", "")
            if eid.startswith("media_player."):
                return eid
    except Exception:
        pass
    return ""


def ha_has_domain(ha_cfg, domain):
    try:
        svcs = ha_request(ha_cfg, "/api/services") or []
        return any(s.get("domain") == domain for s in svcs)
    except Exception:
        return False


def try_music_command(text, ha_cfg):
    t = text.strip().rstrip("。！？.,!?")
    if not t:
        return None

    pid = resolve_player_id(ha_cfg)

    def ensure_player():
        if not pid:
            return "未找到 Home Assistant 音乐播放器，请先配置。"
        return None

    if any(k in t for k in ("暂停", "停止播放", "别放了", "别播了")):
        err = ensure_player()
        if err:
            return err
        ha_request(ha_cfg, "/api/services/media_player/media_pause", {"entity_id": pid})
        return "已暂停播放。"

    if t in ("播放", "播放音乐", "放歌", "放音乐", "放点歌", "放点音乐", "开始播放", "听歌", "放首歌") or any(
        k in t for k in ("继续播放", "恢复播放", "接着放")
    ):
        err = ensure_player()
        if err:
            return err
        try:
            st = ha_request(ha_cfg, f"/api/states/{pid}") or {}
            has_media = bool((st.get("attributes") or {}).get("media_content_id"))
        except Exception:
            has_media = False
        if has_media:
            ha_request(ha_cfg, "/api/services/media_player/media_play", {"entity_id": pid})
            return "已继续播放。"
        return "请说出你想听的歌名，比如播放杀伐。"

    if any(k in t for k in ("下一首", "切歌", "换一首")):
        err = ensure_player()
        if err:
            return err
        ha_request(ha_cfg, "/api/services/media_player/media_next_track", {"entity_id": pid})
        return "已切换到下一首。"

    if "上一首" in t:
        err = ensure_player()
        if err:
            return err
        ha_request(ha_cfg, "/api/services/media_player/media_previous_track", {"entity_id": pid})
        return "已切换到上一首。"

    m_vol = re.search(r"音量(?:调到|设为|到)?(\d{1,3})", t)
    if m_vol:
        err = ensure_player()
        if err:
            return err
        vol = max(0, min(100, int(m_vol.group(1))))
        ha_request(ha_cfg, "/api/services/media_player/volume_set", {"entity_id": pid, "volume_level": round(vol / 100.0, 2)})
        return f"音量已调到{vol}%。"

    if any(k in t for k in ("声音大", "大声点", "音量调高", "调大音量")):
        err = ensure_player()
        if err:
            return err
        ha_request(ha_cfg, "/api/services/media_player/volume_up", {"entity_id": pid})
        return "已调高音量。"

    if any(k in t for k in ("声音小", "小声点", "音量调低", "调小音量")):
        err = ensure_player()
        if err:
            return err
        ha_request(ha_cfg, "/api/services/media_player/volume_down", {"entity_id": pid})
        return "已调低音量。"

    m_play = re.match(
        r"^(?:请|帮我|给我|我想|我要|麻烦)?(?:播放|放一首|放首|放个|点播|来一首|来首|想听|听一首|听首|听)(.+)$",
        t,
    )
    if m_play:
        query = m_play.group(1).strip(" ，,。！!？?")
        for suf in ("这首歌", "的歌", "音乐", "吧", "呀", "啊", "哦"):
            if query.endswith(suf) and len(query) > len(suf):
                query = query[:-len(suf)].strip(" ，,。！!？?")
        if not query:
            return "请说出你想听的歌名。"
        err = ensure_player()
        if err:
            return err
        mtype = "track"
        if any(k in query for k in ("电台", "广播", "收音机")):
            mtype = "radio"
        elif any(k in query for k in ("歌单", "播放列表")):
            mtype = "playlist"
        if ha_has_domain(ha_cfg, "music_assistant"):
            try:
                ha_request(ha_cfg, "/api/services/music_assistant/play_media", {
                    "entity_id": pid,
                    "media_id": query,
                    "media_type": mtype,
                    "enqueue": "replace",
                })
                return f"正在为你播放{query}。"
            except Exception as e:
                print("MA play_media err:", repr(e), flush=True)
                return f"没有找到{query}，换一首试试吧。"
        ha_request(ha_cfg, "/api/services/media_player/play_media", {
            "entity_id": pid,
            "media_content_id": query,
            "media_content_type": "music",
        })
        return f"已请求播放{query}。"

    return None


def record_with_vad(wav_path, max_sec=8.0, silence_sec=1.05, start_timeout=4.0):
    sr = 16000
    frame_bytes = 640  # 20ms @ 16kHz mono S16_LE
    proc = subprocess.Popen(
        ["arecord", "-q", "-D", "plughw:2,0", "-f", "S16_LE", "-r", str(sr), "-c", "1", "-t", "raw"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    chunks = []
    ambient_samples = []
    threshold = 650.0
    speech_started = False
    silence_dur = 0.0
    elapsed = 0.0
    try:
        while elapsed < max_sec:
            data = proc.stdout.read(frame_bytes)
            if not data:
                break
            chunks.append(data)
            elapsed += len(data) / (sr * 2.0)

            n_samp = len(data) // 2
            if n_samp == 0:
                continue
            samples = struct.unpack(f"<{n_samp}h", data[:n_samp * 2])
            rms = math.sqrt(sum(s * s for s in samples) / n_samp)

            # Calibrate room noise floor during first 0.2s
            if elapsed <= 0.22:
                ambient_samples.append(rms)
                if len(ambient_samples) >= 8:
                    floor = sum(ambient_samples) / len(ambient_samples)
                    threshold = max(450.0, min(2200.0, floor * 2.6 + 220.0))
                continue

            if rms >= threshold:
                speech_started = True
                silence_dur = 0.0
            elif speech_started:
                silence_dur += len(data) / (sr * 2.0)
                if silence_dur >= silence_sec and elapsed >= 0.9:
                    break
            elif elapsed >= start_timeout:
                break
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except Exception:
            proc.kill()

    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"".join(chunks))
    return speech_started


def duck_player_volume(ha_cfg):
    pid = resolve_player_id(ha_cfg)
    if not pid:
        return ("", None)
    try:
        st = ha_request(ha_cfg, f"/api/states/{pid}") or {}
        if st.get("state") != "playing":
            return (pid, None)
        vol = (st.get("attributes") or {}).get("volume_level")
        if vol is None or float(vol) <= 0.18:
            return (pid, None)
        prev = round(float(vol), 2)
        ha_request(ha_cfg, "/api/services/media_player/volume_set", {"entity_id": pid, "volume_level": 0.15})
        return (pid, prev)
    except Exception:
        return (pid, None)


def restore_player_volume(ha_cfg, pid, prev_vol):
    if not pid or prev_vol is None:
        return
    try:
        ha_request(ha_cfg, "/api/services/media_player/volume_set", {"entity_id": pid, "volume_level": prev_vol})
    except Exception:
        pass


def read_state_kv():
    res = {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    res[k] = v
    except Exception:
        pass
    return res


def _load_alarms():
    try:
        with open(ALARMS_CFG, "r", encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, list) else []
    except Exception:
        return []


def _save_alarms(alarms):
    tmp = ALARMS_CFG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(alarms, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ALARMS_CFG)


def _cn_to_int(s):
    if s.isdigit():
        return int(s)
    m = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    if s in m:
        return m[s]
    if "十" in s:
        parts = s.split("十", 1)
        tens = m.get(parts[0], 1) if parts[0] else 1
        ones = m.get(parts[1], 0) if parts[1] else 0
        return tens * 10 + ones
    return None


def try_alarm_command(text):
    t = text.strip().rstrip("。！？.,!?")
    if not t:
        return None

    # Cancel / clear alarms
    if any(k in t for k in ("取消闹钟", "取消所有闹钟", "关闭所有闹钟", "删除所有闹钟", "关掉闹钟")):
        alarms = _load_alarms()
        if not alarms:
            return "当前没有闹钟。"
        for a in alarms:
            a["enabled"] = False
        _save_alarms(alarms)
        return "已关闭所有闹钟。"

    # List alarms
    if any(k in t for k in ("有哪些闹钟", "查看闹钟", "查闹钟", "查一下闹钟")):
        active = [a for a in _load_alarms() if a.get("enabled", True) and a.get("time")]
        if not active:
            return "当前没有开启的闹钟。"
        desc = "，".join([f"{a['time']} {a.get('label', '')}".strip() for a in active[:4]])
        return f"当前开启的闹钟有：{desc}。"

    # Countdown reminder: N分钟后提醒我...
    m_cd = re.search(r"([零一二两三四五六七八九十\d]+)\s*(分钟|分|小时|秒)后提醒我?(.*)", t)
    if m_cd:
        n = _cn_to_int(m_cd.group(1))
        unit = m_cd.group(2)
        label = (m_cd.group(3) or "").strip(" ，,。！!") or "时间到了"
        if n and n > 0:
            mult = 3600 if unit == "小时" else (1 if unit == "秒" else 60)
            target_ts = time.time() + n * mult
            target_dt = datetime.fromtimestamp(target_ts)
            alarms = _load_alarms()
            alarms.append({
                "id": f"r{int(time.time()*1000)%1000000}",
                "time": target_dt.strftime("%H:%M"),
                "label": label,
                "days": [],
                "once_ts": target_ts,
                "enabled": True,
            })
            _save_alarms(alarms)
            return f"好的，{n}{unit}后提醒你{label}。"

    # Alarm: (明早/明天/今天/每天) H点(半/M分)闹钟/叫我
    if "闹钟" in t or "叫我" in t or "提醒我" in t:
        m_tm = re.search(r"(下午|晚上|明晚|今晚)?\s*([零一二两三四五六七八九十\d]{1,3})\s*[点时:]\s*(半|[零一二两三四五六七八九十\d]{1,3})?", t)
        if m_tm:
            ampm = m_tm.group(1) or ""
            hh = _cn_to_int(m_tm.group(2))
            mm_raw = m_tm.group(3) or ""
            mm = 30 if mm_raw == "半" else (_cn_to_int(mm_raw) if mm_raw else 0)
            if hh is not None and mm is not None and 0 <= hh <= 23 and 0 <= mm <= 59:
                if ampm in ("下午", "晚上", "明晚", "今晚") and hh < 12:
                    hh += 12
                days = [0, 1, 2, 3, 4, 5, 6] if "每天" in t else ([0, 1, 2, 3, 4] if "工作日" in t else [])
                label = "起床" if "起床" in t else "提醒"
                alarms = _load_alarms()
                alarms.append({
                    "id": f"a{int(time.time()*1000)%1000000}",
                    "time": f"{hh:02d}:{mm:02d}",
                    "label": label,
                    "days": days,
                    "enabled": True,
                })
                _save_alarms(alarms)
                rep = "每天" if len(days) == 7 else ("工作日" if days == [0, 1, 2, 3, 4] else "")
                return f"已设置{rep}{hh}点{mm:02d}分的闹钟。"

    return None


def try_local_qa(text, ha_cfg):
    alarm_reply = try_alarm_command(text)
    if alarm_reply is not None:
        return alarm_reply
    t = text.strip().rstrip("。！？.,!?")
    if not t:
        return None
    now = datetime.now()
    weekdays = ("一", "二", "三", "四", "五", "六", "日")

    if any(k in t for k in ("几点", "什么时间", "报时")):
        return f"现在是{now.hour}点{now.minute}分。"

    if any(k in t for k in ("几号", "星期几", "周几", "什么日期", "今天日期")):
        return f"今天是{now.month}月{now.day}日，星期{weekdays[now.weekday()]}。"

    if any(k in t for k in ("天气", "气温", "温度", "湿度", "冷不冷", "热不热")):
        st = read_state_kv()
        city = st.get("city", "当前地区")
        w_desc = st.get("w_desc", "")
        temp = st.get("temp", "")
        hum = st.get("hum", "")
        if temp and temp != "--":
            parts = [f"{city}现在{w_desc}" if w_desc else f"{city}现在"]
            parts.append(f"气温{temp}度")
            if hum and hum != "--":
                parts.append(f"湿度{hum}")
            return "，".join(parts) + "。"

    climate_id = (ha_cfg.get("climate_id") or "").strip()
    if climate_id and any(k in t for k in ("打开空调", "开启空调", "开空调")):
        ha_request(ha_cfg, "/api/services/climate/turn_on", {"entity_id": climate_id})
        return "已打开空调。"
    if climate_id and any(k in t for k in ("关闭空调", "关掉空调", "关空调")):
        ha_request(ha_cfg, "/api/services/climate/turn_off", {"entity_id": climate_id})
        return "已关闭空调。"

    return None


def try_ha_assist(text, ha_cfg):
    try:
        res = ha_request(ha_cfg, "/api/conversation/process", {"text": text, "language": "zh"})
        if not res:
            return None
        resp = res.get("response") or {}
        rtype = resp.get("response_type") or ""
        speech = ((resp.get("speech") or {}).get("plain") or {}).get("speech") or ""
        if rtype == "action_done" and speech:
            return speech.strip()
        return None
    except Exception:
        return None


def is_music_playing():
    for path in ("/run/bonjour_ma.txt", "/run/bonjour_dlna.txt"):
        try:
            with open(path, "r", encoding="utf-8") as f:
                if "state=PLAYING" in f.read():
                    return True
        except Exception:
            pass
    return False


def handle_voice(lib, model):
    cfg = read_json(AI_CFG)
    ha_cfg = read_json(HA_CFG)
    tts_voice = cfg.get("tts_voice") or "zh-CN-XiaoxiaoNeural"

    llm_url = (cfg.get("llm_url") or "").rstrip("/")
    if llm_url and not llm_url.endswith("/v1"):
        llm_url += "/v1"
    llm_key = cfg.get("llm_key") or ""
    llm_model = cfg.get("llm_model") or "Qwen/Qwen2.5-7B-Instruct"
    asr_url = (cfg.get("asr_url") or "").strip().rstrip("/")
    if asr_url and not asr_url.endswith("/v1"):
        asr_url += "/v1"
    asr_key = cfg.get("asr_key") or llm_key
    asr_model = cfg.get("asr_model") or "FunAudioLLM/SenseVoiceSmall"

    text = ""
    if asr_url:
        try:
            text = multipart_post_audio(f"{asr_url}/audio/transcriptions", asr_key, asr_model, VOICE_WAV)
        except Exception as e:
            print("Cloud ASR failed, fallback Vosk:", repr(e), flush=True)
    if not text:
        text = vosk_transcribe(lib, model, VOICE_WAV)
    print("ASR:", text, flush=True)
    # SenseVoiceSmall marks singing/background music with 🎼 — silently abort false wake from lyrics
    if "🎼" in text or "♪" in text:
        print("False wake (music/lyrics detected), ignoring.", flush=True)
        return False
    if not text:
        set_voice_ui("speaking", "没听清，请再说一次")
        speak("没听清，请再说一次。", tts_voice)
        time.sleep(1.2)
        return False

    set_voice_ui("thinking", f"你: {text}")

    local_reply = try_local_qa(text, ha_cfg)
    if local_reply is not None:
        print("LocalQA:", local_reply, flush=True)
        set_voice_ui("speaking", local_reply)
        speak(local_reply, tts_voice)
        time.sleep(1.8)
        return False

    music_reply = try_music_command(text, ha_cfg)
    if music_reply is not None:
        print("MusicCmd:", music_reply, flush=True)
        set_voice_ui("speaking", music_reply)
        speak(music_reply, tts_voice)
        time.sleep(1.8)
        return ("音量" in music_reply or "暂停" in music_reply)

    assist_reply = try_ha_assist(text, ha_cfg)
    if assist_reply is not None:
        print("HAAssist:", assist_reply, flush=True)
        set_voice_ui("speaking", assist_reply)
        speak(assist_reply, tts_voice)
        time.sleep(1.8)
        return False

    if not llm_url:
        set_voice_ui("speaking", "未配置大模型地址")
        speak("未配置大模型地址。", tts_voice)
        time.sleep(1.5)
        return False

    sys_prompt = cfg.get("system_prompt") or "你是桌面智能闹钟助手，回答简洁自然。"
    sys_prompt += " 若用户要求开关空调或ECO模式，请在回复末尾附带标签：[AC_ON]、[AC_OFF]、[ECO_TOGGLE] 之一。"
    try:
        payload = json.dumps({
            "model": llm_model,
            "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": text}],
            "max_tokens": 120,
        }).encode("utf-8")
        hdrs = {"User-Agent": "curl/8.0", "Content-Type": "application/json"}
        if llm_key:
            hdrs["Authorization"] = f"Bearer {llm_key}"
        req = urllib.request.Request(f"{llm_url}/chat/completions", data=payload, headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            reply = json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
        if "[AC_ON]" in reply and ha_cfg.get("climate_id"):
            ha_request(ha_cfg, "/api/services/climate/turn_on", {"entity_id": ha_cfg["climate_id"]})
            reply = reply.replace("[AC_ON]", "").strip()
        if "[AC_OFF]" in reply and ha_cfg.get("climate_id"):
            ha_request(ha_cfg, "/api/services/climate/turn_off", {"entity_id": ha_cfg["climate_id"]})
            reply = reply.replace("[AC_OFF]", "").strip()
        if "[ECO_TOGGLE]" in reply and ha_cfg.get("eco_switch_id"):
            ha_request(ha_cfg, "/api/services/switch/toggle", {"entity_id": ha_cfg["eco_switch_id"]})
            reply = reply.replace("[ECO_TOGGLE]", "").strip()
        print("LLM:", reply, flush=True)
        set_voice_ui("speaking", reply)
        speak(reply, tts_voice)
        time.sleep(2.2)
    except Exception as e:
        print("LLM err:", repr(e), flush=True)
        set_voice_ui("speaking", "请求失败，请稍后再试")
        time.sleep(1.5)


def main():
    if not os.path.exists(VOSK_LIB) or not os.path.exists(VOSK_MODEL):
        print("Vosk missing, exiting.", flush=True)
        return

    lib = ctypes.CDLL(VOSK_LIB)
    lib.vosk_set_log_level(-1)
    lib.vosk_model_new.restype = ctypes.c_void_p
    lib.vosk_model_new.argtypes = [ctypes.c_char_p]
    lib.vosk_recognizer_new.restype = ctypes.c_void_p
    lib.vosk_recognizer_new.argtypes = [ctypes.c_void_p, ctypes.c_float]
    lib.vosk_recognizer_new_grm.restype = ctypes.c_void_p
    lib.vosk_recognizer_new_grm.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_char_p]
    lib.vosk_recognizer_accept_waveform.restype = ctypes.c_int
    lib.vosk_recognizer_accept_waveform.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    lib.vosk_recognizer_result.restype = ctypes.c_char_p
    lib.vosk_recognizer_result.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_partial_result.restype = ctypes.c_char_p
    lib.vosk_recognizer_partial_result.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_final_result.restype = ctypes.c_char_p
    lib.vosk_recognizer_final_result.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_reset.argtypes = [ctypes.c_void_p]
    lib.vosk_recognizer_free.argtypes = [ctypes.c_void_p]

    model = lib.vosk_model_new(VOSK_MODEL.encode("utf-8"))
    if not model:
        print("Failed to load Vosk model.", flush=True)
        return

    ding_wav = ensure_ding_wav()
    set_voice_ui("idle", "")
    threading.Thread(target=prewarm_tts_cache, daemon=True).start()
    last_words_str = ""
    rec = None

    while True:
        cfg = read_json(AI_CFG)
        if cfg.get("wake_enabled", True) is False:
            time.sleep(2)
            continue

        words_str = cfg.get("wake_words") or "你好 闹钟,小 智"
        words = [w.strip() for w in words_str.replace("，", ",").split(",") if w.strip()] or ["你好 闹钟", "小 智"]
        if rec is None or words_str != last_words_str:
            if rec:
                lib.vosk_recognizer_free(rec)
            grm = json.dumps(words + ["[unk]"], ensure_ascii=False).encode("utf-8")
            rec = lib.vosk_recognizer_new_grm(model, 16000.0, grm)
            last_words_str = words_str

        proc = subprocess.Popen(
            ["arecord", "-q", "-D", "plughw:2,0", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        triggered = False
        try:
            while True:
                cfg2 = read_json(AI_CFG)
                if cfg2.get("wake_enabled", True) is False or (cfg2.get("wake_words") or "你好 闹钟,小 智") != last_words_str:
                    break
                chunk = proc.stdout.read(4000)
                if not chunk:
                    break
                accepted = lib.vosk_recognizer_accept_waveform(rec, chunk, len(chunk))
                playing_now = is_music_playing()
                # During music playback, only accept finalized full utterances (no partial lyric false triggers)
                if playing_now and not accepted:
                    continue
                res_raw = lib.vosk_recognizer_result(rec) if accepted else lib.vosk_recognizer_partial_result(rec)
                if res_raw:
                    try:
                        res_obj = json.loads(res_raw.decode("utf-8", errors="ignore"))
                        txt = (res_obj.get("text") or res_obj.get("partial") or "").strip()
                    except Exception:
                        txt = ""
                    if not txt:
                        continue
                    # During playback, ignore very short 2-char wake words (e.g. "小 智") that lyrics constantly mimic
                    active_words = [w for w in words if (not playing_now) or len(w.replace(" ", "")) >= 3]
                    if not active_words:
                        active_words = words
                    if any(w in txt for w in active_words):
                        triggered = True
                        lib.vosk_recognizer_reset(rec)
                        break
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except Exception:
                proc.kill()

        if triggered:
            wake_screen()
            set_voice_ui("listening", "我在听，请说...")
            ha_cfg_now = read_json(HA_CFG)
            duck_pid, prev_vol = duck_player_volume(ha_cfg_now)
            skip_restore = False
            try:
                subprocess.run(["aplay", "-q", "-D", "default", ding_wav], check=False)
                has_speech = record_with_vad(VOICE_WAV)
                if has_speech:
                    set_voice_ui("thinking", "正在识别与思考...")
                    skip_restore = bool(handle_voice(lib, model))
                else:
                    print("VAD: no speech detected", flush=True)
            finally:
                set_voice_ui("idle", "")
                if not skip_restore:
                    restore_player_volume(ha_cfg_now, duck_pid, prev_vol)


if __name__ == "__main__":
    main()
