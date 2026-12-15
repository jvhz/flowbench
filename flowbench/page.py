"""flowbench.page: drives Google Flow's own page in your separate Chrome window.

Controls are found by their visible label or aria-label, never by screen position.
Everything waits for the page; nothing types faster than a person would click.
"""
import json, os, re, shutil, subprocess, time, urllib.parse
from pathlib import Path

from . import core as C


class Stopped(Exception):
    """Google showed a sign-in, verification, robot check, unusual-activity or policy page."""


class Broken(Exception):
    """A control the tool needs was not found: Flow may have changed its page."""


# ---------------------------------------------------------------- tabs and frames
def targets():
    return C._get(C.PORT, "/json/list")


def main_tab():
    t = C.flow_tab()
    if not t:
        raise Broken("No Flow tab in the window. Run: flowbench open")
    return C.Tab(t["webSocketDebuggerUrl"])


def tool_frame():
    """Flow Tools run in their own frame on *.usercontent.goog (a separate DevTools target)."""
    best = None
    for t in targets():
        if t.get("type") == "iframe" and "usercontent.goog" in t.get("url", ""):
            tab = C.Tab(t["webSocketDebuggerUrl"])
            try:
                if tab.eval("document.title") == "Flow app":
                    best = tab
                    break
            except Exception:
                pass
            tab.close()
    return best


def _read_json(f):
    try:
        v = json.loads(Path(f).read_text())
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def preflight(tab):
    """Before anything is sent: Flow credits must be readable and above the safety floor, and the separate AI-credits
    pool must be readable, so a request can never spill over into it. Fails closed."""
    flow, ai = read_credits(tab)
    if flow is None or ai is None:
        raise Stopped("credits-unreadable")
    if flow <= int(C.config().get("min_flow_credits", 20)):
        raise Stopped("out-of-flow-credits")
    return flow, ai


def settle_credits(tab, job, flow0, ai0, what, project=None):
    """After a request (also after a failure): read credits again, log what was used, stop if the AI pool moved."""
    try:
        if project:
            goto(tab, project)
        flow1, ai1 = read_credits(tab)
    except Exception:
        flow1 = ai1 = None
    used = (flow0 - flow1) if (flow0 is not None and flow1 is not None) else 0
    C.log_credits(job, max(0, used), what + ("" if flow1 is not None else " (credits unreadable after)"))
    if ai1 is None or (ai0 is not None and ai1 < ai0):
        raise Stopped("ai-credits-used" if ai1 is not None else "credits-unreadable")
    return used, flow1


def browser():
    return C.Tab(C._get(C.PORT, "/json/version")["webSocketDebuggerUrl"])


# ---------------------------------------------------------------- reading and acting
def page_text(tab):
    return tab.eval("document.body ? document.body.innerText : ''") or ""


def check_stop(tab):
    url = tab.eval("location.href") or ""
    kind = C.classify_page(url, page_text(tab))
    if kind in C.STOP_KINDS:
        raise Stopped(kind)


_FIND = """((L, contains, sel) => {
  let best = null;
  for (const e of document.querySelectorAll(sel)) {
    const r = e.getBoundingClientRect(); if (r.width < 1 || r.height < 1) continue;
    const t = (e.getAttribute('aria-label') || e.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
    if (t === L || (contains && t.includes(L)) || t.endsWith(' ' + L) || t.startsWith(L + ' ')) {
      const a = r.width * r.height; if (!best || a < best.a) best = {e, a};
    }
  }
  if (!best) return null;
  best.e.scrollIntoView({block: 'center'});
  if (window.__fbClick) { best.e.click(); return {clicked: true}; }
  const r = best.e.getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2};
})(%s, %s, %s)"""
CLICKABLE = "button,a,[role=button],[role=tab],[role=menuitem],[role=menuitemradio],[role=option],[role=radio],[role=checkbox],[role=switch],[role=combobox]"


def mouse_click(tab, x, y):
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        tab.call("Input.dispatchMouseEvent", {"type": typ, "x": x, "y": y, "button": "left", "clickCount": 1})


def find(tab, label, contains=False, sel=CLICKABLE):
    return tab.eval(_FIND % (json.dumps(label.lower()), "true" if contains else "false", json.dumps(sel)))


