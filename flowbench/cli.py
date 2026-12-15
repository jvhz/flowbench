"""flowbench command line. Run `flowbench` with no words for the list."""
import json, os, shlex, subprocess, sys, time
from datetime import date, datetime
from pathlib import Path

from . import core as C
from . import page as P

USAGE = """flowbench open                         open the separate Chrome window on Flow (sign in there yourself)
flowbench status                       window up? signed in? credits left?
flowbench credits                      credits used today against your daily cap
flowbench make "<prompt>" --job NAME [--count 1-4] [--ratio 16:9] [--model nb3|nb2.1|nb2lite] [--size 1k|2k] [--ref a.png[,b.png]] [--out folder]
flowbench batch <prompts.txt> --job NAME [--out folder]     one prompt a line; options before a |:  count=2 ratio=1:1 model=nb3 size=1k ref=a.png,b.png | a paper boat
flowbench layers <image> --job NAME [--out folder]          split a picture into see-through layers (Flow's Image Extract)
flowbench svg <image> --job NAME [--out folder]             turn a flat graphic into an SVG (Flow's SVG Editor)
flowbench upscale <image> --job NAME                        says whether your plan offers 4K/8K downloads
flowbench selfcheck                    which steps still work on Flow's page today (spends nothing)"""


class BadInput(Exception):
    pass


def opt(args, name, default=None):
    if name in args:
        i = args.index(name)
        if i + 1 >= len(args) or args[i + 1].startswith("--"):
            raise BadInput(f"{name} needs a value")
        v = args[i + 1]
        del args[i:i + 2]
        return v
    return default


def notify(msg):
    print(msg)
    cmd = C.config().get("notify_cmd")
    if cmd:
        try:
            subprocess.run(cmd.replace("{msg}", shlex.quote(msg)), shell=True, timeout=60)
        except Exception as e:
            print(f"(could not send the notice: {e})")


def stop_note(kind):
    words = {"signin": "Flow is asking to sign in", "verify": "Google wants to verify it's you",
             "captcha": "Google is showing a robot check", "unusual": "Google says it sees unusual traffic",
             "policy": "Flow showed a policy page", "out-of-flow-credits": "Flow credits are used up",
             "ai-credits-used": "Flow started using the separate AI credits pool",
             "credits-unreadable": "the tool could not read your credits, so it will not send anything"}.get(kind, kind)
    return (f"flowbench stopped: {words}.\n- Nothing more was sent to Flow.\n"
            "- Please look at the Flow window yourself; the tool never tries to get past these pages.")


def out_dir(args, job):
    o = opt(args, "--out")
    return Path(os.path.expanduser(o)) if o else C.cpath("out_dir") / job


