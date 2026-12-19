#!/usr/bin/env python3
import os, re, time, html, subprocess, threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs

WPA_CONF = "/etc/wpa_supplicant/wpa_supplicant.conf"
HOSTAPD_CONF = "/tmp/bonjour_hostapd.conf"
DNSMASQ_CONF = "/tmp/bonjour_dnsmasq.conf"
AP_STATE_FILE = "/run/bonjour_wifi_ap.txt"
AP_SSID = "Bonjour-Setup"
AP_IP = "192.168.4.1"

scanned_ssids = []
pending_creds = None
creds_event = threading.Event()
ap_http_server = None


def run_out(cmd):
    try:
        return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=10).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def is_wifi_connected():
    ip_out = run_out(["ip", "-4", "addr", "show", "wlan0"])
    if "inet " not in ip_out or AP_IP in ip_out:
        return False
    st_out = run_out(["wpa_cli", "-i", "wlan0", "status"])
    return "wpa_state=COMPLETED" in st_out


def scan_ssids():
    global scanned_ssids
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
    scanned_ssids = [k for k, _ in sorted(found.items(), key=lambda x: -x[1])][:15]


def write_ap_state(active):
    try:
        if active:
            with open(AP_STATE_FILE, "w", encoding="utf-8") as f:
                f.write(f"ap=1\nssid={AP_SSID}\nip={AP_IP}\n")
        else:
            if os.path.exists(AP_STATE_FILE):
                os.unlink(AP_STATE_FILE)
    except Exception:
        pass


def save_wpa_network(ssid, psk):
    header = "ctrl_interface=/var/run/wpa_supplicant\nupdate_config=1\nap_scan=1\n"
    existing = ""
    if os.path.exists(WPA_CONF):
        with open(WPA_CONF, "r", encoding="utf-8", errors="ignore") as f:
            existing = f.read()

    # Keep existing networks except duplicate of target SSID
    blocks = re.findall(r"network\s*=\s*\{.*?\}", existing, re.S)
    kept = []
    max_prio = 1
    for blk in blocks:
        pm = re.search(r"priority\s*=\s*(\d+)", blk)
        if pm:
            max_prio = max(max_prio, int(pm.group(1)))
        sm = re.search(r'ssid\s*=\s*"(.*?)"', blk)
        if sm and sm.group(1) == ssid:
            continue
        kept.append(blk)

    new_prio = max_prio + 1
    esc_ssid = ssid.replace('"', '\\"')
    if psk:
        esc_psk = psk.replace('"', '\\"')
        new_blk = f'network={{\n\tssid="{esc_ssid}"\n\tpsk="{esc_psk}"\n\tkey_mgmt=WPA-PSK\n\tpriority={new_prio}\n}}'
    else:
        new_blk = f'network={{\n\tssid="{esc_ssid}"\n\tkey_mgmt=NONE\n\tpriority={new_prio}\n}}'

    kept.append(new_blk)
    with open(WPA_CONF, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(kept) + "\n")


class SetupHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _html_reply(self, body, code=200):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # Captive portal auto-trigger redirects
        if self.path in ("/generate_204", "/gen_204", "/hotspot-detect.html", "/connecttest.txt", "/ncsi.txt"):
            self.send_response(302)
            self.send_header("Location", f"http://{AP_IP}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        opts = ""
        for s in scanned_ssids:
            es = html.escape(s, quote=True)
            opts += f'<button type="button" class="chip" onclick="pick(\'{es}\')">{es}</button>'
        if not opts:
            opts = '<span class="muted">未扫描到 Wi-Fi，请手动输入名称</span>'

        page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bonjour 闹钟配网</title>
<style>
body{{font-family:sans-serif;background:#FFF8EE;color:#3E2723;margin:0;padding:20px}}
.card{{max-width:400px;margin:0 auto;background:#fff;border:1px solid #F5DEC0;border-radius:16px;padding:20px;box-shadow:0 4px 16px rgba(62,39,35,.06)}}
h2{{margin:0 0 8px;color:#C2410C;font-size:20px}}
p{{margin:0 0 14px;color:#6D4C41;font-size:14px}}
.chips{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}}
.chip{{background:#FFF1E0;border:1px solid #F5D0A9;color:#3E2723;border-radius:18px;padding:6px 12px;font-size:13px;cursor:pointer}}
label{{display:block;font-size:13px;color:#6D4C41;margin-bottom:4px}}
input{{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #E2C6A6;border-radius:10px;font-size:15px;margin-bottom:14px}}
.btn{{width:100%;padding:12px;background:#EA580C;color:#fff;border:none;border-radius:10px;font-size:16px;font-weight:bold;cursor:pointer}}
.muted{{font-size:13px;color:#9A6B4C}}
</style></head><body>
<div class="card">
<h2>Bonjour 闹钟 Wi-Fi 配网</h2>
<p>请选择或输入要连接的 2.4GHz Wi-Fi：</p>
<div class="chips">{opts}</div>
<form method="post" action="/save">
<label>Wi-Fi 名称 (SSID)</label>
<input id="ssid" name="ssid" required placeholder="输入 Wi-Fi 名称">
<label>Wi-Fi 密码（无密码可留空）</label>
<input name="psk" type="password" placeholder="输入 Wi-Fi 密码">
<button class="btn" type="submit">保存并连接</button>
</form></div>
<script>function pick(s){{document.getElementById('ssid').value=s;}}</script>
</body></html>"""
        self._html_reply(page)

    def do_POST(self):
        global pending_creds
        if self.path != "/save":
            self.send_error(404)
            return
        ln = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(ln).decode("utf-8", errors="ignore")
        qs = parse_qs(body)
        ssid = qs.get("ssid", [""])[0].strip()
        psk = qs.get("psk", [""])[0]
        if not ssid:
            self._html_reply("<h3>Wi-Fi 名称不能为空</h3><a href='/'>返回</a>")
            return
        pending_creds = (ssid, psk)
        creds_event.set()
        self._html_reply("""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>正在连接</title></head>
<body style="font-family:sans-serif;background:#FFF8EE;color:#3E2723;padding:30px;text-align:center">
<h2 style="color:#C2410C">已保存 Wi-Fi 配置</h2>
<p>闹钟正在切换并连接新网络，请稍候约 15 秒...</p>
</body></html>""")


def start_ap_mode():
    global ap_http_server
    scan_ssids()
    subprocess.run(["rc-service", "bonjour-web", "stop"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["killall", "dhcpcd", "wpa_supplicant", "hostapd", "dnsmasq"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.5)

    subprocess.run(["ip", "addr", "flush", "dev", "wlan0"], check=False)
    subprocess.run(["ip", "link", "set", "wlan0", "up"], check=False)
    subprocess.run(["ip", "addr", "add", f"{AP_IP}/24", "dev", "wlan0"], check=False)

    with open(HOSTAPD_CONF, "w") as f:
        f.write(
            f"interface=wlan0\n"
            f"driver=nl80211\n"
            f"ssid={AP_SSID}\n"
            f"hw_mode=g\n"
            f"channel=6\n"
            f"ignore_broadcast_ssid=0\n"
        )
    with open(DNSMASQ_CONF, "w") as f:
        f.write(
            f"interface=wlan0\n"
            f"bind-interfaces\n"
            f"dhcp-range=192.168.4.10,192.168.4.50,255.255.255.0,12h\n"
            f"address=/#/{AP_IP}\n"
        )

    subprocess.Popen(["hostapd", "-B", HOSTAPD_CONF], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.Popen(["dnsmasq", "-C", DNSMASQ_CONF], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    write_ap_state(True)

    ap_http_server = HTTPServer(("0.0.0.0", 80), SetupHandler)
    threading.Thread(target=ap_http_server.serve_forever, daemon=True).start()


def stop_ap_and_connect():
    global ap_http_server
    write_ap_state(False)
    if ap_http_server:
        try:
            ap_http_server.shutdown()
            ap_http_server.server_close()
        except Exception:
            pass
        ap_http_server = None

    subprocess.run(["killall", "hostapd", "dnsmasq"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["ip", "addr", "flush", "dev", "wlan0"], check=False)
    subprocess.run(["ip", "link", "set", "wlan0", "up"], check=False)
    subprocess.Popen(["wpa_supplicant", "-B", "-i", "wlan0", "-c", WPA_CONF], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.Popen(["dhcpcd", "-b", "wlan0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    global pending_creds
    write_ap_state(False)
    # Give initial boot wpa_supplicant + dhcpcd 25s to connect
    for _ in range(25):
        if is_wifi_connected():
            break
        time.sleep(1)

    down_streak = 0 if is_wifi_connected() else 60
    while True:
        if is_wifi_connected() or os.path.exists("/run/bonjour_wifi_busy"):
            down_streak = 0
            time.sleep(15)
            continue

        down_streak += 15
        if down_streak < 60:
            time.sleep(15)
            continue

        # Enter AP provisioning mode
        creds_event.clear()
        pending_creds = None
        start_ap_mode()

        # Wait for user to submit Wi-Fi credentials via phone
        while not creds_event.wait(timeout=5):
            pass

        if pending_creds:
            ssid, psk = pending_creds
            backup_conf = ""
            if os.path.exists(WPA_CONF):
                with open(WPA_CONF, "r", encoding="utf-8", errors="ignore") as bf:
                    backup_conf = bf.read()

            save_wpa_network(ssid, psk)
            stop_ap_and_connect()

            # Wait up to 18s to verify new Wi-Fi connected
            ok = False
            for _ in range(18):
                if is_wifi_connected():
                    ok = True
                    break
                time.sleep(1)

            # Fallback: if failed, restore previous saved networks and try connecting for 15s
            if not ok and backup_conf:
                with open(WPA_CONF, "w", encoding="utf-8") as bf:
                    bf.write(backup_conf)
                subprocess.run(["wpa_cli", "-i", "wlan0", "reconfigure"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(15):
                    if is_wifi_connected():
                        ok = True
                        break
                    time.sleep(1)

            if ok:
                subprocess.run(["rc-service", "bonjour-web", "start"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                down_streak = 0
            else:
                down_streak = 60


if __name__ == "__main__":
    main()
