#!/usr/bin/env python3
import os, re, socket, struct, threading, subprocess, time, html, json, uuid, urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler

UDN = "uuid:426f6e6a-6f75-7244-4c4e-413030303031"
NAME = "Bonjour 闹钟"
PORT = 49152
MPV_SOCK = "/tmp/mpv_dlna.sock"

cur_uri = ""
cur_title = "DLNA 音乐投屏"
next_uri = ""
next_title = ""
cur_state = "STOPPED"
cur_vol = 80
cur_pos = 0
cur_dur = 0
mpv_proc = None
lock = threading.Lock()
vol_event = threading.Event()
last_applied_vol = -1
subscribers = {}  # sid -> {"cb": url, "seq": int, "exp": float}

def get_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "192.168.31.139"

def mpv_cmd(cmd_list):
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.5)
        s.connect(MPV_SOCK)
        s.sendall((json.dumps({"command": cmd_list}) + "\n").encode("utf-8"))
        data = s.recv(1024).decode("utf-8", errors="ignore")
        s.close()
        return json.loads(data.splitlines()[0]) if data else {}
    except Exception:
        return {}

def fmt_hms(sec):
    try:
        sec = max(0, int(float(sec)))
    except Exception:
        sec = 0
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"

def parse_hms(txt):
    parts = txt.strip().split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        return float(parts[0])
    except Exception:
        return 0.0

def stop_play():
    global mpv_proc, cur_state, cur_pos, cur_dur
    if mpv_proc and mpv_proc.poll() is None:
        mpv_proc.terminate()
        try:
            mpv_proc.wait(timeout=1)
        except Exception:
            mpv_proc.kill()
    mpv_proc = None
    cur_state = "STOPPED"
    cur_pos = 0
    cur_dur = 0
    write_dlna_state()

def start_play(uri):
    global mpv_proc, cur_state
    stop_play()
    if not uri:
        return
    try:
        os.unlink(MPV_SOCK)
    except OSError:
        pass
    mpv_proc = subprocess.Popen(
        [
            "mpv", "--no-video", "--ao=alsa", "--audio-device=alsa/default",
            f"--volume={cur_vol}", f"--input-ipc-server={MPV_SOCK}", uri
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    cur_state = "PLAYING"
    write_dlna_state()

def desc_xml():
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<root xmlns="urn:schemas-upnp-org:device-1-0">'
        '<specVersion><major>1</major><minor>0</minor></specVersion>'
        '<device>'
        '<deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>'
        f'<friendlyName>{NAME}</friendlyName>'
        '<manufacturer>Bonjour</manufacturer>'
        '<modelName>Bonjour Clock</modelName>'
        f'<UDN>{UDN}</UDN>'
        '<serviceList>'
        '<service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>'
        '<serviceId>urn:upnp-org:serviceId:AVTransport</serviceId>'
        '<SCPDURL>/avt.xml</SCPDURL><controlURL>/ctl/avt</controlURL><eventSubURL>/evt/avt</eventSubURL></service>'
        '<service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>'
        '<serviceId>urn:upnp-org:serviceId:RenderingControl</serviceId>'
        '<SCPDURL>/rc.xml</SCPDURL><controlURL>/ctl/rc</controlURL><eventSubURL>/evt/rc</eventSubURL></service>'
        '<service><serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType>'
        '<serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>'
        '<SCPDURL>/cm.xml</SCPDURL><controlURL>/ctl/cm</controlURL><eventSubURL>/evt/cm</eventSubURL></service>'
        '</serviceList></device></root>'
    ).encode("utf-8")

AVT_XML = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>'
    '<actionList>'
    '<action><name>SetAVTransportURI</name></action>'
    '<action><name>SetNextAVTransportURI</name></action>'
    '<action><name>Play</name></action>'
    '<action><name>Pause</name></action>'
    '<action><name>Stop</name></action>'
    '<action><name>Next</name></action>'
    '<action><name>Seek</name></action>'
    '<action><name>GetTransportInfo</name></action>'
    '<action><name>GetPositionInfo</name></action>'
    '</actionList></scpd>'
).encode("utf-8")

RC_XML = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>'
    '<actionList><action><name>GetVolume</name></action><action><name>SetVolume</name></action></actionList></scpd>'
).encode("utf-8")

CM_XML = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>'
    '<actionList><action><name>GetProtocolInfo</name></action></actionList></scpd>'
).encode("utf-8")

