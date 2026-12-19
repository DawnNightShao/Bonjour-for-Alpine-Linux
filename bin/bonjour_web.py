#!/usr/bin/env python3
import os, re, time, json, subprocess, threading, urllib.request, urllib.error
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse

WPA_CONF = "/etc/wpa_supplicant/wpa_supplicant.conf"
WIFI_BUSY = "/run/bonjour_wifi_busy"

HA_CFG = "/etc/bonjour_ha.json"
AI_CFG = "/etc/bonjour_ai.json"
CLK_CFG = "/etc/bonjour_clock.json"
ALARMS_CFG = "/etc/bonjour_alarms.json"

DEFAULT_AI = {
    "llm_url": "https://api.siliconflow.cn/v1",
    "llm_key": "",
    "llm_model": "Qwen/Qwen2.5-7B-Instruct",
    "asr_url": "",
    "asr_key": "",
    "asr_model": "FunAudioLLM/SenseVoiceSmall",
    "tts_voice": "zh-CN-XiaoxiaoNeural",
    "wake_enabled": True,
    "wake_words": "你好 闹钟,小 智",
    "system_prompt": "你是运行在桌面智能闹钟上的贴心中文语音助手，回答简洁自然，每次控制在50字以内。"
}

DEFAULT_CLK = {
    "city": "昌乐·营丘",
    "lat": 36.49072,
    "lon": 119.07286,
    "auto_night": True,
    "manual_brightness": 210
}

def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
            res = dict(default)
            res.update(d)
            return res
    except Exception:
        return dict(default)

def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