def click(tab, label, contains=False, sel=CLICKABLE, wait=10, need=True, mouse=False):
    end = time.time() + wait
    check_stop(tab)
    if mouse:  # some buttons (the send arrow) only answer a real pointer click
        while True:
            b = find(tab, label, contains, sel)
            if b:
                mouse_click(tab, b["x"], b["y"])
                time.sleep(0.6)
                return True
            if time.time() > end:
                if need:
                    raise Broken(f'Could not find "{label}" on Flow\'s page')
                return False
            time.sleep(0.5)
    while True:
        # the control's own click: a mouse click can land on an overlay that is still fading out
        b = tab.eval("window.__fbClick = true; " + _FIND % (json.dumps(label.lower()), "true" if contains else "false", json.dumps(sel)))
        tab.eval("window.__fbClick = false")
        if b:
            time.sleep(0.6)
            return True
        if time.time() > end:
            if need:
                raise Broken(f'Could not find "{label}" on Flow\'s page')
            return False
        time.sleep(0.5)


def click_text(tab, text, up=0, wait=10):
    """Click an element by an exact text node, `up` parents above it (for cards that are plain divs)."""
    js = """(() => {const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
      while ((n = w.nextNode())) { if (n.textContent.trim() === %s) { let e = n.parentElement;
        for (let i = 0; i < %d && e.parentElement; i++) e = e.parentElement;
        e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); if (r.width < 1) continue;
        return {x: r.x + r.width / 2, y: r.y + r.height / 3}; } } return null; })()""" % (json.dumps(text), up)
    end = time.time() + wait
    while time.time() < end:
        b = tab.eval(js)
        if b:
            mouse_click(tab, b["x"], b["y"])
            time.sleep(0.6)
            return True
        time.sleep(0.5)
    raise Broken(f'Could not find "{text}" on Flow\'s page')


def key(tab, k):
    codes = {"Escape": 27, "Enter": 13}
    for typ in ("keyDown", "keyUp"):
        tab.call("Input.dispatchKeyEvent", {"type": typ, "key": k, "code": k, "windowsVirtualKeyCode": codes.get(k, 0)})


def type_into_prompt(tab, text, placeholder):
    ok = tab.eval("""(() => {const b = [...document.querySelectorAll('[role=textbox]')]
        .find(e => (e.getAttribute('aria-label') || e.getAttribute('aria-placeholder') || e.innerText || '')
        .toLowerCase().includes(%s)) || document.querySelector('[role=textbox][contenteditable=true]');
        if (!b) return false; b.focus(); document.execCommand('selectAll'); document.execCommand('delete'); return true})()"""
        % json.dumps(placeholder.lower()))
    if not ok:
        raise Broken("Could not find the prompt box")
    tab.call("Input.insertText", {"text": text})
    time.sleep(0.5)


def wait_until(fn, wait, every=3.0, tab=None):
    end = time.time() + wait
    while time.time() < end:
        if tab is not None:
            check_stop(tab)
        v = fn()
        if v:
            return v
        time.sleep(every)
    return None


def goto(tab, url, settle=4):
    tab.eval("location.href = %s" % json.dumps(url))
    time.sleep(settle)
    wait_until(lambda: tab.eval("document.readyState") == "complete", 20)
    check_stop(tab)


def set_files(tab, paths, selector="input[type=file]"):
    """Hand local files to the page's own file input (the same as choosing them in the file dialog)."""
    doc = tab.call("DOM.getDocument", {"depth": 0})
    q = tab.call("DOM.querySelectorAll", {"nodeId": doc["root"]["nodeId"], "selector": selector})
    if not q.get("nodeIds"):
        raise Broken("No file input found on the page")
    tab.call("DOM.setFileInputFiles", {"files": [str(Path(p).resolve()) for p in paths], "nodeId": q["nodeIds"][-1]})


def choose_files(tab, paths, opener, wait=15):
    """Catch the file dialog that `opener()` opens and give it our files (no dialog appears on screen)."""
    tab.call("Page.enable")
    tab.call("Page.setInterceptFileChooserDialog", {"enabled": True})
    try:
        opener()
        end = time.time() + wait
        tab.sock.settimeout(wait)
        while time.time() < end:
            try:
                m = json.loads(tab._recv())
            except (TimeoutError, OSError):  # socket.timeout: nothing came in the wait
                break
            if m.get("method") == "Page.fileChooserOpened":
                tab.call("DOM.setFileInputFiles", {"files": [str(Path(p).resolve()) for p in paths],
                                                    "backendNodeId": m["params"]["backendNodeId"]})
                return True
        raise Broken("The file dialog did not open")
    finally:
        try:
            tab.call("Page.setInterceptFileChooserDialog", {"enabled": False})
        except Exception:
            pass