def soap_resp(svc, act, body):
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        f'<s:Body><u:{act}Response xmlns:u="urn:schemas-upnp-org:service:{svc}:1">{body}</u:{act}Response></s:Body></s:Envelope>'
    ).encode("utf-8")

def extract_title(meta_raw, uri):
    title_found = ""
    if meta_raw:
        meta_xml = html.unescape(meta_raw)
        tm = re.search(r"<dc:title[^>]*>(.*?)</dc:title>", meta_xml, re.S)
        if tm:
            title_found = html.unescape(tm.group(1).strip())
    if not title_found and uri:
        base = uri.split("?")[0].rstrip("/").split("/")[-1]
        title_found = base[:40] if base else "DLNA 音乐投屏"
    return title_found or "DLNA 音乐投屏"

def _send_notify_thread(subs_snapshot, state_snap, uri_snap):
    last_change = (
        '<Event xmlns="urn:schemas-upnp-org:metadata-1-0/AVT/">'
        '<InstanceID val="0">'
        f'<TransportState val="{html.escape(state_snap)}"/>'
        f'<TransportStatus val="OK"/>'
        f'<AVTransportURI val="{html.escape(uri_snap)}"/>'
        f'<CurrentTrackURI val="{html.escape(uri_snap)}"/>'
        '</InstanceID></Event>'
    )
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
        f'<e:property><LastChange>{html.escape(last_change)}</LastChange></e:property>'
        '</e:propertyset>'
    ).encode("utf-8")
    for sid, cb, seq in subs_snapshot:
        try:
            req = urllib.request.Request(cb, data=body, method="NOTIFY")
            req.add_header("Content-Type", 'text/xml; charset="utf-8"')
            req.add_header("NT", "upnp:event")
            req.add_header("NTS", "upnp:propchange")
            req.add_header("SID", sid)
            req.add_header("SEQ", str(seq))
            urllib.request.urlopen(req, timeout=1.5).close()
        except Exception:
            pass

