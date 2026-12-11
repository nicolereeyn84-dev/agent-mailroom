"""Mailbox watchdog for Claude Code hooks. Optional: the mailbox works without it.

Claude Code runs this at hook events and passes the event as JSON on standard input. The script runs
the mailbox "sync" command and, only when something needs attention, hands Claude a short reminder.
It never blocks work: if the mailbox cannot be reached it stays silent and exits 0.

Hook mode (SessionStart, UserPromptSubmit, PostToolBatch, Stop):
    python claude_code_watchdog.py --root MAILBOX --me claude-code [--only-cwd FOLDER] [--also-watch LEGACY_DIR]

Poll mode (for a background hook with "asyncRewake": true; exits 2 when new mail arrives):
    python claude_code_watchdog.py --root MAILBOX --me claude-code --poll --poll-seconds 60 --poll-minutes 50

--only-cwd limits the watchdog to conversations whose working folder is FOLDER or inside it.
--also-watch (v2.3, repeatable) optionally watches legacy mailbox folders during migration periods.
Python 3.8+, standard library only.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAILROOM = Path(__file__).resolve().parents[1] / "scripts" / "mailroom.py"


def run_mailroom(a, *command):
    """Run one mailbox command and return its parsed output, or None if anything goes wrong."""
    cmd = [sys.executable, a.mailroom, "--root", a.root, *command, "--me", a.me]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=a.timeout)
        return json.loads(p.stdout.decode("utf-8")) if p.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def scan_legacy_files(dirs):
    """v2.3: lightweight snapshot of file paths + mtime_ns in optional --also-watch legacy dirs."""
    snap = {}
    for raw in dirs or []:
        base = Path(raw)
        if not base.is_dir():
            continue
        try:
            for item in base.rglob("*"):
                if item.is_file() and not item.name.startswith("."):
                    try:
                        snap[str(item)] = item.stat().st_mtime_ns
                    except OSError:
                        pass
        except OSError:
            pass
    return snap


def in_scope(a, cwd):
    """True when no scope was set, or the conversation's folder is one of the allowed folders or below one."""
    if not a.only_cwd:
        return True
    if not cwd:
        return False
    here = os.path.normcase(os.path.abspath(cwd))
    for allowed in a.only_cwd:
        base = os.path.normcase(os.path.abspath(allowed))
        if here == base or here.startswith(base.rstrip("\\/") + os.sep):
            return True
    return False


def state_file(a):
    tag = hashlib.sha256((a.root + "|" + a.me).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / ("mailroom-watchdog-%s.json" % tag)


def load_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    try:
        path.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


def reminder(a, sync, legacy_new=None):
    lines = ["【信箱提醒】你在共享信箱里的代号是 %s。" % a.me] + ["- " + item for item in sync.get("todo", [])]
    if legacy_new:
        names = [Path(p).name for p in sorted(legacy_new)[:5]]
        lines.append("- 旧信箱过渡目录有 %d 个新/更新文件：%s" % (len(legacy_new), "、".join(names)))
    if sync.get("pool_open"):
        lines.append("（公共池里没人领的任务：%s）" % "、".join(p["key"] for p in sync["pool_open"]))
    lines.append("处理完手头这一小步就去办；读信用 read --ack --text，发进展用 send。")
    return "\n".join(lines)


def hook(a):
    raw = sys.stdin.buffer.read().decode("utf-8-sig", "replace").strip()
    try:
        event = json.loads(raw) if raw else {}
    except ValueError:
        event = {}
    if not in_scope(a, event.get("cwd")):
        return 0
    kind = event.get("hook_event_name") or "UserPromptSubmit"
    if kind == "Stop" and event.get("stop_hook_active"):
        return 0
    path = state_file(a)
    state = load_state(path)
    now = time.time()
    if kind in ("PostToolBatch", "PostToolUse") and now - state.get("ran", 0) < a.every_seconds:
        return 0
    args = ["--nudge-minutes", str(a.nudge_minutes)]
    if a.stale_minutes:
        args += ["--stale-minutes", str(a.stale_minutes)]
    sync = run_mailroom(a, "sync", *args) or {}
    legacy_new = []
    if a.also_watch:
        snap = scan_legacy_files(a.also_watch)
        prev = state.get("legacy_snap")
        if prev is not None:
            legacy_new = [k for k, v in snap.items() if prev.get(k) != v]
        state["legacy_snap"] = snap
    state["ran"] = now
    if not sync.get("todo") and not legacy_new:
        save_state(path, state)
        return 0
    payload = {"todo": sync.get("todo", []), "legacy": sorted(legacy_new)}
    seen = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()
    repeat = state.get("seen") == seen and now - state.get("told", 0) < a.repeat_seconds
    if repeat and kind in ("PostToolBatch", "PostToolUse"):
        save_state(path, state)
        return 0
    state.update(seen=seen, told=now)
    save_state(path, state)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": kind, "additionalContext": reminder(a, sync, legacy_new)}},
                     ensure_ascii=False))
    return 0