HTML_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bonjour 智能闹钟控制台</title>
<style>
  :root{--bg:#f4f6f9;--card:#fff;--pri:#0ea5e9;--pri2:#0284c7;--txt:#1e293b;--sub:#64748b;--bd:#e2e8f0;--ok:#10b981;}
  *{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
  body{margin:0;background:var(--bg);color:var(--txt);padding:16px}
  .wrap{max-width:760px;margin:0 auto}
  .hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;flex-wrap:wrap;gap:8px}
  .hdr h1{margin:0;font-size:20px}
  .badge{background:#e0f2fe;color:#0369a1;padding:4px 10px;border-radius:99px;font-size:12px;font-weight:600}
  .card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:18px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.04)}
  .card h2{margin:0 0 12px;font-size:16px;border-bottom:1px solid var(--bd);padding-bottom:8px}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
  @media(max-width:600px){.grid{grid-template-columns:1fr}}
  label{display:block;font-size:12px;color:var(--sub);margin-bottom:4px;font-weight:600}
  input,select,textarea{width:100%;padding:9px 11px;border:1px solid var(--bd);border-radius:8px;font-size:14px;background:#f8fafc;color:var(--txt)}
  input:focus,select:focus,textarea:focus{outline:none;border-color:var(--pri);background:#fff}
  .row{display:flex;gap:10px;margin-top:12px;flex-wrap:wrap;align-items:center}
  button{background:var(--pri);color:#fff;border:none;padding:9px 16px;border-radius:8px;font-size:14px;font-weight:600;cursor:pointer}
  button:hover{background:var(--pri2)}
  button.sec{background:#e2e8f0;color:#334155}
  button.sec:hover{background:#cbd5e1}
  button.ok{background:var(--ok)}
  .msg{font-size:13px;color:var(--ok);font-weight:600}
  .sys{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--sub)}
  .sys b{color:var(--txt)}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <h1>Bonjour 纯 Linux 闹钟控制台</h1>
    <span class="badge" id="sys-badge">加载中...</span>
  </div>

  <div class="card">
    <h2>1. AI 语音助手配置（OpenAI 兼容接口）</h2>
    <div class="grid">
      <div><label>大模型 API Base URL</label><input id="llm_url" placeholder="https://api.siliconflow.cn/v1" onchange="fetchModels(true)"></div>
      <div>
        <label>大模型名称 (Model)</label>
        <div style="display:flex;gap:6px">
          <input id="llm_model" placeholder="Qwen/Qwen2.5-7B-Instruct" style="flex:1">
          <button type="button" class="sec" onclick="fetchModels(false)" style="padding:8px 10px;white-space:nowrap">拉取列表</button>
        </div>
        <select id="llm_model_select" onchange="if(this.value)document.getElementById('llm_model').value=this.value" style="margin-top:6px;display:none"></select>
      </div>
      <div style="grid-column:1/-1"><label>大模型 API Key（本地 Ollama 可留空）</label><input id="llm_key" type="password" placeholder="sk-..." onchange="fetchModels(true)"></div>
      <div><label>语音识别 ASR URL（留空则复用上方大模型地址）</label><input id="asr_url" placeholder="留空自动复用"></div>
      <div><label>ASR 模型名</label><input id="asr_model" placeholder="FunAudioLLM/SenseVoiceSmall"></div>
      <div><label>ASR API Key（留空则复用上方 Key）</label><input id="asr_key" type="password" placeholder="留空自动复用"></div>
      <div><label>TTS 播报音色 (Edge-TTS)</label>
        <select id="tts_voice">
          <option value="zh-CN-XiaoxiaoNeural">晓晓 (温柔女声)</option>
          <option value="zh-CN-YunxiNeural">云希 (阳光男声)</option>
          <option value="zh-CN-YunjianNeural">云健 (沉稳男声)</option>
          <option value="zh-CN-XiaoyiNeural">晓伊 (活泼女声)</option>
        </select>
      </div>
      <div><label>离线语音唤醒</label>
        <select id="wake_enabled"><option value="true">开启</option><option value="false">关闭</option></select>
      </div>
      <div><label>唤醒词（空格分词，逗号分隔多个）</label><input id="wake_words" placeholder="你好 闹钟,小 智"></div>
      <div style="grid-column:1/-1"><label>系统提示词 (System Prompt)</label><textarea id="system_prompt" rows="2"></textarea></div>
    </div>
    <div class="row">
      <button onclick="saveAI()">保存 AI 配置</button>
      <input id="tts_test_txt" value="你好，我是你的桌面智能闹钟！" style="flex:1;min-width:180px">
      <button class="sec" onclick="testTTS()">测试语音播报</button>
      <span class="msg" id="ai_msg"></span>
    </div>
  </div>

  <div class="card">
    <h2>2. Home Assistant 智能家居配置</h2>
    <div class="grid">
      <div><label>HA 地址</label><input id="ha_url"></div>
      <div><label>长期访问令牌 (Token)</label><input id="ha_token" type="password"></div>
      <div><label>空调实体 ID</label><input id="climate_id"></div>
      <div><label>ECO 开关实体 ID</label><input id="eco_switch_id"></div>
      <div><label>功率传感器 ID</label><input id="power_id"></div>
      <div><label>PM2.5 传感器 ID</label><input id="pm25_id"></div>
      <div><label>音乐播放器实体 ID (HA / Music Assistant)</label><input id="media_player_id" placeholder="media_player.bonjour"></div>
      <div><label>Music Assistant 地址（可选）</label><input id="ma_url" placeholder="http://192.168.31.92:8095"></div>
    </div>
    <div class="row">
      <button onclick="saveHA()">保存 HA 配置</button>
      <span class="msg" id="ha_msg"></span>
    </div>
  </div>

  <div class="card">
    <h2>3. 时钟显示与系统操作</h2>
    <div class="grid">
      <div><label>显示城市名称</label><input id="city"></div>
      <div><label>经纬度 (lat, lon)</label><div style="display:flex;gap:8px"><input id="lat"><input id="lon"></div></div>
      <div><label>夜间自动调暗 (22:00-07:00)</label>
        <select id="auto_night"><option value="true">开启</option><option value="false">关闭</option></select>
      </div>
      <div><label>日间背光亮度 (15-255)</label><input id="manual_brightness" type="number" min="15" max="255"></div>
    </div>
    <div class="row">
      <button onclick="saveClk()">保存并应用设置</button>
      <button class="sec" onclick="restartClock()">重启时钟界面</button>
      <button class="sec" onclick="syncTime()">立即校准时间</button>
      <span class="msg" id="clk_msg"></span>
    </div>
  </div>

  <div class="card">
    <h2>4. Wi-Fi 网络配置与切换</h2>
    <div class="sys" style="margin-bottom:12px">
      <span>当前连接：<b id="wifi_cur">检测中...</b></span>
      <span>IP：<b id="wifi_ip">--</b></span>
    </div>
    <div style="margin-bottom:12px">
      <label>已保存的网络（点击可直接切换，失败自动回退可用网络）</label>
      <div id="wifi_saved" style="display:flex;flex-wrap:wrap;gap:8px;margin-top:6px"></div>
    </div>
    <div class="grid">
      <div>
        <label>新 Wi-Fi 名称 (SSID)</label>
        <div style="display:flex;gap:6px">
          <input id="wifi_ssid" placeholder="输入或扫描选择 Wi-Fi" style="flex:1">
          <button type="button" class="sec" onclick="scanWifi()" style="padding:8px 10px;white-space:nowrap">扫描附近</button>
        </div>
        <select id="wifi_scan_sel" onchange="if(this.value)document.getElementById('wifi_ssid').value=this.value" style="margin-top:6px;display:none"></select>
      </div>
      <div><label>Wi-Fi 密码（开放网络可留空）</label><input id="wifi_psk" type="password" placeholder="输入密码"></div>
    </div>
    <div class="row">
      <button onclick="connectWifi()">连接并保存新 Wi-Fi</button>
      <button class="sec" onclick="loadWifi()">刷新状态</button>
      <span class="msg" id="wifi_msg"></span>
    </div>
  </div>

  <div class="card">
    <h2>5. 定时闹钟与提醒</h2>
    <div id="alarm_list" style="margin-bottom:12px;font-size:14px;color:var(--sub)">加载中...</div>
    <div class="grid">
      <div><label>时间 (HH:MM)</label><input id="al_time" type="time" value="07:30"></div>
      <div><label>重复规则</label>
        <select id="al_days">
          <option value="daily">每天</option>
          <option value="workday">工作日 (周一至周五)</option>
          <option value="once">仅一次</option>
        </select>
      </div>
      <div style="grid-column:1/-1"><label>提醒备注</label><input id="al_label" placeholder="例如：起床、喝水、吃药"></div>
    </div>
    <div class="row">
      <button onclick="addAlarm()">添加闹钟</button>
      <button class="sec" onclick="stopAlarm()">停止响铃</button>
      <button class="sec" onclick="loadAlarms()">刷新列表</button>
      <span class="msg" id="al_msg"></span>
    </div>
  </div>
</div>

<script>
async function loadAll(){
  const r = await fetch('/api/config');
  const d = await r.json();
  document.getElementById('sys-badge').textContent = `内存 ${d.sys.mem} · 芯片 ${d.sys.cpu_temp}`;
  for(const k of ['llm_url','llm_model','llm_key','asr_url','asr_model','asr_key','tts_voice','wake_words','system_prompt']){
    if(document.getElementById(k)) document.getElementById(k).value = d.ai[k] || '';
  }
  document.getElementById('wake_enabled').value = String(d.ai.wake_enabled !== false);
  document.getElementById('ha_url').value = d.ha.url || '';
  document.getElementById('ha_token').value = d.ha.token || '';
  for(const k of ['climate_id','eco_switch_id','power_id','pm25_id','media_player_id','ma_url']){
    document.getElementById(k).value = d.ha[k] || '';
  }
  document.getElementById('city').value = d.clk.city || '';
  document.getElementById('lat').value = d.clk.lat || '';
  document.getElementById('lon').value = d.clk.lon || '';
  document.getElementById('auto_night').value = String(d.clk.auto_night !== false);
  document.getElementById('manual_brightness').value = d.clk.manual_brightness || 210;
  if(d.ai.llm_url) fetchModels(true);
  loadAlarms();
}
async function loadAlarms(){
  try{
    const r = await fetch('/api/alarms');
    const d = await r.json();
    const box = document.getElementById('alarm_list');
    const items = d.alarms || [];
    if(!items.length){
      box.innerHTML = '暂无闹钟，可在此添加或直接对闹钟说「定一个7点半的闹钟」。';
      return;
    }
    const dayText = ds => {
      if(!ds || !ds.length) return '仅一次';
      if(ds.length === 7) return '每天';
      if(ds.join(',') === '0,1,2,3,4') return '工作日';
      return ds.map(i => ['一','二','三','四','五','六','日'][i]).join('/');
    };
    box.innerHTML = items.map(a => `
      <div style="display:flex;align-items:center;justify-content:space-between;padding:8px 10px;border:1px solid var(--bd);border-radius:10px;margin-bottom:6px;background:${a.enabled?'#fff':'#f8fafc'}">
        <div><b style="font-size:17px;color:${a.enabled?'var(--txt)':'var(--sub)'}">${a.time||'--:--'}</b> · ${a.label||'提醒'} <span style="font-size:12px;color:var(--sub)">(${dayText(a.days)})</span></div>
        <div style="display:flex;gap:6px">
          <button class="${a.enabled?'ok':'sec'}" style="padding:4px 10px;font-size:12px" onclick="toggleAlarm('${a.id}', ${!a.enabled})">${a.enabled?'已开启':'已关闭'}</button>
          <button class="sec" style="padding:4px 10px;font-size:12px" onclick="delAlarm('${a.id}')">删除</button>
        </div>
      </div>`).join('');
  }catch(e){}
}
async function addAlarm(){
  const time = document.getElementById('al_time').value;
  if(!time) return;
  const mode = document.getElementById('al_days').value;
  const days = mode==='daily' ? [0,1,2,3,4,5,6] : (mode==='workday' ? [0,1,2,3,4] : []);
  const label = document.getElementById('al_label').value.trim() || '起床';
  await post('/api/alarm_add', {time, days, label}, 'al_msg');
  document.getElementById('al_label').value = '';
  loadAlarms();
}
async function toggleAlarm(id, enabled){
  await post('/api/alarm_toggle', {id, enabled}, 'al_msg');
  loadAlarms();
}
async function delAlarm(id){
  await post('/api/alarm_delete', {id}, 'al_msg');
  loadAlarms();
}
async function stopAlarm(){
  await post('/api/alarm_stop', {}, 'al_msg');
}
async function fetchModels(silent){
  const url = document.getElementById('llm_url').value.trim();
  const key = document.getElementById('llm_key').value.trim();
  if(!url) return;
  const el = document.getElementById('ai_msg');
  if(!silent) el.textContent = '正在拉取模型列表...';
  try{
    const r = await fetch('/api/fetch_models', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({llm_url:url, llm_key:key})});
    const res = await r.json();
    if(res.models && res.models.length){
      const sel = document.getElementById('llm_model_select');
      const cur = document.getElementById('llm_model').value.trim();
      sel.innerHTML = '<option value="">-- 从拉取的 ' + res.models.length + ' 个模型中选择 --</option>' +
        res.models.map(m => `<option value="${m}" ${m===cur?'selected':''}>${m}</option>`).join('');
      sel.style.display = 'block';
      if(!silent){ el.textContent = `已拉取 ${res.models.length} 个模型`; setTimeout(()=>el.textContent='', 3000); }
    } else if(!silent){
      el.textContent = res.msg || '未拉取到模型';
      setTimeout(()=>el.textContent='', 3500);
    }
  }catch(e){
    if(!silent) el.textContent = '拉取失败';
  }
}
async function post(url, body, msgId){
  const el = document.getElementById(msgId);
  el.textContent = '处理中...';
  const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  const res = await r.json();
  el.textContent = res.msg || '已完成';
  setTimeout(()=>el.textContent='', 3500);
}
function saveAI(){
  const body = {wake_enabled: document.getElementById('wake_enabled').value === 'true'};
  for(const k of ['llm_url','llm_model','llm_key','asr_url','asr_model','asr_key','tts_voice','wake_words','system_prompt']){
    body[k] = document.getElementById(k).value.trim();
  }
  post('/api/save_ai', body, 'ai_msg');
}
function saveHA(){
  post('/api/save_ha', {
    url: document.getElementById('ha_url').value.trim(),
    token: document.getElementById('ha_token').value.trim(),
    climate_id: document.getElementById('climate_id').value.trim(),
    eco_switch_id: document.getElementById('eco_switch_id').value.trim(),
    power_id: document.getElementById('power_id').value.trim(),
    pm25_id: document.getElementById('pm25_id').value.trim(),
    media_player_id: document.getElementById('media_player_id').value.trim(),
    ma_url: document.getElementById('ma_url').value.trim(),
    energy_id: 'sensor.ac_energy',
    forecast_id: 'sensor.azuoqi_forecast_minutely'
  }, 'ha_msg');
}
function saveClk(){
  post('/api/save_clk', {
    city: document.getElementById('city').value.trim(),
    lat: parseFloat(document.getElementById('lat').value),
    lon: parseFloat(document.getElementById('lon').value),
    auto_night: document.getElementById('auto_night').value === 'true',
    manual_brightness: parseInt(document.getElementById('manual_brightness').value) || 210
  }, 'clk_msg');
}
function testTTS(){
  post('/api/test_tts', {text: document.getElementById('tts_test_txt').value, voice: document.getElementById('tts_voice').value}, 'ai_msg');
}
function restartClock(){ post('/api/action', {cmd:'restart_clock'}, 'clk_msg'); }
function syncTime(){ post('/api/action', {cmd:'sync_time'}, 'clk_msg'); }

async function loadWifi(){
  try{
    const r = await fetch('/api/wifi_status');
    const d = await r.json();
    document.getElementById('wifi_cur').textContent = d.ssid || '未连接';
    document.getElementById('wifi_ip').textContent = d.ip || '--';
    const box = document.getElementById('wifi_saved');
    if(d.saved && d.saved.length){
      box.innerHTML = d.saved.map(s => {
        const active = (s === d.ssid);
        const es = s.replace(/'/g, "\\'");
        return `<span style="display:inline-flex;align-items:center;gap:6px;background:${active?'#e0f2fe':'#f1f5f9'};border:1px solid ${active?'#7dd3fc':'#cbd5e1'};padding:5px 10px;border-radius:8px;font-size:13px">
          <b>${s}${active?' (当前)':''}</b>
          ${!active?`<button type="button" style="padding:2px 8px;font-size:12px" onclick="switchWifi('${es}')">切换</button>`:''}
          <button type="button" class="sec" style="padding:2px 8px;font-size:12px" onclick="deleteWifi('${es}')">删除</button>
        </span>`;
      }).join('');
    } else {
      box.innerHTML = '<span style="color:#64748b;font-size:13px">暂无已保存网络</span>';
    }
  }catch(e){}
}
async function scanWifi(){
  const el = document.getElementById('wifi_msg');
  el.textContent = '正在扫描附近 Wi-Fi...';
  try{
    const r = await fetch('/api/wifi_scan');
    const d = await r.json();
    const sel = document.getElementById('wifi_scan_sel');
    if(d.ssids && d.ssids.length){
      sel.innerHTML = '<option value="">-- 扫描到 ' + d.ssids.length + ' 个网络，点击选择 --</option>' +
        d.ssids.map(s => `<option value="${s}">${s}</option>`).join('');
      sel.style.display = 'block';
      el.textContent = `扫描完成 (${d.ssids.length})`;
    } else {
      el.textContent = '未扫描到可用 Wi-Fi';
    }
  }catch(e){ el.textContent = '扫描失败'; }
  setTimeout(()=>el.textContent='', 3000);
}
function connectWifi(){
  const ssid = document.getElementById('wifi_ssid').value.trim();
  const psk = document.getElementById('wifi_psk').value;
  if(!ssid){ document.getElementById('wifi_msg').textContent='请输入 Wi-Fi 名称'; return; }
  post('/api/wifi_connect', {ssid, psk}, 'wifi_msg');
}
function switchWifi(ssid){
  post('/api/wifi_connect', {ssid, reuse:true}, 'wifi_msg');
}
async function deleteWifi(ssid){
  await post('/api/wifi_delete', {ssid}, 'wifi_msg');
  loadWifi();
}

loadAll();
loadWifi();
</script>
</body>
</html>
"""

def get_sys():
    mem = "--"
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0])
        used = (info["MemTotal"] - info.get("MemAvailable", info["MemFree"])) // 1024
        total = info["MemTotal"] // 1024
        mem = f"{used}/{total}M"
    except Exception:
        pass
    cpu_t = "--"
    for tp in ["/sys/class/thermal/thermal_zone0/temp", "/sys/devices/virtual/thermal/thermal_zone0/temp"]:
        if os.path.exists(tp):
            try:
                raw = int(open(tp).read().strip())
                cpu_t = f"{raw // 1000 if raw > 200 else raw}°C"
                break
            except Exception:
                pass
    return {"mem": mem, "cpu_temp": cpu_t}

def run_out(cmd):
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=10).decode("utf-8", errors="ignore")
    except Exception:
        return ""

def get_wifi_status():
    ssid = ""
    ip = ""
    st = run_out(["wpa_cli", "-i", "wlan0", "status"])
    for line in st.splitlines():
        if line.startswith("ssid="):
            ssid = line.split("=", 1)[1].strip()
        elif line.startswith("ip_address="):
            ip = line.split("=", 1)[1].strip()
    if not ip:
        out = run_out(["ip", "-4", "addr", "show", "wlan0"])
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)
        if m:
            ip = m.group(1)
    saved = []
    if os.path.exists(WPA_CONF):
        txt = open(WPA_CONF, "r", encoding="utf-8", errors="ignore").read()
        for sm in re.finditer(r'ssid\s*=\s*"(.*?)"', txt):
            s = sm.group(1)
            if s and s not in saved:
                saved.append(s)
    return {"ssid": ssid, "ip": ip, "saved": saved}

def scan_wifi_ssids():
    out = run_out(["iw", "dev", "wlan0", "scan"])
    found = {}
    cur_sig = -100
    for line in out.splitlines():
        s = line.strip()
        if s.startswith("signal:"):
            m = re.search(r"(-?\d+)", s)
            if m:
                cur_sig = int(m.group(1))
        elif s.startswith("SSID:"):
            ssid = s[5:].strip()
            if ssid and "\\x00" not in ssid:
                if ssid not in found or cur_sig > found[ssid]:
                    found[ssid] = cur_sig
    return [k for k, _ in sorted(found.items(), key=lambda x: -x[1])][:20]

def update_wpa_conf(ssid, psk=None, reuse=False, delete=False):
    header = "ctrl_interface=/var/run/wpa_supplicant\nupdate_config=1\nap_scan=1\n"
    existing = open(WPA_CONF, "r", encoding="utf-8", errors="ignore").read() if os.path.exists(WPA_CONF) else ""
    blocks = re.findall(r"network\s*=\s*\{.*?\}", existing, re.S)
    kept = []
    target_blk = None
    max_prio = 1
    for blk in blocks:
        pm = re.search(r"priority\s*=\s*(\d+)", blk)
        if pm:
            max_prio = max(max_prio, int(pm.group(1)))
        sm = re.search(r'ssid\s*=\s*"(.*?)"', blk)
        if sm and sm.group(1) == ssid:
            target_blk = blk
            continue
        kept.append(blk)
    if not delete:
        new_prio = max_prio + 1
        if reuse and target_blk:
            if re.search(r"priority\s*=\s*\d+", target_blk):
                new_blk = re.sub(r"priority\s*=\s*\d+", f"priority={new_prio}", target_blk)
            else:
                new_blk = target_blk.rstrip("}") + f"\tpriority={new_prio}\n}}"
            kept.append(new_blk)
        else:
            esc_ssid = ssid.replace('"', '\\"')
            if psk:
                esc_psk = psk.replace('"', '\\"')
                kept.append(f'network={{\n\tssid="{esc_ssid}"\n\tpsk="{esc_psk}"\n\tkey_mgmt=WPA-PSK\n\tpriority={new_prio}\n}}')
            else:
                kept.append(f'network={{\n\tssid="{esc_ssid}"\n\tkey_mgmt=NONE\n\tpriority={new_prio}\n}}')
    with open(WPA_CONF, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(kept) + "\n")

def switch_wifi_worker(ssid, psk, reuse):
    try:
        with open(WIFI_BUSY, "w") as bf:
            bf.write("1")
        backup_conf = open(WPA_CONF, "r", encoding="utf-8", errors="ignore").read() if os.path.exists(WPA_CONF) else ""
        update_wpa_conf(ssid, psk=psk, reuse=reuse)
        subprocess.run(["wpa_cli", "-i", "wlan0", "reconfigure"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["dhcpcd", "-n", "wlan0"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        ok = False
        for _ in range(16):
            st = run_out(["wpa_cli", "-i", "wlan0", "status"])
            if "wpa_state=COMPLETED" in st and f"ssid={ssid}" in st:
                ip_out = run_out(["ip", "-4", "addr", "show", "wlan0"])
                if "inet " in ip_out:
                    ok = True
                    break
            time.sleep(1)

        if not ok and backup_conf:
            with open(WPA_CONF, "w", encoding="utf-8") as bf:
                bf.write(backup_conf)
            subprocess.run(["wpa_cli", "-i", "wlan0", "reconfigure"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["dhcpcd", "-n", "wlan0"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        try:
            os.unlink(WIFI_BUSY)
        except OSError:
            pass

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass
    def _send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            b = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif p == "/api/config":
            self._send_json({
                "ai": read_json(AI_CFG, DEFAULT_AI),
                "ha": read_json(HA_CFG, {}),
                "clk": read_json(CLK_CFG, DEFAULT_CLK),
                "sys": get_sys()
            })
        elif p == "/api/wifi_status":
            self._send_json(get_wifi_status())
        elif p == "/api/wifi_scan":
            self._send_json({"ssids": scan_wifi_ssids()})
        elif p == "/api/alarms":
            try:
                with open(ALARMS_CFG, "r", encoding="utf-8") as f:
                    alarms = json.load(f)
                if not isinstance(alarms, list):
                    alarms = []
            except Exception:
                alarms = []
            self._send_json({"alarms": alarms})
        else:
            self.send_error(404)

    def do_POST(self):
        ln = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}
        p = urlparse(self.path).path
        if p == "/api/save_ai":
            cur = read_json(AI_CFG, DEFAULT_AI)
            cur.update(body)
            write_json(AI_CFG, cur)
            self._send_json({"msg": "AI 配置已保存"})
        elif p == "/api/save_ha":
            cur = read_json(HA_CFG, {})
            cur.update(body)
            write_json(HA_CFG, cur)
            self._send_json({"msg": "HA 配置已保存"})
        elif p == "/api/save_clk":
            cur = read_json(CLK_CFG, DEFAULT_CLK)
            cur.update(body)
            write_json(CLK_CFG, cur)
            self._send_json({"msg": "时钟配置已保存（重启时钟界面后立即应用）"})
        elif p in ("/api/alarm_add", "/api/alarm_toggle", "/api/alarm_delete"):
            try:
                with open(ALARMS_CFG, "r", encoding="utf-8") as f:
                    alarms = json.load(f)
                if not isinstance(alarms, list):
                    alarms = []
            except Exception:
                alarms = []
            if p == "/api/alarm_add":
                tm = (body.get("time") or "").strip()
                if not re.match(r"^\d{2}:\d{2}$", tm):
                    self._send_json({"msg": "时间格式错误"}, 400)
                    return
                alarms.append({
                    "id": f"w{int(time.time()*1000)%1000000}",
                    "time": tm,
                    "label": (body.get("label") or "起床").strip(),
                    "days": body.get("days") if isinstance(body.get("days"), list) else [],
                    "enabled": True,
                })
                msg = f"已添加 {tm} 闹钟"
            elif p == "/api/alarm_toggle":
                aid = body.get("id")
                for a in alarms:
                    if a.get("id") == aid:
                        a["enabled"] = bool(body.get("enabled", True))
                msg = "已更新闹钟状态"
            else:
                aid = body.get("id")
                alarms = [a for a in alarms if a.get("id") != aid]
                msg = "已删除闹钟"
            tmp = ALARMS_CFG + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(alarms, f, ensure_ascii=False, indent=2)
            os.replace(tmp, ALARMS_CFG)
            self._send_json({"msg": msg})
        elif p == "/api/alarm_stop":
            import socket as _sock
            try:
                s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
                s.sendto(b"ALARM_STOP", ("127.0.0.1", 19999))
                s.close()
            except Exception:
                pass
            self._send_json({"msg": "已发送停止响铃指令"})
        elif p == "/api/fetch_models":
            base = (body.get("llm_url") or "").rstrip("/")
            key = body.get("llm_key") or ""
            if not base:
                self._send_json({"models": [], "msg": "请先填写 API Base URL"})
                return
            hdrs = {"User-Agent": "curl/8.0", "Content-Type": "application/json"}
            if key:
                hdrs["Authorization"] = f"Bearer {key}"
            candidates = [f"{base}/models"]
            if not base.endswith("/v1"):
                candidates.append(f"{base}/v1/models")
            candidates.append(f"{base}/api/tags")
            last_err = ""
            for url in candidates:
                try:
                    req = urllib.request.Request(url, headers=hdrs)
                    with urllib.request.urlopen(req, timeout=8) as r:
                        data = json.loads(r.read().decode())
                    if "data" in data:
                        models = sorted([m.get("id", "") for m in data.get("data", []) if m.get("id")])
                    elif "models" in data:
                        models = sorted([m.get("name", "") for m in data.get("models", []) if m.get("name")])
                    else:
                        models = []
                    if models:
                        self._send_json({"models": models, "msg": f"拉取成功 ({len(models)})"})
                        return
                except urllib.error.HTTPError as e:
                    if e.code == 401:
                        self._send_json({"models": [], "msg": "401 未授权：请先填写有效的 API Key"})
                        return
                    last_err = f"HTTP {e.code}"
                except Exception as e:
                    last_err = str(e)[:40]
            self._send_json({"models": [], "msg": f"拉取失败: {last_err}"})
        elif p == "/api/test_tts":
            txt = body.get("text", "你好")
            voice = body.get("voice", "zh-CN-XiaoxiaoNeural")
            def run_tts():
                subprocess.run(["edge-tts", "--text", txt, "--voice", voice, "--write-media", "/tmp/web_tts.mp3"], check=False)
                subprocess.run(["mpg123", "-q", "/tmp/web_tts.mp3"], check=False)
            threading.Thread(target=run_tts, daemon=True).start()
            self._send_json({"msg": "正在播报..."})
        elif p == "/api/action":
            cmd = body.get("cmd")
            if cmd == "restart_clock":
                subprocess.Popen(["rc-service", "bonjour-clock", "restart"])
                self._send_json({"msg": "正在重启时钟界面..."})
            elif cmd == "sync_time":
                subprocess.Popen(["ntpd", "-n", "-q", "-p", "ntp.aliyun.com"])
                self._send_json({"msg": "已触发时间校准"})
            else:
                self._send_json({"msg": "未知指令"}, 400)
        elif p == "/api/wifi_connect":
            ssid = (body.get("ssid") or "").strip()
            psk = body.get("psk", "")
            reuse = bool(body.get("reuse", False))
            if not ssid:
                self._send_json({"msg": "Wi-Fi 名称不能为空"}, 400)
                return
            threading.Thread(target=switch_wifi_worker, args=(ssid, psk, reuse), daemon=True).start()
            self._send_json({"msg": f"正在切换到 {ssid}，若连接失败将自动切回其他可用网络..."})
        elif p == "/api/wifi_delete":
            ssid = (body.get("ssid") or "").strip()
            if ssid:
                update_wpa_conf(ssid, delete=True)
                subprocess.run(["wpa_cli", "-i", "wlan0", "reconfigure"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._send_json({"msg": f"已删除 {ssid}"})
            else:
                self._send_json({"msg": "参数错误"}, 400)
        else:
            self.send_error(404)

if __name__ == "__main__":
    if not os.path.exists(AI_CFG):
        write_json(AI_CFG, DEFAULT_AI)
    if not os.path.exists(CLK_CFG):
        write_json(CLK_CFG, DEFAULT_CLK)
    HTTPServer(("0.0.0.0", 80), Handler).serve_forever()
