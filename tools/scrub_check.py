#!/usr/bin/env python3
"""Run before every push. Fails if anything private could be in the repo.

Checks every file git would publish for: email addresses, phone numbers, Google cookie or token
values, home-folder paths, pictures or browser-profile files, and any extra words listed in the file
named by FLOWBENCH_SCRUB_EXTRA (one word or phrase a line, kept OUTSIDE the repo: names, places, clients).
"""
import os, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    "email address": re.compile(r"[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "phone number": re.compile(r"(?<![\w.])\+?\d[\d \-]{8,}\d(?![\w.])"),
    "google cookie value": re.compile(r"\b(SAPISID|APISID|HSID|SSID|SID|LSID|OSID|SIDCC|__Secure-[\w-]+)\s*[=:]\s*\S{8,}"),
    "oauth token": re.compile(r"\bya29\.[\w-]{20,}|\b1//[\w-]{20,}|AIza[\w-]{30,}"),
    "flow media id": re.compile(r"AEOJRH[\w-]{20,}"),
    "home folder path": re.compile(r"/Users/[a-z]|/home/[a-z]|/Volumes/[a-z]|/private/(var|tmp)|[A-Z]:\\Users\\", re.I),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
ALLOWED_EMAIL = {"noreply@github.com"}
BLOCK_SUFFIX = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".mp4", ".mov", ".sqlite", ".db", ".ldb", ".log",
                ".har", ".heic", ".bmp", ".tif", ".tiff", ".pdf", ".psd", ".ai", ".zip", ".tar", ".json"}
ALLOWED_JSON = {"config.example.json"}
BLOCK_NAMES = {"Cookies", "Login Data", "Local State", "Preferences", "Secure Preferences", "Web Data", "History",
               "Network", "Bookmarks", "Current Session", "Last Session"}


def files():
    r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if p.is_file() and ".git/" not in p.as_posix()]
    return [l for l in r.stdout.splitlines() if l]


def extra_words():
    f = os.environ.get("FLOWBENCH_SCRUB_EXTRA")
    if not f:
        if "--no-extra" in sys.argv:
            return []
        print("SCRUB FAILED: set FLOWBENCH_SCRUB_EXTRA to your private word list (names, places, clients), "
              "or pass --no-extra if you truly have none.")
        sys.exit(1)
    if not Path(f).exists():
        print("SCRUB FAILED: the private word list named in FLOWBENCH_SCRUB_EXTRA does not exist.")
        sys.exit(1)
    return [w.strip() for w in Path(f).read_text().splitlines() if w.strip() and not w.startswith("#")]


def main():
    bad, words = [], extra_words()
    for rel in files():
        p = ROOT / rel
        if not p.exists():
            continue
        low_rel = rel.lower()
        if any(re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", low_rel) for w in words):
            bad.append("a file name or folder holds a private word")
            continue
        if (p.suffix.lower() in BLOCK_SUFFIX and p.name not in ALLOWED_JSON) or p.name.endswith("-journal"):
            bad.append(f"{rel}: picture/log/database files are not allowed")
            continue
        if p.name in BLOCK_NAMES:
            bad.append(f"{rel}: looks like a browser profile file")
            continue
        if p.stat().st_size > 2_000_000:
            bad.append(f"{rel}: larger than 2 MB")
            continue
        try:
            text = p.read_text(errors="strict")
        except (UnicodeDecodeError, OSError):
            bad.append(f"{rel}: not a text file")
            continue
        for name, rx in PATTERNS.items():
            for m in rx.finditer(text):
                if name == "email address" and m.group(0) in ALLOWED_EMAIL:
                    continue
                if name == "phone number" and (re.fullmatch(r"\d{4}-\d{2}-\d{2}", m.group(0).strip())
                                               or len(re.sub(r"\D", "", m.group(0))) < 9):
                    continue
                bad.append(f"{rel}: {name}")
                break
        low = text.lower()
        for w in words:
            if re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", low):
                bad.append(f"{rel}: a private word from the extra list")  # the word itself is not printed
                break
    # commit authors must be no-reply
    r = subprocess.run(["git", "log", "--all", "--format=%ae%n%ce"], cwd=ROOT, capture_output=True, text=True)
    has_commits = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, capture_output=True).returncode == 0
    if has_commits and r.returncode != 0:
        bad.append("could not read the commit history")
    for e in set(r.stdout.split()):
        if not e.endswith("@users.noreply.github.com") and e != "noreply@github.com":
            bad.append("a commit uses an email that is not a GitHub no-reply address")
            break
    if words:
        msgs = subprocess.run(["git", "log", "--all", "--format=%an %s %b"], cwd=ROOT, capture_output=True, text=True).stdout.lower()
        if any(re.search(r"(?<![a-z0-9])" + re.escape(w.lower()) + r"(?![a-z0-9])", msgs) for w in words):
            bad.append("a commit message or author name holds a private word")
    if bad:
        print("SCRUB FAILED:\n- " + "\n- ".join(sorted(set(bad))))
        return 1
    print(f"SCRUB PASSED ({len(files())} files, {len(words)} private words checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
