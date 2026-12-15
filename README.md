# flowbench

Your own workbench for Google Flow: batch prompts, split layers, export SVGs and save every result neatly,
from a separate Chrome window at a human pace.

**Unofficial. Not made by, endorsed by or linked to Google.** It drives Flow's normal web page in a normal
Chrome window, the way you would by hand. You must follow Google's terms for Flow and your plan. Flow can change
its page at any time; when it does, `flowbench selfcheck` tells you which step stopped working.

## What it does
- `make`: one prompt, 1 to 4 pictures, saved at Flow's original size with a note beside each.
- `batch`: a text file of prompts, sent one at a time with a pause of 8 to 20 seconds between them.
- `layers`: Flow's Image Extract: a picture becomes see-through layers plus a clean background.
- `svg`: Flow's SVG Editor: a picture becomes one SVG with named layers (see "What the SVG really is").
- `upscale`: says whether your plan offers 4K/8K downloads (it never pays for anything).
- `status`, `credits`, `selfcheck`.

## Install
Needs macOS or Linux, Google Chrome and Python 3.9+. No other packages.

    git clone <this repo> && cd flowbench
    ./bin/flowbench open

`open` starts Chrome with **its own profile folder** (default `~/.flowbench/chrome-profile`), so it never touches
your everyday browser. Its DevTools port listens on 127.0.0.1 only.

## Sign in yourself
In the window that opens, sign in to Google yourself, once. flowbench never asks for, reads, prints or stores
passwords or codes. Your sign-in stays inside that profile folder on your machine.

## Commands
    flowbench status
    flowbench make "a paper boat on a puddle" --job boats --count 4 --ratio 16:9 [--model nb3|nb2.1|nb2lite] [--size 1k|2k] [--ref a.jpg[,b.jpg]] [--out folder]
    flowbench batch prompts.txt --job boats
    flowbench layers picture.jpg --job boats
    flowbench svg logo.png --job boats
    flowbench upscale --job boats
    flowbench selfcheck
    flowbench credits

A prompts file has one prompt a line. Options go before a `|`:

    # lines starting with # are skipped
    count=2 ratio=1:1 | flat logo of a smiling sun over three waves
    count=1 model=nb3 size=1k ref=hero.jpg,hero-side.jpg | the same character reading under a lamp
    a paper boat on a puddle after rain

Reference pictures (`--ref`, or `ref=` in a prompts file; paths relative to the prompts file) are uploaded through
Flow's own picker and put on the prompt as ingredients, one after another. Their upload tiles are never taken for
results. An edit ("change the box to teal", "remove the person on the right") is a make with the picture as `--ref`;
Flow then returns one picture even if more are asked, and flowbench finishes as soon as Flow has stopped working.

Each job gets its own Flow project (made the first time, named after the job). Results are saved as
`<job>_<prompt-words>_NN.<ext>` with `<same name>.json` beside each: prompt, model, settings, time taken,
credits used and Flow's own reply. Nothing is ever overwritten.

## Settings
Copy `config.example.json` to `~/.flowbench/config.json` (or point `FLOWBENCH_CONFIG` at any file).
`daily_cap` (default 100 credits a day) stops the tool when reached. `notify_cmd` is any shell command run when the
tool stops for a reason you must see; `{msg}` is replaced by the message.

## Safe by default
- One request at a time, with a human pause between requests. Do not lower it to hammer Flow.
- **It stops and tells you** if Google shows a sign-in, a "verify it's you", a robot check, an unusual-traffic or a
  policy page. It never tries to get past them.
- It reads your Flow credits before and after each request and stops when Flow credits run out, so it never
  quietly spends the separate "AI credits" pool that some plans use after that.
- Normal Chrome only: no stealth tricks, no faked browser details. The only extra switches keep the window
  drawing when other windows cover it (Flow's pages wait on animation frames).

## What the SVG really is
Flow's SVG Editor splits a picture into named layers (for example background, sun, waves) inside one SVG. In our
tests each layer was an embedded picture, not drawn shapes or live text, so it opens as separate movable layers
in Illustrator or Figma but is not vector artwork you can reshape. flowbench saves the SVG as Flow holds it, plus
each layer as its own PNG, and the note beside the SVG counts shapes, pictures and live text so you can see.

## Limits
- Flow's page changes; labels are matched by their visible words, not positions, but a redesign can still break a step.
- Pictures you upload for `layers`/`svg` go into the job's Flow project like any upload.
- Video is not covered.

## Tests
    python3 tests/test_core.py      # made-up data only; no browser, no network
    python3 tools/scrub_check.py    # must pass before every push

MIT licence.
