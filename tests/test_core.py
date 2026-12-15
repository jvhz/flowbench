"""flowbench core tests. Made-up data only; no network, no browser. Run: python3 tests/test_core.py"""
import json, os, random, subprocess, sys, tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
cfgfile = tmp / "config.json"
cfgfile.write_text(json.dumps({"profile_dir": str(tmp / "prof"), "credit_log": str(tmp / "logs/flow-credits.log"),
                                "state_dir": str(tmp / "state"), "port": 9333}))
os.environ["FLOWBENCH_CONFIG"] = str(cfgfile)
sys.path.insert(0, str(ROOT))
fails = []
def ok(cond, what):
    if not cond:
        fails.append(what)

import flowbench.core as F
# 1 chrome args
a = F.chrome_args(tmp / "prof", 9333, "https://example.test/")
ok(a[0] == F.CHROME, "chrome path first")
ok(f"--user-data-dir={tmp/'prof'}" in a, "profile flag")
ok("--remote-debugging-port=9333" in a and "--remote-debugging-address=127.0.0.1" in a, "port bound to localhost")
ok(a[-1] == "https://example.test/", "url last")
for bad in ("--headless", "--user-agent", "--disable-blink-features", "--exclude-switches", "--disable-web-security", "--remote-allow-origins=*"):
    ok(not any(x.startswith(bad) for x in a), f"no {bad}")
ok(F.default_profile() == tmp / "prof", "profile from config")
ok(F.PORT == 9333, "port 9333")

# 2-4 names and saving
ok(F.slug("A Red Kite, over the HILLS!!") == "a-red-kite-over-the-hills", "slug basic")
ok(F.slug("???") == "untitled", "slug empty")
s = F.slug("x" * 30 + " " + "y" * 30)
ok(len(s) <= 40 and not s.endswith("-"), "slug cut")
out = tmp / "job"
p1 = F.save_result(out, "demo", "Paper boat", b"\x89PNG1", "png", {"model": "m1", "credits": 2})
p2 = F.save_result(out, "demo", "Paper boat", b"\x89PNG2", "png", {"model": "m1"})
ok(p1.name == "demo_paper-boat_01.png" and p2.name == "demo_paper-boat_02.png", "numbering")
ok(p1.read_bytes() == b"\x89PNG1", "bytes kept (no overwrite)")
m = json.loads(p1.with_suffix(".json").read_text())
ok(m.get("prompt") == "Paper boat" and m.get("model") == "m1" and m.get("file") == p1.name and m.get("job") == "demo" and "saved" in m, "sidecar json")
ok(F.out_path(out, "demo", "Paper boat", "png").name == "demo_paper-boat_03.png", "next free")

# 5-6 credits and cap
log = tmp / "c.log"
F.log_credits("demo", 4, "four\tpics\n", log=log, now=datetime(2026, 1, 2, 10, 0, 0))
F.log_credits("demo", 3, "more", log=log, now=datetime(2026, 1, 2, 11, 0, 0))
F.log_credits("demo", 9, "other day", log=log, now=datetime(2026, 1, 3, 9, 0, 0))
with open(log, "a") as fh:
    fh.write("garbage line\n2026-01-02T12:00:00\tx\tnotanumber\ty\n")
ok(len(log.read_text().splitlines()) == 5, "one line per entry, tabs/newlines cleaned")
ok(F.credits_on("2026-01-02", log=log) == 7, "sum per day")
ok(F.credits_on("2026-01-02", log=tmp / "none.log") == 0, "missing log")
cfg = tmp / "cfg.json"
ok(F.daily_cap(cfg) == 100, "default cap (missing file)")
cfg.write_text(json.dumps({"daily_cap": 10}))
ok(F.daily_cap(cfg) == 10, "cap from config")
ok(F.cap_allows(3, "2026-01-02", log=log, config=cfg) == (True, 7, 10), "cap allows")
ok(F.cap_allows(4, "2026-01-02", log=log, config=cfg) == (False, 7, 10), "cap stops")
cfg.write_text("{bad")
ok(F.daily_cap(cfg) == 100, "bad json cap")
F.log_credits("demo", 1, "default log")
ok((tmp / "logs/flow-credits.log").exists(), "default log from config")

# 7-9 page reading
C = F.classify_page
ok(C("https://www.google.com/sorry/index", "") == "captcha", "sorry url")
ok(C("https://labs.google/x", "Please tick: I'm not a robot") == "captcha", "robot")
ok(C("https://labs.google/x", "Our systems have detected unusual traffic") == "unusual", "unusual")
ok(C("https://accounts.google.com/v3/signin", "Email") == "signin", "signin host")
ok(C("https://labs.google/x", "Sign in\nto continue to Flow") == "signin", "signin text")
ok(C("https://accounts.google.com/x", "Verify it’s you") == "verify", "verify before signin")
ok(C("https://labs.google/x", "This prompt violates our policies") == "policy", "policy")
ok(C("https://labs.google/x", "Privacy Policy · Terms") == "ok", "privacy policy is fine")
ok(C("https://labs.google/x", "New project\nCreate") == "ok", "ok page")
ok(C("https://flow.google.com/about", "Questions?\nThis site is protected by reCAPTCHA. The Google Privacy Policy and Terms of Service apply.") == "ok", "recaptcha footer is fine")
ok(F.signed_in("https://flow.google.com/about", "Create with Google Flow") is False, "landing page means signed out")
ok(F.STOP_KINDS == {"signin", "verify", "captcha", "unusual", "policy"}, "stop kinds")
ok(F.signed_in("https://labs.google/x", "Flow\n  Sign in  \nAbout") is False, "sign in button means out")
ok(F.signed_in("https://labs.google/x", "Flow\nNew project") is True, "signed in")
ok(F.parse_credits("You have 1,250 credits left") == 1250, "credits 1")
ok(F.parse_credits("AI Credits: 980") == 980, "credits 2")
ok(F.parse_credits("120 AI credits") is None, "AI credits pool is not Flow credits")
ok(F.parse_credits("x | 1,050 Google Flow credits | Resets Dec 25 | 2,490 AI credits | Used when") == 1050, "flow credits from account menu")
ok(F.parse_ai_credits("1,050 Google Flow credits | 2,490 AI credits") == 2490, "AI pool read on its own")
ok(F.parse_credits("nothing here") is None, "no credits")