def poll(a):
    """Wait quietly for new mail. Uses plain "check": a poller must not claim the conversation is alive."""
    raw = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.buffer.read().decode("utf-8-sig", "replace")
    try:
        event = json.loads(raw) if raw.strip() else {}
    except ValueError:
        event = {}
    if a.only_cwd and not in_scope(a, event.get("cwd")):
        return 0
    lock = state_file(a).with_suffix(".poll")
    token = "%d-%s" % (os.getpid(), time.time())
    try:
        lock.write_text(token, encoding="utf-8")
    except OSError:
        pass
    legacy_known = scan_legacy_files(a.also_watch) if a.also_watch else None
    known = None if a.wake_on_existing else {m["id"] for m in (run_mailroom(a, "check", "--no-pulse") or [])}
    deadline = time.time() + 60 * a.poll_minutes
    while time.time() < deadline:
        try:
            if lock.read_text(encoding="utf-8") != token:
                return 0
        except OSError:
            pass
        unread = run_mailroom(a, "check", "--no-pulse") or []
        fresh = [m for m in unread if known is None or m["id"] not in known]
        if fresh:
            print("【信箱来信】%s 有 %d 封新信：%s。请先读信并登记（read --ack --text），再决定下一步。" % (
                a.me, len(fresh), "、".join("%s《%s》" % (m["id"], m["subject"]) for m in fresh)), file=sys.stderr)
            return 2
        if a.also_watch:
            cur_legacy = scan_legacy_files(a.also_watch)
            changed = [Path(k).name for k, v in cur_legacy.items() if (legacy_known or {}).get(k) != v]
            if changed:
                print("【旧信箱来信】过渡目录有 %d 个新文件：%s。" % (
                    len(changed), "、".join(sorted(changed)[:5])), file=sys.stderr)
                return 2
        time.sleep(a.poll_seconds)
    return 0


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mailroom", default=str(MAILROOM), help="Mailroom script to call; defaults to this Skill's.")
    p.add_argument("--root", required=True, help="This side's path of the shared mailbox.")
    p.add_argument("--me", required=True)
    p.add_argument("--only-cwd", action="append", metavar="FOLDER",
                   help="Only act for conversations working in this folder or below it. Repeatable.")
    p.add_argument("--also-watch", action="append", metavar="LEGACY_DIR",
                   help="Optional legacy mailbox folder(s) to watch during migration. Repeatable.")
    p.add_argument("--every-seconds", type=int, default=300, help="While working, look at most this often.")
    p.add_argument("--repeat-seconds", type=int, default=900, help="Do not repeat an identical reminder sooner.")
    p.add_argument("--nudge-minutes", type=int, default=30)
    p.add_argument("--stale-minutes", type=int, default=0)
    p.add_argument("--timeout", type=int, default=20, help="Give up on the mailbox after this many seconds.")
    p.add_argument("--poll", action="store_true")
    p.add_argument("--poll-seconds", type=int, default=60)
    p.add_argument("--poll-minutes", type=float, default=50)
    p.add_argument("--wake-on-existing", action="store_true",
                   help="In poll mode, also wake for mail that was already unread when polling started.")
    a = p.parse_args()
    sys.exit(poll(a) if a.poll else hook(a))


if __name__ == "__main__":
    main()