def notify_subscribers():
    now = time.time()
    snap = []
    dead = []
    for sid, info in subscribers.items():
        if info["exp"] < now:
            dead.append(sid)
        else:
            snap.append((sid, info["cb"], info["seq"]))
            info["seq"] += 1
    for sid in dead:
        subscribers.pop(sid, None)
    if snap:
        threading.Thread(target=_send_notify_thread, args=(snap, cur_state, cur_uri), daemon=True).start()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _reply(self, data, ctype="text/xml; charset=utf-8"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/desc.xml": self._reply(desc_xml())
        elif self.path == "/avt.xml": self._reply(AVT_XML)
        elif self.path == "/rc.xml": self._reply(RC_XML)
        elif self.path == "/cm.xml": self._reply(CM_XML)
        else: self.send_error(404)

    def do_SUBSCRIBE(self):
        with lock:
            sid = self.headers.get("SID", "").strip()
            cb_hdr = self.headers.get("CALLBACK", "")
            m = re.search(r"<([^>]+)>", cb_hdr)
            cb_url = m.group(1).strip() if m else ""
            if sid and sid in subscribers:
                subscribers[sid]["exp"] = time.time() + 1800
            elif cb_url:
                sid = f"uuid:{uuid.uuid4()}"
                subscribers[sid] = {"cb": cb_url, "seq": 0, "exp": time.time() + 1800}
            else:
                self.send_error(412)
                return
            self.send_response(200)
            self.send_header("SID", sid)
            self.send_header("TIMEOUT", "Second-1800")
            self.send_header("Content-Length", "0")
            self.end_headers()
            notify_subscribers()

    def do_UNSUBSCRIBE(self):
        with lock:
            sid = self.headers.get("SID", "").strip()
            subscribers.pop(sid, None)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_POST(self):
        global cur_uri, cur_title, next_uri, next_title, cur_vol, cur_state
        ln = int(self.headers.get("Content-Length", 0))
        req_b = self.rfile.read(ln).decode("utf-8", errors="ignore")
        act_hdr = self.headers.get("SOAPACTION", "")
        act = act_hdr.split("#")[-1].strip('" ')
        with lock:
            if act == "SetAVTransportURI":
                m = re.search(r"<CurrentURI[^>]*>(.*?)</CurrentURI>", req_b, re.S)
                if m:
                    new_uri = html.unescape(m.group(1).strip())
                    if new_uri != cur_uri:
                        cur_uri = new_uri
                        stop_play()
                next_uri = ""
                next_title = ""
                meta_m = re.search(r"<CurrentURIMetaData[^>]*>(.*?)</CurrentURIMetaData>", req_b, re.S)
                cur_title = extract_title(meta_m.group(1) if meta_m else "", cur_uri)
                write_dlna_state()
                notify_subscribers()
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "SetNextAVTransportURI":
                m = re.search(r"<NextURI[^>]*>(.*?)</NextURI>", req_b, re.S)
                if m:
                    next_uri = html.unescape(m.group(1).strip())
                meta_m = re.search(r"<NextURIMetaData[^>]*>(.*?)</NextURIMetaData>", req_b, re.S)
                next_title = extract_title(meta_m.group(1) if meta_m else "", next_uri)
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "Next":
                if next_uri:
                    cur_uri = next_uri
                    cur_title = next_title or "DLNA 音乐投屏"
                    next_uri = ""
                    next_title = ""
                    start_play(cur_uri)
                    notify_subscribers()
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "Play":
                if cur_state == "PAUSED_PLAYBACK" and mpv_proc and mpv_proc.poll() is None:
                    mpv_cmd(["set_property", "pause", False])
                    cur_state = "PLAYING"
                    write_dlna_state()
                elif cur_state != "PLAYING" or not mpv_proc or mpv_proc.poll() is not None:
                    start_play(cur_uri)
                notify_subscribers()
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "Pause":
                if mpv_proc and mpv_proc.poll() is None:
                    mpv_cmd(["set_property", "pause", True])
                    cur_state = "PAUSED_PLAYBACK"
                    write_dlna_state()
                    notify_subscribers()
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "Stop":
                next_uri = ""
                next_title = ""
                stop_play()
                notify_subscribers()
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "Seek":
                m = re.search(r"<Target[^>]*>(.*?)</Target>", req_b, re.S)
                if m and mpv_proc and mpv_proc.poll() is None:
                    sec = parse_hms(m.group(1))
                    mpv_cmd(["seek", sec, "absolute"])
                self._reply(soap_resp("AVTransport", act, ""))
            elif act == "GetTransportInfo":
                if mpv_proc and mpv_proc.poll() is not None and cur_state != "STOPPED":
                    if next_uri:
                        cur_uri = next_uri
                        cur_title = next_title or "DLNA 音乐投屏"
                        next_uri = ""
                        next_title = ""
                        start_play(cur_uri)
                        notify_subscribers()
                    else:
                        cur_state = "STOPPED"
                        write_dlna_state()
                        notify_subscribers()
                self._reply(soap_resp("AVTransport", act, f"<CurrentTransportState>{cur_state}</CurrentTransportState><CurrentTransportStatus>OK</CurrentTransportStatus><CurrentSpeed>1</CurrentSpeed>"))
            elif act == "GetPositionInfo":
                pos = fmt_hms(mpv_cmd(["get_property", "time-pos"]).get("data", 0))
                dur = fmt_hms(mpv_cmd(["get_property", "duration"]).get("data", 0))
                self._reply(soap_resp("AVTransport", act, f"<Track>1</Track><TrackDuration>{dur}</TrackDuration><TrackURI>{html.escape(cur_uri)}</TrackURI><RelTime>{pos}</RelTime><AbsTime>{pos}</AbsTime>"))
            elif act == "GetVolume":
                self._reply(soap_resp("RenderingControl", act, f"<CurrentVolume>{cur_vol}</CurrentVolume>"))
            elif act == "SetVolume":
                m = re.search(r"<DesiredVolume[^>]*>(\d+)</DesiredVolume>", req_b)
                if m:
                    set_volume(int(m.group(1)))
                self._reply(soap_resp("RenderingControl", act, ""))
            elif act == "GetProtocolInfo":
                self._reply(soap_resp("ConnectionManager", act, "<Source></Source><Sink>http-get:*:audio/*:*,http-get:*:video/*:*</Sink>"))
            else:
                self._reply(soap_resp("AVTransport", act or "OK", ""))

def ssdp_worker():
    ip = get_ip()
    loc = f"http://{ip}:{PORT}/desc.xml"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("", 1900))
    mreq = struct.pack("4sl", socket.inet_aton("239.255.255.250"), socket.INADDR_ANY)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
    sock.settimeout(2.0)
    nts = [
        "upnp:rootdevice",
        UDN,
        "urn:schemas-upnp-org:device:MediaRenderer:1",
        "urn:schemas-upnp-org:service:AVTransport:1",
        "urn:schemas-upnp-org:service:RenderingControl:1",
    ]
    last_adv = 0
    while True:
        if time.time() - last_adv > 20:
            for st in nts:
                usn = UDN if st == UDN else f"{UDN}::{st}"
                pkt = f"NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nCACHE-CONTROL: max-age=1800\r\nLOCATION: {loc}\r\nNT: {st}\r\nNTS: ssdp:alive\r\nSERVER: Linux/3.10 UPnP/1.0 Bonjour/1.0\r\nUSN: {usn}\r\n\r\n"
                sock.sendto(pkt.encode(), ("239.255.255.250", 1900))
            last_adv = time.time()
        try:
            data, addr = sock.recvfrom(2048)
            msg = data.decode("utf-8", errors="ignore")
            if "M-SEARCH" in msg:
                for st in nts:
                    usn = UDN if st == UDN else f"{UDN}::{st}"
                    resp = f"HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\nEXT:\r\nLOCATION: {loc}\r\nSERVER: Linux/3.10 UPnP/1.0 Bonjour/1.0\r\nST: {st}\r\nUSN: {usn}\r\n\r\n"
                    sock.sendto(resp.encode(), addr)
        except socket.timeout:
            pass
        except Exception:
            pass