# ---------------------------------------------------------------- credits
def _open_account_menu(tab):
    # the account button sits under Google's own account widget, so a mouse click can land on the widget;
    # the button's own click opens Flow's menu with the credits
    return bool(tab.eval("""(() => {const e = document.querySelector('[aria-label="Account details"]');
        if (!e) return false; e.click(); return true})()"""))


def read_credits(tab):
    """(Flow credits, AI credits) from the account menu; None if not shown."""
    if not wait_until(lambda: _open_account_menu(tab), 4, 0.5):
        # the credits menu lives inside a project; open the last project this tool used
        known = _read_json(_projects_file())
        if not known:
            return None, None
        goto(tab, list(known.values())[-1])
        if not wait_until(lambda: _open_account_menu(tab), 8, 0.5):
            return None, None
    text = wait_until(lambda: (lambda t: t if "credits" in t.lower() else None)(page_text(tab)), 6, 0.5) or ""
    tab.eval("""(() => {const b = [...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'close'
        && b.closest('.cdk-overlay-pane, [role=dialog]')); if (b) b.click()})()""")
    time.sleep(0.5)
    return C.parse_credits(text), C.parse_ai_credits(text)


# ---------------------------------------------------------------- projects (one per job)
def _projects_file():
    return C.cpath("state_dir") / "projects.json"


def project_for(tab, job):
    f = _projects_file()
    known = _read_json(f)
    if job in known:
        goto(tab, known[job])
        if "/project/" in (tab.eval("location.href") or ""):
            return known[job]
    goto(tab, "https://flow.google.com/")
    click(tab, "Projects", contains=True)
    time.sleep(1.5)
    click(tab, "New project", contains=True)
    url = wait_until(lambda: (lambda u: u if "/project/" in u else None)(tab.eval("location.href") or ""), 20, 1)
    if not url:
        raise Broken("A new project did not open")
    time.sleep(2)
    # name the project after the job (the title box at the top left)
    tab.eval("""(() => {const i = document.querySelector('input[aria-label="Editable text"]') ; if (!i) return;
        i.focus(); i.select();})()""")
    tab.call("Input.insertText", {"text": job})
    key(tab, "Enter")
    url = url.split("?")[0]
    known[job] = url
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(known, indent=2))
    return url


# ---------------------------------------------------------------- image settings
MODELS = {"nb3": "Nano Banana 3", "nb2.1": "Nano Banana 2.1", "nb2lite": "Nano Banana 2 Lite"}


def set_image_defaults(tab, count=None, ratio=None, model=None, size=None):
    click(tab, "Agent settings")
    click(tab, "image defaults", contains=True)
    time.sleep(1)
    if model:
        click(tab, MODELS.get(model.lower(), model), contains=True, sel=CLICKABLE + ",label,div")
    if count:
        click(tab, f"x{int(count)}")
    if size:  # some models (Nano Banana 2.1) have no resolution choice: then Flow's own size is used
        click(tab, str(size).lower(), need=False, wait=3)
    if ratio:
        click(tab, "aspect ratio:", contains=True)
        time.sleep(0.8)
        click(tab, ratio, sel="[role=menuitemradio]")
    summary = tab.eval("document.body.innerText.split('Image defaults').slice(-1)[0].slice(0,400)")
    for _ in range(2):
        click(tab, "Back", need=False, wait=2)
    return summary


# ---------------------------------------------------------------- tiles and saving
TILES = "[...document.querySelectorAll('img')].filter(i => (i.alt||'').startsWith('Tile') && i.naturalWidth > 100).map(i => i.src)"


# a made picture's tile has "Reuse prompt"; an uploaded reference's tile does not
RESULT_TILES = """[...document.querySelectorAll('img')].filter(i => (i.alt||'').startsWith('Tile') && i.naturalWidth > 100)
    .filter(i => {let e = i; while (e && e.querySelectorAll('[aria-label="More options"]').length < 1) e = e.parentElement;
        return !e || !!e.querySelector('[aria-label="Reuse prompt"]')}).map(i => i.src)"""


def tile_srcs(tab, results_only=False):
    """Picture addresses of the tiles, without the size part (=s512, =s1600), so one picture is one entry."""
    return list(dict.fromkeys(s.split("=")[0] for s in (tab.eval(RESULT_TILES if results_only else TILES) or [])))


def busy(tab):
    return bool(tab.eval(r"/\d+\s*%|Generating|Thinking/.test(document.body.innerText)"))


def last_agent_reply(tab, sent=""):
    """Flow's agent reply to the message we sent (text after it, without the icon words)."""
    t = page_text(tab)
    i = t.rfind(sent) if sent else -1
    t = t[i + len(sent):] if i >= 0 else t[-800:]
    t = t.split("Google Flow can make mistakes")[0]
    t = re.sub(r"\b(arrow_forward_ios|arrow_forward|thumb_up|thumb_down|content_copy|flag|close|add|Show thinking)\b", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:500]


