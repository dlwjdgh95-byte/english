"""Simli 실사 얼굴: 로컬 서버 (표준 라이브러리만 사용)
- 127.0.0.1:8765 에서 index.html 제공
- POST /token : Simli 세션 토큰 발급을 중계 (API 키는 브라우저로 내려가지 않음)
- GET /usage  : 이번 달 Simli 사용 초
- POST /listen, /heartbeat : '입과 소리 맞추기' 모드에서 CABLE Output의 '이 장치로 듣기'를 끄고 켬
  (NirSoft svcl.exe를 이 폴더에 두면 동작. 페이지 신호가 6초 끊기거나 서버가 꺼지면 다시 켬)
- 서버가 켜진 동안만 Claude 앱 소리를 가상 케이블로 보내고, 꺼질 때 Windows 기본 장치로 되돌림
- 페이지가 열려 있으면 2초마다 /heartbeat. 신호가 한 번 온 뒤 15초 끊기면 서버가 스스로 꺼짐
API 키: 같은 폴더의 simli_key.txt 한 줄, 또는 환경변수 SIMLI_API_KEY
"""
import atexit, json, os, re, subprocess, sys, threading, time, datetime, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HOST, PORT = "127.0.0.1", 8765
HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.simli.ai"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{h}" for h in ALLOWED_HOSTS}
LISTEN_DEVICE = os.environ.get("SIMLI_LISTEN_DEVICE", "CABLE Output")
CABLE_RENDER = os.environ.get("SIMLI_CABLE_RENDER", "{0.0.0.00000000}.{63d36f6a-7b46-439d-bd27-39b7849bafa8}")  # CABLE Input
APP = os.environ.get("SIMLI_APP", "claude.exe")
HB_TIMEOUT = 6.0
PAGE_TIMEOUT = 15.0

# '이 장치로 듣기' 상태: 페이지가 끈 동안만 listen_off=True. seen: 마지막 페이지 신호(0이면 아직 없음)
LS = {"off": False, "hb": 0.0, "seen": 0.0}
LOCK = threading.Lock()


def svcl_path():
    for p in (os.path.join(HERE, "svcl.exe"), os.path.join(HERE, "svcl", "svcl.exe")):
        if os.path.exists(p):
            return p
    return ""


def svcl(*args):
    """고정된 명령만 실행. 성공하면 True"""
    exe = svcl_path()
    if not exe:
        return False
    try:
        r = subprocess.run([exe, *args], timeout=10, capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return False


def set_listen(on):
    return svcl("/SetListenToThisDevice", LISTEN_DEVICE, "1" if on else "0")


def route_claude(to_cable):
    """Claude 앱 소리: True면 가상 케이블, False면 Windows 기본 장치"""
    return svcl("/SetAppDefault", CABLE_RENDER if to_cable else "DefaultRenderDevice", "all", APP)


def cleanup(why="서버 종료"):
    restore_listen(why)
    ok = route_claude(False)
    sys.stderr.write("%s Claude 소리 기본 장치로 (%s) %s\n" % (time.strftime("%H:%M:%S"), why, "OK" if ok else "실패"))


def restore_listen(why=""):
    with LOCK:
        was_off = LS["off"]
        LS["off"] = False
    if svcl_path():
        ok = set_listen(True)
        if was_off or why:
            sys.stderr.write("%s 이 장치로 듣기 켬 (%s) %s\n" % (time.strftime("%H:%M:%S"), why or "복구", "OK" if ok else "실패"))


def watchdog():
    while True:
        time.sleep(1)
        with LOCK:
            stale = LS["off"] and time.monotonic() - LS["hb"] > HB_TIMEOUT
            gone = LS["seen"] and time.monotonic() - LS["seen"] > PAGE_TIMEOUT
        if stale:
            restore_listen("페이지 신호 끊김")
        if gone:  # 얼굴 창이 닫힘: serve_forever를 멈추면 finally에서 cleanup
            sys.stderr.write("%s 얼굴 창 신호 %d초 없음: 서버 끔\n" % (time.strftime("%H:%M:%S"), PAGE_TIMEOUT))
            srv.shutdown()
            return


def api_key():
    k = os.environ.get("SIMLI_API_KEY", "").strip()
    if k:
        return k
    p = os.path.join(HERE, "simli_key.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig") as f:
            return f.read().strip()
    return ""


def call(method, path, body=None):
    key = api_key()
    if not key:
        return 400, {"error": "no_key", "message": "simli_key.txt에 API 키가 없어요."}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"x-simli-api-key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}")
        except Exception:
            detail = {}
        return e.code, {"error": "simli_http", "status": e.code, "detail": detail}
    except Exception as e:
        return 502, {"error": "network", "message": str(e)[:200]}


