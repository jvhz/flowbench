"""flowbench.core: names, saving, credit log, page reading and a tiny DevTools client.

Standard library only. Talks to a separate, normal Google Chrome window over
Chrome's own DevTools port on 127.0.0.1. No stealth tricks.
"""
import base64, json, os, time, random as _random, re, socket, struct, urllib.parse, urllib.request
from datetime import datetime
from pathlib import Path

STOP_KINDS = {"signin", "verify", "captcha", "unusual", "policy"}
HERE = Path(__file__).resolve().parent

DEFAULTS = {
    "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "port": 9333,
    "flow_url": "https://flow.google.com/",
    "profile_dir": "~/.flowbench/chrome-profile",
    "state_dir": "~/.flowbench",
    "credit_log": "~/.flowbench/logs/flow-credits.log",
    "out_dir": "./flowbench-out",
    "daily_cap": 100,
    "pace_min": 8.0,
    "pace_max": 20.0,
    "wait_max": 300,
    "notify_cmd": "",
    "default_ratio": "16:9",
    "default_model": "nb3",
    "min_flow_credits": 20,
}


def config_path():
    return Path(os.path.expanduser(os.environ.get("FLOWBENCH_CONFIG") or "~/.flowbench/config.json"))


def config():
    c = dict(DEFAULTS)
    try:
        c.update(json.loads(config_path().read_text()))
    except (OSError, ValueError):
        pass
    return c


def cpath(key):
    return Path(os.path.expanduser(str(config()[key])))


CHROME = config()["chrome"]
PORT = int(config()["port"])
FLOW_URL = config()["flow_url"]


def default_profile():
    return cpath("profile_dir")


def chrome_args(profile, port=PORT, url=FLOW_URL):
    return [CHROME, f"--user-data-dir={profile}", f"--remote-debugging-port={port}",
            "--remote-debugging-address=127.0.0.1", "--no-first-run",
            "--no-default-browser-check", "--window-size=1440,960",
            # keep drawing when the window is covered by others: Flow's pages wait on animation frames
            "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling", url]


# ---- names and saving ----
def slug(prompt):
    s = re.sub(r"[^a-z0-9]+", "-", str(prompt).lower()).strip("-")
    s = s[:40].rstrip("-")
    return s or "untitled"


def _safe_job(job):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(job)).strip("-.") or "job"


def out_path(folder, job, prompt, ext):
    if str(ext).lower() == "json":
        raise ValueError("json is kept for the note beside each result")
    folder, job = Path(folder), _safe_job(job)
    n = 1
    while True:
        p = folder / f"{job}_{slug(prompt)}_{n:02d}.{ext}"
        if not p.exists() and not p.with_suffix(".json").exists():
            return p
        n += 1


def save_result(folder, job, prompt, data_bytes, ext, meta):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    p = out_path(folder, job, prompt, ext)
    job = _safe_job(job)
    with open(p, "xb") as fh:  # never overwrite
        fh.write(data_bytes)
    info = dict(meta or {})
    info.update(prompt=prompt, job=job, file=p.name, saved=datetime.now().isoformat(timespec="seconds"))
    p.with_suffix(".json").write_text(json.dumps(info, indent=2, ensure_ascii=False))
    return p


# ---- credits ----
def _log(log):
    return Path(log) if log else cpath("credit_log")


def _clean(s):
    return re.sub(r"[\t\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+", " ", str(s)).strip()


def log_credits(job, credits, what, log=None, now=None):
    if int(credits) < 0:
        raise ValueError("credits used cannot be below 0")
    p = _log(log)
    p.parent.mkdir(parents=True, exist_ok=True)
    t = (now or datetime.now()).isoformat(timespec="seconds")
    with open(p, "a") as fh:
        fh.write(f"{t}\t{_clean(job)}\t{int(credits)}\t{_clean(what)}\n")


def credits_on(day, log=None):
    p = _log(log)
    if not p.exists():
        return 0
    total = 0
    for line in p.read_text(errors="replace").split("\n"):
        parts = line.split("\t")
        if len(parts) < 3 or not parts[0].startswith(day):
            continue
        try:
            total += max(0, int(parts[2]))
        except ValueError:
            pass
    return total


def daily_cap(config_file=None):
    try:
        v = (json.loads(Path(config_file).read_text()) if config_file else config()).get("daily_cap")
        return int(v) if v is not None else 100
    except (OSError, ValueError, TypeError, AttributeError):
        return 100


def cap_allows(want, day, log=None, config=None):
    used, cap = credits_on(day, log), daily_cap(config)
    return (used + want <= cap, used, cap)


# ---- reading the page ----
def classify_page(url, text):
    u, t = (url or "").lower(), (text or "").lower()
    t = t.replace("protected by recaptcha", "")  # Google's normal page footer, not a check
    host = urllib.parse.urlparse(u).hostname or ""
    has = lambda *ws: any(w in t for w in ws)
    if "/sorry/" in u or has("captcha", "i'm not a robot", "i’m not a robot"):
        return "captcha"
    if has("unusual traffic", "unusual activity", "automated queries", "too many requests"):
        return "unusual"
    if has("verify it's you", "verify it’s you", "2-step verification", "confirm it's you"):
        return "verify"
    if host == "accounts.google.com" or ("to continue to" in t and "sign in" in t) or has(
            "choose an account", "this browser or app may not be secure"):
        return "signin"
    if has("violates our", "against our policies", "content policy", "prohibited use policy"):
        return "policy"
    return "ok"