def download_original(tab, src, dest_dir):
    """Open one tile, pick Download media > Original size, catch the file through Chrome's own download setting."""
    # Flow can swap a tile's picture address for another size (=s512 / =s1600) after a reload: match the picture, not the size
    b = tab.eval("""(() => {const base = s => s.split('=')[0]; const want = base(%s);
        const i = [...document.querySelectorAll('img')].find(i => base(i.src) === want && (i.alt||'').startsWith('Tile'));
        if (!i) return null; i.scrollIntoView({block: 'center'}); const r = i.getBoundingClientRect();
        return {x: r.x + r.width / 2, y: r.y + r.height / 2}})()""" % json.dumps(src))
    if not b:
        raise Broken("Result tile not found")
    back = tab.eval("location.href")
    mouse_click(tab, b["x"], b["y"])
    wait_until(lambda: "/edit/" in (tab.eval("location.href") or ""), 15, 0.5)
    tmp = Path(dest_dir).resolve() / ".incoming" / f"{int(time.time() * 1000)}"  # Chrome needs a full path
    tmp.mkdir(parents=True, exist_ok=True)  # a fresh empty folder per download: no stale file can be taken
    br = browser()
    try:
        br.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(tmp), "eventsEnabled": True})
        click(tab, "Download media", wait=15)
        menu = page_text(tab)
        click(tab, "Original size", contains=True)
        name = guid = None
        end = time.time() + 90
        while True:
            if time.time() > end:
                raise Broken("The download did not finish in 90 s")
            check_stop(tab)
            br.sock.settimeout(5)
            try:
                m = json.loads(br._recv())
            except (TimeoutError, OSError):
                continue
            p = m.get("params", {})
            if m.get("method") == "Browser.downloadWillBegin" and guid is None:
                name, guid = p.get("suggestedFilename"), p.get("guid")
            if guid and p.get("guid") == guid and p.get("state") == "completed":
                break
            if guid and p.get("guid") == guid and p.get("state") == "canceled":
                raise Broken("Chrome cancelled the download")
    finally:
        try:
            br.call("Browser.setDownloadBehavior", {"behavior": "default"})
        except Exception:
            pass
        br.close()
    goto(tab, back, settle=3)
    files = [x for x in tmp.iterdir() if not x.name.endswith(".crdownload")]
    if len(files) != 1:
        raise Broken("The download did not arrive")
    return files[0], menu


def save_file(src_file, folder, job, prompt, meta):
    ext = Path(src_file).suffix.lstrip(".").lower() or "png"
    p = C.save_result(folder, job, prompt, Path(src_file).read_bytes(), ext, meta)
    Path(src_file).unlink()
    try:
        Path(src_file).parent.rmdir()  # the per-download folder, now empty
    except OSError:
        pass
    return p


# ---------------------------------------------------------------- reference pictures
INGREDIENTS = "[...document.querySelectorAll('img')].filter(i => i.alt === 'Ingredient image').length"