def write_dlna_state():
    try:
        safe_title = cur_title.replace("\n", " ").replace("\r", " ").strip() or "DLNA 音乐投屏"
        with open("/run/bonjour_dlna.txt", "w", encoding="utf-8") as f:
            f.write(f"vol={cur_vol}\nstate={cur_state}\npos={cur_pos}\ndur={cur_dur}\ntitle={safe_title}\n")
    except Exception:
        pass

def set_volume(new_vol):
    global cur_vol
    cur_vol = max(0, min(100, int(new_vol)))
    write_dlna_state()
    vol_event.set()

def vol_apply_worker():
    global last_applied_vol
    while True:
        vol_event.wait()
        vol_event.clear()
        v = cur_vol
        if v != last_applied_vol:
            last_applied_vol = v
            mpv_cmd(["set_property", "volume", v])
            subprocess.run(["amixer", "-q", "-c", "2", "sset", "PCM", f"{v}%"], check=False)

def dlna_monitor_worker():
    global cur_uri, cur_title, next_uri, next_title, cur_state, cur_pos, cur_dur
    while True:
        time.sleep(0.5)
        with lock:
            if mpv_proc and mpv_proc.poll() is None:
                p = mpv_cmd(["get_property", "time-pos"]).get("data", 0)
                d = mpv_cmd(["get_property", "duration"]).get("data", 0)
                try:
                    cur_pos = max(0, int(float(p)))
                except Exception:
                    pass
                try:
                    cur_dur = max(0, int(float(d)))
                except Exception:
                    pass
                write_dlna_state()
            elif cur_state != "STOPPED":
                if next_uri:
                    cur_uri = next_uri
                    cur_title = next_title or "DLNA 音乐投屏"
                    next_uri = ""
                    next_title = ""
                    start_play(cur_uri)
                    notify_subscribers()
                else:
                    cur_state = "STOPPED"
                    cur_pos = 0
                    cur_dur = 0
                    write_dlna_state()
                    notify_subscribers()

def udp_dlna_worker():
    global cur_state
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    while True:
        try:
            sock.bind(("127.0.0.1", 19998))
            break
        except OSError:
            time.sleep(1)
    while True:
        data, _ = sock.recvfrom(128)
        cmd = data.decode("utf-8", errors="ignore").strip()
        with lock:
            if cmd.startswith("SET_VOL:"):
                try:
                    set_volume(int(cmd.split(":", 1)[1]))
                except Exception:
                    pass
            elif cmd == "VOL_UP":
                set_volume(cur_vol + 5)
            elif cmd == "VOL_DOWN":
                set_volume(cur_vol - 5)
            elif cmd == "PLAY_PAUSE":
                if cur_state == "PLAYING" and mpv_proc and mpv_proc.poll() is None:
                    mpv_cmd(["set_property", "pause", True])
                    cur_state = "PAUSED_PLAYBACK"
                elif cur_state == "PAUSED_PLAYBACK" and mpv_proc and mpv_proc.poll() is None:
                    mpv_cmd(["set_property", "pause", False])
                    cur_state = "PLAYING"
                elif cur_uri:
                    start_play(cur_uri)
                write_dlna_state()
                notify_subscribers()

if __name__ == "__main__":
    write_dlna_state()
    threading.Thread(target=ssdp_worker, daemon=True).start()
    threading.Thread(target=vol_apply_worker, daemon=True).start()
    threading.Thread(target=dlna_monitor_worker, daemon=True).start()
    threading.Thread(target=udp_dlna_worker, daemon=True).start()
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
