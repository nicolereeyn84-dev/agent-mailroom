"""Write a one-page overview of a mailbox that opens with a double click. Optional: the mailbox works without it.

    python make_board.py --root MAILBOX                 writes mailbox-board.html next to the mailbox folder
    python make_board.py --root MAILBOX --watch 30      keeps rewriting it every 30 seconds until stopped

The page is board.html (next to this script) with the mailbox's files copied into it as data. It only reads
the mailbox and never writes inside it. Python 3.8+, standard library only.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PAGE = Path(__file__).resolve().parent / "board.html"
SLOT = '<script type="application/json" id="snapshot">null</script>'
LIMIT = 400000  # skip any single file larger than this many bytes


def collect(root):
    """Return {relative path: text} for the small text files the page needs."""
    files = {}
    for folder, names, leaves in os.walk(str(root)):
        names[:] = [n for n in names if not n.startswith(".")]  # skip half-written staging folders
        for leaf in leaves:
            if leaf != "letter.md" and not leaf.endswith(".json"):
                continue
            path = Path(folder) / leaf
            try:
                if path.stat().st_size < LIMIT:
                    files[path.relative_to(root).as_posix()] = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError):
                pass  # A file being replaced right now: the next run picks it up.
    return files


def build(root, refresh=0):
    files = collect(root)
    if "format/info.json" not in files or "agent-mailroom" not in files["format/info.json"]:
        raise SystemExit("这里不是信箱（缺少 format/info.json）：%s" % root)
    data = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "refresh": refresh, "files": files}
    # "<" is written as < so that nothing in a letter can end the script block early.
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    page = PAGE.read_text(encoding="utf-8")
    if SLOT not in page:
        raise SystemExit("board.html 里找不到放数据的位置，文件可能被改过：%s" % PAGE)
    return page.replace(SLOT, SLOT.replace("null", text)), len(files)


def write(out, page):
    temp = out.with_name(out.name + ".tmp")
    temp.write_text(page, encoding="utf-8")
    for attempt in range(6):  # the browser may be reading the old page at this instant
        try:
            os.replace(str(temp), str(out))
            return
        except PermissionError:
            time.sleep(0.05 * 2 ** attempt)
    os.replace(str(temp), str(out))


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", default=os.environ.get("MAILROOM_ROOT"), help="This side's path of the mailbox.")
    p.add_argument("--out", help="Where to write the page. Default: mailbox-board.html next to the mailbox folder.")
    p.add_argument("--watch", type=int, default=0, metavar="SECONDS",
                   help="Keep rewriting the page this often; the open page reloads itself. Stop with Ctrl+C.")
    a = p.parse_args()
    if not a.root:
        raise SystemExit("请用 --root 指出信箱路径。")
    root = Path(a.root).resolve()
    out = Path(a.out).resolve() if a.out else root.parent / "mailbox-board.html"
    if root == out.parent or root in out.parent.parents:
        raise SystemExit("页面不能写在信箱里面，请换一个 --out 位置。")
    while True:
        page, count = build(root, a.watch)
        write(out, page)
        print(json.dumps({"written": str(out), "files": count, "watch_seconds": a.watch}, ensure_ascii=False), flush=True)
        if not a.watch:
            return
        try:
            time.sleep(max(5, a.watch))
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