def attach_refs(tab, refs, log=print):
    """Put reference pictures on the prompt as ingredients: + opens Flow's asset picker, Upload media takes our
    file, one click on the new upload adds it to the prompt and closes the picker."""
    for r in refs:
        if not Path(r).is_file():
            raise Broken(f"No reference picture at {r}")
    for r in refs:
        had = tab.eval(INGREDIENTS) or 0
        # upload under a name used once, so the new row is never mixed up with an earlier upload of the same file
        src = Path(r)
        name = f"{src.stem[:40]}-ref{int(time.time() * 1000) % 10**8}{src.suffix.lower()}"
        tmpdir = C.cpath("state_dir") / "refs"
        tmpdir.mkdir(parents=True, exist_ok=True)
        up = tmpdir / name
        shutil.copyfile(src, up)
        picker = "!!document.querySelector('input[aria-label=\"Search assets\"]')"
        for attempt in range(2):  # the file dialog now and then does not open: close the picker and try once more
            opened = False
            for _ in range(3):  # the first click on + sometimes only shows its tooltip
                if tab.eval(picker):
                    opened = True
                    break
                click(tab, "Add ingredients to the prompt box", wait=5, mouse=True)
                if wait_until(lambda: tab.eval(picker), 4, 0.5):
                    opened = True
                    break
            if not opened:
                up.unlink(missing_ok=True)
                raise Broken("The ingredient picker did not open")
            time.sleep(1)
            try:
                choose_files(tab, [up], lambda: click(tab, "Upload media", contains=True, mouse=True))
                break
            except Broken:
                if attempt:
                    up.unlink(missing_ok=True)
                    raise
                log("  the file dialog did not open; trying once more")
                key(tab, "Escape")
                time.sleep(2)
        opts = """[...document.querySelectorAll('[role=option]')].map(o => {const r = o.getBoundingClientRect();
            const im = o.querySelector('img');
            return {t: o.innerText.replace(/\\s+/g, ' ').trim(), x: r.x + r.width / 2, y: r.y + r.height / 2,
                    thumb: !!(im && im.complete && im.naturalWidth > 0)}})"""
        first = wait_until(lambda: (lambda o: o[0] if o and name in o[0]["t"]
                                    and not o[0]["t"].startswith("Uploading") else None)(tab.eval(opts) or []), 90, 1.5)
        if not first:
            raise Broken("The reference upload did not show in Flow's picker")
        time.sleep(1)
        mouse_click(tab, first["x"], first["y"])
        add_btn = """(() => {const b = [...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'Add to prompt');
            if (!b) return null; const r = b.getBoundingClientRect(); return r.width ? {x: r.x + r.width / 2, y: r.y + r.height / 2} : null})()"""
        end = time.time() + 30
        while (tab.eval(INGREDIENTS) or 0) <= had and time.time() < end:
            time.sleep(2)
            b = tab.eval(add_btn)  # a still-processing upload opens a preview with "Add to prompt" instead
            if b and (tab.eval(INGREDIENTS) or 0) <= had:
                mouse_click(tab, b["x"], b["y"])
        landed = wait_until(lambda: (tab.eval(INGREDIENTS) or 0) > had, 5, 0.5)
        up.unlink(missing_ok=True)  # our own temporary copy; Flow keeps the upload
        if not landed:
            raise Broken("The reference picture did not land on the prompt")
        if tab.eval("document.querySelectorAll('.cdk-overlay-pane [role=option]').length"):
            key(tab, "Escape")
        log(f"  reference added: {src.name} (in Flow as {name})")


# ---------------------------------------------------------------- make
def make(prompt, job, out, count=4, ratio=None, model=None, size=None, ref=None, log=print):
    tab = main_tab()
    try:
        check_stop(tab)
        project = project_for(tab, job)
        ratio = ratio or C.config().get("default_ratio")
        model = model or C.config().get("default_model")
        flow0, ai0 = preflight(tab)
        summary = set_image_defaults(tab, count=count, ratio=ratio, model=model, size=size)
        refs = [r for r in (ref if isinstance(ref, (list, tuple)) else [ref]) if r]
        if refs:
            attach_refs(tab, refs, log)  # their upload tiles are left out of the results below
        before = set(tile_srcs(tab, results_only=True))
        message = "Generate an image: " + prompt
        type_into_prompt(tab, message, "what do you want to create")
        t0 = time.time()
        settled = False
        try:
            click(tab, "Start generation", mouse=True)
            sent = wait_until(lambda: not (tab.eval("""(() => {const b = document.querySelector('[role=textbox][contenteditable=true]');
                return b ? b.innerText.trim() : ''})()""") or ""), 10, 1)
            if not sent:
                raise Broken("The prompt did not send (it is still in the box)")
            log(f"  sent; waiting for {count} image(s)")
            # Flow can return fewer pictures than asked (an edit of a reference picture gives one): finish when it
            # has stopped working and no new picture has come for 20 s, instead of waiting out wait_max
            seen = {"n": -1, "since": time.time()}

            def arrived():
                n = [s for s in tile_srcs(tab, results_only=True) if s not in before]
                if len(n) != seen["n"]:
                    seen["n"], seen["since"] = len(n), time.time()
                if n and not busy(tab) and (len(n) >= count or time.time() - seen["since"] >= 20):
                    return n
                return None
            new = wait_until(arrived, C.config()["wait_max"], 4, tab)
            took = round(time.time() - t0)
            if not new:
                got = [s for s in tile_srcs(tab, results_only=True) if s not in before]
                if not got:
                    raise Broken("No images came back. Flow's agent said: " + last_agent_reply(tab, message))
                new = got
            reply = last_agent_reply(tab, message)
            saved = []
            for s in new[:count]:
                f, _ = download_original(tab, s, out)
                saved.append(f)
                time.sleep(1.5)
            used, flow1 = settle_credits(tab, job, flow0, ai0, f"make x{len(saved)}: {prompt[:60]}")
            settled = True
            meta = dict(model=model or "flow default", count=count, ratio=ratio, size=size, ref=[Path(r).name for r in refs] or None,
                        seconds=took, credits_used_whole_request=used, flow_credits_left=flow1,
                        agent_reply=reply, project=project, settings_seen=summary)
            paths = [save_file(f, out, job, prompt, meta) for f in saved]
            lastf = C.cpath("state_dir") / "last-made.json"
            last = _read_json(lastf)
            last[job] = new[:count]
            lastf.parent.mkdir(parents=True, exist_ok=True)
            lastf.write_text(json.dumps(last))
        finally:
            if not settled:  # credits may be spent even when saving failed: log them, raise an AI-pool alarm
                settle_credits(tab, job, flow0, ai0, f"make (stopped early): {prompt[:60]}", project)
        return paths, took, used, flow1
    finally:
        tab.close()


