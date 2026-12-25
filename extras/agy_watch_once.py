"""Event-driven 0-Token mailbox watcher for Antigravity (AGY) or any background-task agent.

Runs quietly in the background (0 LLM tokens while silent) and exits immediately with a crisp
UTF-8 summary ONLY when:
  1. New mail, human-action requests, backlog changes, or gate changes occur (via mailroom digest), OR
  2. Mailbox silence exceeds --stall-minutes (optional), OR
  3. --max-minutes elapses cleanly (exits with TIMEOUT).

100% read-only on the mailbox (the only optional write is an external --cursor file).
Python 3.8+, standard library only.
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

MAILROOM = Path(__file__).resolve().parents[1] / "scripts" / "mailroom.py"


def latest_sent_utc(root: Path):
    latest = None
    people = root / "participants"
    if not people.is_dir():
        return None
    for info in people.glob("*/sent/*/info.json"):
        try:
            data = json.loads(info.read_text(encoding="utf-8-sig"))
            dt = datetime.fromisoformat(data["sent"])
            if latest is None or dt > latest:
                latest = dt
        except (OSError, ValueError, KeyError):
            continue
    return latest


def run_digest(mailroom: str, root: str, human: str, cursor: str, recipient=None, timeout: int = 120):
    cmd = [sys.executable, "-B", mailroom, "--root", root, "digest", "--human", human, "--format", "text"]
    if cursor:
        cmd += ["--cursor", cursor]
    if recipient:
        cmd += ["--me", recipient]
    try:
        p = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "__TIMEOUT__"
    if p.returncode != 0:
        return None, p.stderr.strip()
    return p.stdout.strip(), ""


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mailroom", default=str(MAILROOM))
    ap.add_argument("--root", required=True, help="Mailbox path.")
    ap.add_argument("--human", default="owner")
    ap.add_argument("--me", help="Wake only for mail and waits addressed to this member.")
    ap.add_argument("--cursor", required=True, help="External digest cursor file (outside mailbox).")
    ap.add_argument("--interval-seconds", type=float, default=5.0, help="Local disk poll interval (0 LLM tokens).")
    ap.add_argument("--timeout", type=int, default=120,
                    help="Subprocess timeout per digest check in seconds (default 120; raise to 240 on large shared drives).")
    ap.add_argument("--stall-minutes", type=float, default=0.0,
                    help="Optional: wake up if no letter was sent in this many minutes (0 = disabled).")
    ap.add_argument("--max-minutes", type=float, default=60.0, help="Maximum wait duration before clean exit.")
    a = ap.parse_args()

    root = Path(a.root)
    deadline = time.time() + a.max_minutes * 60.0
    timeout_streak = 0
    while True:
        out, err = run_digest(a.mailroom, a.root, a.human, a.cursor, a.me, timeout=a.timeout)
        now_local = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
        if err == "__TIMEOUT__":
            timeout_streak += 1
            if timeout_streak >= 3:
                print(f"[EVENT:ERROR] {now_local}\ndigest 连续 {timeout_streak} 次超时（>{a.timeout}s），请检查共享盘或提高 --timeout。")
                return 1
            if time.time() >= deadline:
                print(f"[EVENT:TIMEOUT] {now_local}\n监听满 {a.max_minutes:.1f} 分钟无变化（NO_CHANGE）。")
                return 0
            time.sleep(min(max(a.interval_seconds, 10.0), max(0.05, deadline - time.time())))
            continue
        timeout_streak = 0
        if err:
            print(f"[EVENT:ERROR] {now_local}\n{err}")
            return 1
        if out and out != "NO_CHANGE":
            print(f"[EVENT:MAILBOX_UPDATE] {now_local}\n{out}")
            return 0
        if a.stall_minutes > 0:
            if a.me:
                headers = json.loads(Path(a.cursor).read_text(encoding="utf-8"))["headers"]
                last_dt = max((datetime.fromisoformat(m["sent"]) for m in headers.values()), default=None)
            else:
                last_dt = latest_sent_utc(root)
            if last_dt is not None:
                silent_m = (datetime.now(timezone.utc) - last_dt).total_seconds() / 60.0
                if silent_m >= a.stall_minutes:
                    scope = f"{a.me} 的来信" if a.me else "全箱"
                    print(f"[EVENT:STALL] {now_local}\n{scope}已静默 {silent_m:.1f} 分钟（阈值 {a.stall_minutes:.0f} 分钟）。")
                    return 0
        if time.time() >= deadline:
            print(f"[EVENT:TIMEOUT] {now_local}\n监听满 {a.max_minutes:.1f} 分钟无变化（NO_CHANGE）。")
            return 0
        time.sleep(min(a.interval_seconds, max(0.05, deadline - time.time())))


if __name__ == "__main__":
    sys.exit(main())