def month_usage():
    now = datetime.datetime.now()
    start = int(datetime.datetime(now.year, now.month, 1).timestamp())
    st, js = call("GET", f"/history/sessions?startTime={start}")
    if st != 200:
        return st, js
    total = 0.0
    for s in js.get("sessions", []) or []:
        billed = (s.get("estimatedCost") or {}).get("simliBilledSeconds")
        total += float(billed if billed is not None else s.get("sessionTotalTime") or 0)
    return 200, {"seconds": round(total), "sessions": len(js.get("sessions", []) or [])}


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):  # 키가 로그에 남지 않도록 경로만
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), self.path.split("?")[0]))

    def _ok_host(self):
        if self.headers.get("Host", "") not in ALLOWED_HOSTS:
            self.send_error(403)
            return False
        return True

    def _json(self, st, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(st)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._ok_host():
            return
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                b = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif self.path == "/usage":
            self._json(*month_usage())
        elif self.path == "/status":
            self._json(200, {"key": bool(api_key()), "svcl": bool(svcl_path())})
        else:
            self.send_error(404)

    def do_POST(self):
        if not self._ok_host():
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:
            return self.send_error(403)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
        except Exception:
            return self._json(400, {"error": "bad_json"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "bad_json"})
        if self.path == "/heartbeat":
            with LOCK:
                LS["seen"] = time.monotonic()
                if LS["off"]:
                    LS["hb"] = time.monotonic()
                return self._json(200, {"listen_off": LS["off"]})
        if self.path == "/listen":
            on = bool(body.get("on"))
            if not svcl_path():
                return self._json(501, {"error": "no_svcl"})
            if on:
                restore_listen()
                return self._json(200, {"listen_off": False})
            with LOCK:
                LS["off"] = True
                LS["hb"] = time.monotonic()
            if set_listen(False):
                return self._json(200, {"listen_off": True})
            restore_listen("끄기 실패")
            return self._json(500, {"error": "svcl_failed"})
        if self.path == "/quit":
            cleanup("끄기")
            self._json(200, {"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if self.path != "/token":
            return self.send_error(404)
        face = str(body.get("faceId", ""))
        if not UUID.match(face):
            return self._json(400, {"error": "bad_face"})
        st, js = call("POST", "/compose/token", {
            "faceId": face, "handleSilence": False,
            "maxSessionLength": 600, "maxIdleTime": 60,
            "audioInputFormat": "pcm16", "apiVersion": "v2"})
        if st == 200 and "session_token" in js:
            return self._json(200, {"session_token": js["session_token"]})
        self._json(st if st >= 400 else 502, js)


def _console_close_guard():
    """콘솔 창 X로 닫을 때도 듣기를 다시 켜도록 (Windows)"""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

    def handler(_evt):
        cleanup()
        return False
    _console_close_guard.h = HANDLER(handler)  # 참조 유지
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_close_guard.h, True)


if __name__ == "__main__":
    # 먼저 포트를 잡음. 이미 켜진 서버가 있으면 여기서 오류로 끝나고 소리 설정은 건드리지 않음
    # (Windows에서 SO_REUSEADDR를 켜면 같은 포트에 서버가 여러 개 뜰 수 있어 끔)
    ThreadingHTTPServer.allow_reuse_address = False
    srv = ThreadingHTTPServer((HOST, PORT), H)
    print(f"Simli 실사 얼굴 서버: http://{HOST}:{PORT}  (키 {'있음' if api_key() else '없음: simli_key.txt를 만들어 주세요'})")
    print("입과 소리 맞추기: " + ("svcl.exe 있음" if svcl_path() else "svcl.exe 없음 (이 폴더에 두면 켤 수 있어요)"))
    restore_listen("서버 시작")
    print("Claude 소리 → 가상 케이블: " + ("OK" if route_claude(True) else "실패"))
    atexit.register(cleanup)
    _console_close_guard()
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cleanup()