# ---------------------------------------------------------------- Flow Tools (layers, svg)
def open_tool(tab, job, card_text):
    project = project_for(tab, job)
    goto(tab, project.rstrip("/") + "/tools")
    click(tab, "Templates", wait=10)
    time.sleep(2)
    click_text(tab, card_text, up=4)
    fr = wait_until(tool_frame, 30, 1)
    if not fr:
        raise Broken("The tool did not open")
    return fr


def pick_into_tool(tab, fr, open_label, image):
    """Open the tool's own image picker, upload our file there and pick it."""
    click(fr, open_label, contains=True, wait=30, mouse=True)
    time.sleep(1.5)
    choose_files(tab, [image], lambda: click(tab, "Upload media", contains=True, mouse=True))
    name = Path(image).name
    # the newest upload is the first option once "Uploading" is gone; make it the only one picked
    opts = """[...document.querySelectorAll('[role=option]')].map(o => {const r = o.getBoundingClientRect();
        return {t: o.innerText.replace(/\\s+/g, ' ').trim(), sel: o.getAttribute('aria-selected') === 'true',
                x: r.x + r.width / 2, y: r.y + r.height / 2}})"""
    first = wait_until(lambda: (lambda o: o[0] if o and name in o[0]["t"] and not o[0]["t"].startswith("Uploading") else None)(
        tab.eval(opts) or []), 90, 1.5)
    if not first:
        raise Broken("The upload did not show in Flow's picker")
    time.sleep(1)
    # one click on a picture in Flow's picker adds it and closes the picker
    mouse_click(tab, first["x"], first["y"])
    time.sleep(1.5)
    if tab.eval("document.querySelectorAll('.cdk-overlay-pane [role=option]').length"):
        click(tab, "Add media", mouse=True, need=False, wait=3)


def frame_images(fr, min_w=300):
    return fr.eval("""[...new Set([...document.querySelectorAll('img')].filter(i => i.naturalWidth > %d).map(i => i.src))]
        .map(s => ({s, w: [...document.querySelectorAll('img')].find(i => i.src === s).naturalWidth,
                    h: [...document.querySelectorAll('img')].find(i => i.src === s).naturalHeight}))""" % min_w) or []


def _data_bytes(src):
    import base64
    if not src.startswith("data:"):
        raise Broken("A result picture was not held in the page as expected (Flow may have changed)")
    head, b = src.split(",", 1)
    return ("png" if "png" in head else "svg" if "svg" in head else "jpg"), base64.b64decode(b)


def layers(image, job, out, log=print):
    tab = main_tab()
    fr = None
    try:
        check_stop(tab)
        project = project_for(tab, job)
        goto(tab, project)
        flow0, ai0 = preflight(tab)
        settled = False
        fr = open_tool(tab, job, "Turn images into layers")
        pick_into_tool(tab, fr, "Select from Flow", image)
        t0 = time.time()
        log("  splitting into layers")
        ok = wait_until(lambda: re.search(r"\bBackground\b", page_text(fr) or "") and "Loading layers" not in page_text(fr),
                        C.config()["wait_max"], 4, tab)
        if not ok:
            raise Broken("Layers did not come back")
        took = round(time.time() - t0)
        imgs = frame_images(fr)
        if not imgs:
            raise Broken("The layer tool showed no layer pictures")
        names = re.findall(r"(Layer \d+|Background)\n(\d+)×(\d+)", page_text(fr) or "")
        stem = Path(image).stem
        paths, n, seen_bg = [], 0, False
        for im in imgs:
            ext, data = _data_bytes(im["s"])
            n += 1
            # see-through PNGs are the layers; the first full JPEG is the clean background, a later one is the source
            if ext == "png":
                label = f"layer{n:02d}"
            else:
                label, seen_bg = ("source" if seen_bg else "background"), True
            meta = dict(tool="Image Extract", source=Path(image).name, seconds=took, width=im["w"], height=im["h"],
                        transparent=ext == "png", layers_listed=names)
            paths.append(C.save_result(out, job, f"{label} {stem}", data, ext, meta))
        fr.close()
        fr = None
        used, _ = settle_credits(tab, job, flow0, ai0, f"layers: {stem}", project)
        settled = True
        return paths, took, used
    finally:
        if fr:
            fr.close()
        try:
            if "flow0" in locals() and not settled:
                settle_credits(tab, job, flow0, ai0, f"layers (stopped early): {Path(image).name}", project)
        finally:
            tab.close()


