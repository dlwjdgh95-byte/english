"""Simli 실사 얼굴: 로컬 서버 (표준 라이브러리만 사용)
- 127.0.0.1:8765 에서 index.html 제공
- POST /token : Simli 세션 토큰 발급을 중계 (API 키는 브라우저로 내려가지 않음)
- GET /usage  : 이번 달 Simli 사용 초
API 키: 같은 폴더의 simli_key.txt 한 줄, 또는 환경변수 SIMLI_API_KEY
"""
import json, os, re, sys, time, datetime, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HOST, PORT = "127.0.0.1", 8765
HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.simli.ai"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}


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
            self._json(200, {"key": bool(api_key())})
        else:
            self.send_error(404)

    def do_POST(self):
        if not self._ok_host():
            return
        if self.path != "/token":
            return self.send_error(404)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
        except Exception:
            return self._json(400, {"error": "bad_json"})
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


if __name__ == "__main__":
    print(f"Simli 실사 얼굴 서버: http://{HOST}:{PORT}  (키 {'있음' if api_key() else '없음: simli_key.txt를 만들어 주세요'})")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
