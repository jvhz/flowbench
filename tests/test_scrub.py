"""The scrub check must catch private things. Made-up data only, in a throwaway copy."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
fails = []
def run(repo, extra):
    env = dict(os.environ, FLOWBENCH_SCRUB_EXTRA=str(extra))
    return subprocess.run([sys.executable, "tools/scrub_check.py"], cwd=repo, env=env, capture_output=True, text=True)

def fresh():
    d = Path(tempfile.mkdtemp()) / "repo"
    shutil.copytree(ROOT, d, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    subprocess.run(["git", "init", "-q"], cwd=d)
    return d

extra = Path(tempfile.mkdtemp()) / "words.txt"
W1, W2 = "zor" + "blax studio", "quin" + "tessa"  # built here so this file itself stays clean
extra.write_text(f"# made-up private words\n{W1}\n{W2}\n")
d = fresh()
if run(d, extra).returncode != 0:
    fails.append("clean copy should pass")
cases = {
    "email": ("notes.md", "write to pat.example" + "@" + "example.org"),
    "phone": ("notes.md", "call +6" + "0 12-3" + "45 6789"),
    "home path": ("notes.md", "saved in /Use" + "rs/someone/x"),
    "private word": ("notes.md", "made for " + W2.title()),
    "cookie": ("notes.md", "SAPI" + "SID" + "=" + "abcdefghijklmnop"),
    "picture": ("shot.png", "not really a png"),
    "private word in a file name": (W1 + ".md", "hi"),
    "profile file": ("Cookies", "x"),
}
for what, (name, text) in cases.items():
    d = fresh()
    (d / name).write_text(text)
    if run(d, extra).returncode == 0:
        fails.append(f"missed: {what}")
d = fresh()
r = subprocess.run([sys.executable, "tools/scrub_check.py"], cwd=d, capture_output=True, text=True,
                   env={k: v for k, v in os.environ.items() if k != "FLOWBENCH_SCRUB_EXTRA"})
if r.returncode == 0:
    fails.append("no word list should fail")
print("PASS" if not fails else "FAIL:\n- " + "\n- ".join(fails))
sys.exit(1 if fails else 0)