def svg(image, job, out, log=print):
    """Flow's SVG Editor: splits a picture into named layers inside one SVG. Saves that SVG as it is,
    each layer as its own PNG, and says honestly how much is shapes and how much is embedded pictures."""
    import base64
    tab = main_tab()
    fr = None
    try:
        check_stop(tab)
        project = project_for(tab, job)
        goto(tab, project)
        flow0, ai0 = preflight(tab)
        settled = False
        fr = open_tool(tab, job, "Transform images into SVG layers")
        time.sleep(2)
        if click(fr, "Clear", contains=True, need=False, wait=5):
            time.sleep(1.5)
        pick_into_tool(tab, fr, "Add image to split", image)
        t0 = time.time()
        log("  splitting into SVG layers")
        def done():
            t = page_text(fr) or ""
            m = re.search(r"Layers \((\d+)\)", t)
            return m and int(m.group(1)) > 1 and "(editable)" in t and not re.search(r"Splitting|Analy[sz]ing|\d+%", t)
        if not wait_until(done, C.config()["wait_max"], 5, tab):
            raise Broken("The SVG layers did not come back")
        time.sleep(5)
        took = round(time.time() - t0)
        doc = fr.eval("""(() => {const s = [...document.querySelectorAll('svg')].sort((a, b) => b.outerHTML.length - a.outerHTML.length)[0];
            if (!s) return null; const c = t => s.querySelectorAll(t).length;
            const groups = [...s.querySelectorAll('g[id^="layer-"]')].map(g => g.id.slice(6));
            const href = e => e.getAttribute('href') || e.getAttribute('xlink:href') || '';
            const imgs = [...s.querySelectorAll('image')].map(i => {
                let g = i.closest('g[id^="layer-"]');
                if (!g && i.id) {  // a picture kept in <defs> and shown through <use href="#id">
                    const u = s.querySelector('use[href="#' + i.id + '"]');
                    g = u && u.closest('g[id^="layer-"]');
                }
                if (!g) {  // or through a pattern/symbol that holds it
                    const holder = i.closest('[id]:not(svg)');
                    if (holder) { const r = s.querySelector('[fill="url(#' + holder.id + ')"], use[href="#' + holder.id + '"]');
                                  g = r && r.closest('g[id^="layer-"]'); }
                }
                return {id: g ? g.id : '', href: href(i)};
            });
            return {svg: new XMLSerializer().serializeToString(s), shapes: c('path') + c('polygon') + c('circle') + c('rect') + c('ellipse'),
                    images: c('image'), texts: c('text'), groups, imgs}})()""")
        if not doc:
            raise Broken("No SVG found in the SVG Editor")
        stem = Path(image).stem
        meta = dict(tool="SVG Editor", source=Path(image).name, seconds=took, layers=doc["groups"],
                    vector_shapes=doc["shapes"], embedded_pictures=doc["images"], live_text=doc["texts"],
                    note=("layers are embedded pictures, not drawn shapes" if doc["images"] and not doc["shapes"] else ""))
        paths = [C.save_result(out, job, f"svg {stem}", doc["svg"].encode(), "svg", meta)]
        for k, im in enumerate(doc["imgs"]):
            if im["href"].startswith("data:"):
                head, b = im["href"].split(",", 1)
                ext = "png" if "png" in head else "jpg"
                paths.append(C.save_result(out, job, f"{(im['id'] or 'layer').replace('layer-', '')} {stem}", base64.b64decode(b), ext,
                                           dict(meta, layer=im["id"])))
        fr.close()
        fr = None
        used, _ = settle_credits(tab, job, flow0, ai0, f"svg: {stem}", project)
        settled = True
        log(f"  SVG holds {doc['shapes']} drawn shapes, {doc['images']} embedded pictures, {doc['texts']} live text")
        return paths, took, used
    finally:
        if fr:
            fr.close()
        try:
            if "flow0" in locals() and not settled:
                settle_credits(tab, job, flow0, ai0, f"svg (stopped early): {Path(image).name}", project)
        finally:
            tab.close()