def cmd_open(args):
    profile = Path(os.path.expanduser(opt(args, "--profile") or str(C.default_profile())))
    if C.window_up():
        print("Window already open.")
        return 0
    profile.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(C.chrome_args(profile, C.PORT, C.FLOW_URL), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(50):
        if C.window_up():
            print("Window open. If Flow asks, sign in to Google there yourself.")
            return 0
        time.sleep(0.5)
    print("Window did not start.")
    return 1


def cmd_credits():
    print(f"Used today: {C.credits_on(date.today().isoformat())} of {C.daily_cap()}")
    return 0


def cmd_status():
    if not C.window_up():
        print("Window: down (run: flowbench open)")
        return 1
    print("Window: up")
    t = C.flow_tab()
    print(f"Flow tab: {'yes' if t else 'no'}")
    if not t:
        return 1
    tab = C.Tab(t["webSocketDebuggerUrl"])
    try:
        url = tab.eval("location.href") or ""
        if url.rstrip("/").endswith("/about"):  # Flow's welcome page shows first after a restart; look again
            P.goto(tab, "https://flow.google.com/", settle=5)
            url = tab.eval("location.href") or ""
        text = P.page_text(tab)
        kind = C.classify_page(url, text)
        signed = C.signed_in(url, text)
        print(f"Signed in: {'yes' if signed else 'no'}")
        print(f"Page: {kind}")
        flow = ai = None
        if signed and kind == "ok":
            flow, ai = P.read_credits(tab)
        print(f"Flow credits left: {flow if flow is not None else 'not shown'}")
        if ai is not None:
            print(f"Separate AI credits (used when Flow credits run out): {ai}")
    finally:
        tab.close()
    return cmd_credits()


def guard(want=0):
    ok, used, cap = C.cap_allows(want, date.today().isoformat())
    if not ok or used >= cap:
        notify(f"flowbench stopped: the daily cap is reached ({used} of {cap} credits today).\n- Raise daily_cap in the config to go on.")
        return False
    return True


def run_make(prompt, job, out, count, ratio, model, size, ref):
    paths, took, used, left = P.make(prompt, job, out, count=count, ratio=ratio, model=model, size=size, ref=ref)
    for p in paths:
        print(f"  saved {p}")
    print(f"  {len(paths)} image(s) in {took} s; credits used {used}; Flow credits left {left}")
    return paths


def cmd_make(args):
    job = opt(args, "--job") or "flow"
    out = out_dir(args, job)
    try:
        count = max(1, min(4, int(opt(args, "--count", "4"))))
    except ValueError:
        raise BadInput("--count must be a number from 1 to 4")
    ratio, model, size, ref = opt(args, "--ratio"), opt(args, "--model"), opt(args, "--size"), opt(args, "--ref")
    ref = [r for r in (ref or "").split(",") if r]
    for r in ref:
        if not Path(r).is_file():
            raise BadInput(f"no reference picture at {r}")
    if not args:
        print('Say what to make: flowbench make "<prompt>" --job NAME')
        return 2
    if not guard():
        return 3
    run_make(" ".join(args), job, out, count, ratio, model, size, ref)
    return 0


def cmd_batch(args):
    job = opt(args, "--job") or "flow"
    out = out_dir(args, job)
    if not args:
        print("Give the prompts file.")
        return 2
    if not Path(args[0]).is_file():
        raise BadInput(f"no prompts file at {args[0]}")
    items = C.parse_batch(Path(args[0]).read_text())
    print(f"{len(items)} prompt(s), one at a time.")
    t0 = time.time()
    for n, it in enumerate(items, 1):
        if not guard():
            return 3
        print(f"[{n}/{len(items)}] {it['prompt'][:70]}")
        refs = [r if Path(r).is_absolute() else str(Path(args[0]).resolve().parent / r) for r in it["ref"]]
        run_make(it["prompt"], job, out, it["count"] or 1, it["ratio"], it["model"], it["size"], refs)
        if n < len(items):
            pause = C.human_pause()
            print(f"  pause {pause:.0f} s")
            time.sleep(pause)
    print(f"Batch done in {round(time.time() - t0)} s.")
    return 0


def cmd_layers(args):
    job = opt(args, "--job") or "flow"
    out = out_dir(args, job)
    if not args or not Path(args[0]).exists():
        print("Give a picture file that exists.")
        return 2
    if not guard():
        return 3
    paths, took, used = P.layers(args[0], job, out)
    for p in paths:
        print(f"  saved {p}")
    print(f"  {len(paths)} file(s) in {took} s; credits used {used}")
    return 0


def cmd_svg(args):
    job = opt(args, "--job") or "flow"
    out = out_dir(args, job)
    if not args or not Path(args[0]).exists():
        print("Give a picture file that exists.")
        return 2
    if not guard():
        return 3
    paths, took, used = P.svg(args[0], job, out)
    for p in paths:
        print(f"  saved {p}")
    print(f"  {len(paths)} file(s) in {took} s; credits used {used}")
    return 0


def cmd_upscale(args):
    job = opt(args, "--job") or "flow"
    print(P.upscale_offer(job))
    return 0


def cmd_selfcheck():
    for name, ok, note in P.selfcheck():
        print(f"{'OK  ' if ok else 'FAIL'} {name}{(': ' + note) if note else ''}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(USAGE)
        return 2
    c, rest = argv[0], argv[1:]
    try:
        fn = {"open": lambda: cmd_open(rest), "status": cmd_status, "credits": cmd_credits,
              "make": lambda: cmd_make(rest), "batch": lambda: cmd_batch(rest), "layers": lambda: cmd_layers(rest),
              "svg": lambda: cmd_svg(rest), "upscale": lambda: cmd_upscale(rest), "selfcheck": cmd_selfcheck}.get(c)
        if not fn:
            print(USAGE)
            return 2
        return fn()
    except P.Stopped as e:
        notify(stop_note(str(e)))
        return 4
    except BadInput as e:
        print(f"{e}.")
        return 2
    except P.Broken as e:
        print(f"Could not finish: {e}. Run `flowbench selfcheck` to see which step changed.")
        return 5


if __name__ == "__main__":
    sys.exit(main())