def signed_in(url, text):
    if classify_page(url, text) in {"signin", "verify", "captcha", "unusual"}:
        return False
    if (urllib.parse.urlparse(url or "").hostname or "") == "accounts.google.com":
        return False
    if urllib.parse.urlparse(url or "").path.rstrip("/").endswith("/about"):
        return False  # Flow's public landing page: shown when nobody is signed in
    return not any(l.strip().lower() == "sign in" for l in (text or "").splitlines())


def parse_credits(text):
    """Flow credits left. The account menu shows "1,050 Google Flow credits" and, separately,
    "2,490 AI credits" (a second pool used when Flow credits run out): never read that one as Flow's."""
    m = re.search(r"(\d[\d,]*)\s*Google Flow credits", text or "", re.I)
    if m:
        return int(m.group(1).replace(",", ""))
    text = re.sub(r"\d[\d,]*\s*AI credits[^\n]*", "", text or "", flags=re.I)
    m = re.search(r"credits\s*:\s*(\d[\d,]*)", text or "", re.I) or \
        re.search(r"(\d[\d,]*)\s*(?:ai\s+)?credits\s+(?:left|remaining|available)", text or "", re.I) or \
        re.search(r"(\d[\d,]*)\s*(?:ai\s+)?credits\b", text or "", re.I)
    return int(m.group(1).replace(",", "")) if m else None


def parse_batch(text):
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        ratio = count = model = size = None
        refs = []
        if "|" in line:
            opts, line = line.split("|", 1)
            for o in opts.split():
                k, _, v = o.partition("=")
                if k == "ratio" and v:
                    ratio = v
                elif k == "model" and v:
                    model = v
                elif k == "size" and v:
                    size = v
                elif k == "ref" and v:
                    refs += [x for x in v.split(",") if x]
                elif k == "count":
                    try:
                        count = max(1, min(4, int(v)))
                    except ValueError:
                        pass
            line = line.strip()
        if line:
            out.append({"prompt": line, "ratio": ratio, "count": count, "model": model, "size": size, "ref": refs})
    return out


def parse_ai_credits(text):
    m = re.search(r"(\d[\d,]*)\s*AI credits", text or "", re.I)
    return int(m.group(1).replace(",", "")) if m else None


def human_pause(rng=None):
    c = config()
    return (rng or _random).uniform(float(c["pace_min"]), float(c["pace_max"]))


# ---- tiny DevTools client ----
def ws_frame(payload_bytes, mask_key=b"\x00\x00\x00\x00"):
    n = len(payload_bytes)
    head = bytes([0x81])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload_bytes))
    return head + mask_key + masked


def ws_unframe(data):
    if len(data) < 2:
        return None
    op, n, i = data[0] & 0x0F, data[1] & 0x7F, 2
    if n == 126:
        if len(data) < 4:
            return None
        n, i = struct.unpack(">H", data[2:4])[0], 4
    elif n == 127:
        if len(data) < 10:
            return None
        n, i = struct.unpack(">Q", data[2:10])[0], 10
    if data[1] & 0x80:  # masked (should not come from a server)
        if len(data) < i + 4 + n:
            return None
        key, i = data[i:i + 4], i + 4
        return op, bytes(b ^ key[j % 4] for j, b in enumerate(data[i:i + n])), i + n
    if len(data) < i + n:
        return None
    return op, bytes(data[i:i + n]), i + n


class Tab:
    def __init__(self, ws_url):
        u = urllib.parse.urlparse(ws_url)
        if u.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("only a local Chrome port is allowed")
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\n"
                           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("DevTools closed the connection")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError("DevTools refused the connection")
        self.next_id = 0

    def _recv(self):
        parts = []
        while True:
            r = ws_unframe(self.buf)
            if r is None:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise RuntimeError("DevTools closed the connection")
                self.buf += chunk
                continue
            op, payload, used = r
            fin = bool(self.buf[0] & 0x80)
            self.buf = self.buf[used:]
            if op == 8:
                raise RuntimeError("DevTools closed the connection")
            if op == 9:
                self.sock.sendall(bytes([0x8A, 0x80 | len(payload)]) + b"\x00\x00\x00\x00" + payload)
                continue
            if op == 10:
                continue
            parts.append(payload)
            if fin:  # last frame of the message; continuation frames are joined
                return b"".join(parts)

    def call(self, method, params=None, timeout=30):
        self.next_id += 1
        mid = self.next_id
        self.sock.settimeout(timeout)
        msg = json.dumps({"id": mid, "method": method, "params": params or {}}).encode()
        self.sock.sendall(ws_frame(msg, os.urandom(4)))
        deadline = time.monotonic() + timeout
        while True:
            if time.monotonic() > deadline:
                raise TimeoutError(f"{method}: no reply in {timeout} s")
            reply = json.loads(self._recv())
            if reply.get("id") != mid:
                continue
            if "error" in reply:
                raise RuntimeError(f"{method}: {reply['error'].get('message')}")
            return reply.get("result", {})

    def eval(self, js):
        r = self.call("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in r:
            raise RuntimeError("page script failed: " + str(r["exceptionDetails"].get("text")))
        return r.get("result", {}).get("value")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3) as r:
        return json.loads(r.read())


def list_tabs(port=PORT):
    try:
        return [t for t in _get(port, "/json/list") if t.get("type") == "page"]
    except (OSError, ValueError):
        return []


def window_up(port=PORT):
    try:
        _get(port, "/json/version")
        return True
    except (OSError, ValueError):
        return False


def flow_tab(port=PORT):
    for t in list_tabs(port):
        host = urllib.parse.urlparse(t.get("url", "")).hostname or ""
        if host in ("labs.google", "flow.google.com"):
            return t
    return None