def upscale_offer(job):
    """On this plan Flow offers 4K/8K only behind 'Upgrade'. Report what the download menu says; never pays."""
    tab = main_tab()
    try:
        goto(tab, project_for(tab, job))
        srcs = tile_srcs(tab)
        if not srcs:
            return "Make one picture in this job first; the download menu of a picture says whether 4K/8K is offered."
        menu, home = "", tab.eval("location.href")
        br = browser()  # refuse downloads while we only look at the menu (uploads download on the first click)
        br.call("Browser.setDownloadBehavior", {"behavior": "deny"})
        try:
            lastf = C.cpath("state_dir") / "last-made.json"
            made = _read_json(lastf).get(job, [])
            made = [x.split("=")[0] for x in made]
            srcs = tile_srcs(tab, results_only=True) or srcs  # a picture Flow made has a size menu; uploads do not
            for src in ([x for x in made if x in srcs] + srcs)[:15]:
                pos = tab.eval("""(() => {const i = [...document.querySelectorAll('img')].find(i => i.src.split('=')[0] === %s);
                    if (!i) return null; i.scrollIntoView({block: 'center'}); const r = i.getBoundingClientRect();
                    return {x: r.x + r.width/2, y: r.y + r.height/2}})()""" % json.dumps(src))
                if not pos:
                    continue
                mouse_click(tab, pos["x"], pos["y"])
                wait_until(lambda: "/edit/" in (tab.eval("location.href") or ""), 15, 0.5)
                # look at the menu without choosing anything in it
                click(tab, "Download media", wait=10, mouse=True, need=False)
                menu = wait_until(lambda: (lambda m: m if "Original" in m else None)(
                    tab.eval("[...document.querySelectorAll('.cdk-overlay-pane,[role=menu]')].map(e => e.innerText).join(' ')") or ""), 4, 0.5) or ""
                if menu:
                    break
                goto(tab, home, settle=3)
        finally:
            br.call("Browser.setDownloadBehavior", {"behavior": "default"})
            br.close()
        key(tab, "Escape")
        flat = re.sub(r"\s+", " ", menu)
        if re.search(r"4K Upscaled Upgrade", flat):
            return ("Upscale is not on this plan: Flow shows 4K and 8K as 'Upgrade'. Original size is 2K. "
                    "Inside Image Extract each layer has its own 'Upscale layer' button.")
        if "4K" in flat:
            return "Flow offers: " + flat + " (flowbench saves the original size; pick 4K in Flow by hand for now)."
        return "Flow's download menu said: " + flat
    finally:
        tab.close()


def selfcheck():
    """Walk the steps without spending: each step says OK or which control is missing."""
    res = []
    def step(name, fn):
        try:
            note = fn()
            res.append((name, True, note or ""))
            return True
        except Exception as e:
            res.append((name, False, str(e)))
            return False
    if not step("window up", lambda: None if C.window_up() else (_ for _ in ()).throw(Broken("window down"))):
        return res
    tab = main_tab()
    try:
        step("page is not a stop page", lambda: check_stop(tab))
        step("credits menu", lambda: (lambda f: f"{f[0]} Flow credits" if f[0] is not None else (_ for _ in ()).throw(Broken("credits not shown")))(read_credits(tab)))
        def peek_defaults():  # open and close the settings without changing anything
            click(tab, "Agent settings")
            click(tab, "image defaults", contains=True)
            seen = find(tab, "x4") is not None and find(tab, "aspect ratio:", contains=True) is not None
            for _ in range(2):
                click(tab, "Back", need=False, wait=2)
            if not seen:
                raise Broken("outputs or aspect ratio control missing")
        step("agent settings > image defaults", peek_defaults)
        step("prompt box and send button", lambda: (find(tab, "Start generation") or (_ for _ in ()).throw(Broken("send button missing"))) and None)
        step("tools > templates", lambda: (goto(tab, tab.eval("location.href").split("/tool")[0].rstrip("/") + "/tools"),
                                           click(tab, "Templates"), None)[2])
        step("Image Extract card", lambda: find_text_exists(tab, "Turn images into layers"))
        step("SVG Editor card", lambda: find_text_exists(tab, "Transform images into SVG layers"))
    finally:
        tab.close()
    return res


def find_text_exists(tab, text):
    if not wait_until(lambda: text in page_text(tab), 10, 1):
        raise Broken(f'"{text}" not found')