# 10-11 batch and pace
b = F.parse_batch("# note\n\nratio=16:9 count=9 | a red kite over hills\nplain prompt here\ncount=0 foo=1 | tiny\n")
ok([x["prompt"] for x in b] == ["a red kite over hills", "plain prompt here", "tiny"], "batch prompts")
ok(b[0]["ratio"] == "16:9" and b[0]["count"] == 4 and b[1]["ratio"] is None and b[1]["count"] is None and b[2]["count"] == 1, "batch options")
r = random.Random(1)
ok(all(8.0 <= F.human_pause(r) <= 20.0 for _ in range(200)), "pace")

# 12 websocket framing and host guard
for n in (5, 200, 70000):
    fr = F.ws_frame(b"a" * n)
    ok(fr[0] == 0x81 and fr[1] & 0x80, f"masked text frame {n}")
srv = bytes([0x81, 5]) + b"hello"
ok(F.ws_unframe(srv + b"xx") == (1, b"hello", 7), "unframe small")
big = bytes([0x81, 126]) + (300).to_bytes(2, "big") + b"b" * 300
ok(F.ws_unframe(big) == (1, b"b" * 300, 304), "unframe 16-bit")
ok(F.ws_unframe(big[:50]) is None, "unframe incomplete")
try:
    F.Tab("ws://example.com:9333/devtools/page/1"); ok(False, "remote host refused")
except ValueError:
    pass
except Exception as e:
    ok(False, f"remote host should be ValueError, got {e!r}")
ok(F.list_tabs(port=1) == [] and F.window_up(port=1) is False and F.flow_tab(port=1) is None, "nothing listening")

# second-check faults (Codex), reproduced and fixed
try:
    F.out_path(out, "demo", "x", "json"); ok(False, "json ext refused")
except ValueError:
    pass
ok(F.out_path(out, "/tmp/J1", "sky", "png").parent == out, "job name cannot escape folder")
try:
    F.log_credits("demo", -100, "refund", log=log); ok(False, "negative refused")
except ValueError:
    pass
F.log_credits("J\u20281", 5, "make", log=log, now=datetime(2026, 1, 4, 9, 0, 0))
ok(F.credits_on("2026-01-04", log=log) == 5, "unicode line break kept in one record")
ok(C("https://labs.google/fx", "Complete the CAPTCHA to continue") == "captcha", "plain captcha")
ok(F.signed_in("https://accounts.google.com/challenge", "Verify it’s you") is False, "verify is not signed in")
ok(F.parse_credits("Costs 20 credits\nCredits: 950") == 950, "balance label wins")

# no stealth switches, only the keep-drawing ones
a = F.chrome_args(tmp / "prof", 9333, "https://example.test/")
ok("--disable-backgrounding-occluded-windows" in a, "keeps drawing when covered")
# command line
cmd = ROOT / "bin/flowbench"
r1 = subprocess.run([sys.executable, str(cmd)], capture_output=True, text=True)
ok(r1.returncode == 2 and "flowbench make" in r1.stdout, "usage")
r2 = subprocess.run([sys.executable, str(cmd), "credits"], capture_output=True, text=True)
ok(r2.returncode == 0 and "Used today: 1 of 100" in r2.stdout, "credits command reads the config's log")
r3 = subprocess.run([sys.executable, str(cmd), "layers", str(tmp / "missing.png")], capture_output=True, text=True)
ok(r3.returncode == 2, "missing picture refused before touching Flow")
import flowbench.cli as CLI
ok("never tries to get past" in CLI.stop_note("captcha"), "stop note says it will not get past checks")
ok("AI credits" in CLI.stop_note("ai-credits-used"), "stop note for the AI pool")
# batch lines carry model, size and reference pictures
items = F.parse_batch("count=2 model=nb3 size=1k ref=a.png,b.png | a red kite\nplain line\n")
ok(items[0]["ref"] == ["a.png", "b.png"] and items[0]["model"] == "nb3" and items[0]["size"] == "1k", "batch options with refs")
ok(items[1]["ref"] == [] and items[1]["model"] is None and items[1]["prompt"] == "plain line", "batch line without options")
r4 = subprocess.run([sys.executable, str(cmd), "make", "x", "--ref", str(tmp / "nope.png")], capture_output=True, text=True)
ok(r4.returncode == 2, "missing reference refused before touching Flow")

print("PASS" if not fails else "FAIL:\n- " + "\n- ".join(fails))
sys.exit(1 if fails else 0)

