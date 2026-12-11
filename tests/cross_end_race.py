"""Two machines race to claim the same pool tasks. Checks "first come, first served" across a shared drive.

Not part of the automatic tests: it needs two machines that see the same folder. Use a THROWAWAY folder
for --box, never the real mailbox. No clock agreement is needed.

  Machine 1 (start first; it waits):   python cross_end_race.py --box SHARED/race-box --me vm --wait
  Machine 2 (fires the rounds):        python cross_end_race.py --box SHARED/race-box --me host

Each round machine 2 adds a pool task and both claim it. Afterwards each side prints who won every round
as it reads it from the shared folder. Pass = every round has exactly one winner and both sides print
the same "winners" line.

Machine 2 has a head start (it knows about the task first), so it holds back before claiming: 0, 20, 50,
100, 200, 400 milliseconds in turn. Its "by_head_start_ms" line shows at which delay the other machine
begins to win, which is roughly how long a new file takes to become visible over there.
"""
import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mailroom.py"
HEAD_START_MS = (0, 20, 50, 100, 200, 400)


def load_mailroom():
    spec = importlib.util.spec_from_file_location("mailroom", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def claim(m, folder, me):
    """The same step pool-claim performs. Returns won, lost or an error text."""
    try:
        return "won" if m.publish(folder, "claim", {"by": me, "at": m.utc()}) else "lost"
    except OSError as exc:
        return "error: %s" % exc


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--box", required=True, help="Throwaway folder both machines can see.")
    p.add_argument("--me", required=True, choices=("vm", "host"))
    p.add_argument("--wait", action="store_true", help="Start first and wait for the other machine.")
    p.add_argument("--rounds", type=int, default=24, help="Must be the same on both machines.")
    p.add_argument("--wait-minutes", type=float, default=90)
    a = p.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    m = load_mailroom()
    box, pool = Path(a.box), Path(a.box) / "pool"
    mine, held = {}, {}
    if a.wait:
        box.mkdir(parents=True, exist_ok=True)
        m.publish(box, "format", {"format": "agent-mailroom", "version": 1})
        pool.mkdir(exist_ok=True)
        m.marker(box / "waiter-ready.json", {"by": a.me, "at": m.utc()})
        deadline = time.time() + 60 * a.wait_minutes
        for r in range(1, a.rounds + 1):
            task = pool / ("r%02d" % r)
            while not (task / "info.json").is_file():
                if time.time() > deadline:
                    print(json.dumps({"me": a.me, "gave_up_waiting_at_round": r, "mine": mine}, ensure_ascii=False))
                    return 3
                time.sleep(0.01)
            mine[task.name] = claim(m, task, a.me)
        time.sleep(2)
    else:
        if not (box / "waiter-ready.json").is_file():
            print("Start the other machine first with --wait, then run this again.", file=sys.stderr)
            return 1
        for r in range(1, a.rounds + 1):
            key = "r%02d" % r
            m.publish(pool, key, {"key": key, "title": "race round %d" % r, "by": a.me, "added": m.utc()})
            held[key] = HEAD_START_MS[(r - 1) % len(HEAD_START_MS)]
            time.sleep(held[key] / 1000)  # give the other machine time to notice the new task
            mine[key] = claim(m, pool / key, a.me)
            time.sleep(0.5)
        time.sleep(2)
    winners, problems = [], []
    for r in range(1, a.rounds + 1):
        folder = pool / ("r%02d" % r)
        info = folder / "claim" / "info.json"
        by = m.load(info)["by"] if info.is_file() else None
        winners.append(by or "nobody")
        leftovers = [x.name for x in folder.iterdir() if x.name.startswith(".")]
        if by is None or leftovers or (mine.get(folder.name) == "won") != (by == a.me) or \
                str(mine.get(folder.name, "")).startswith("error"):
            problems.append({"round": folder.name, "file_says": by, "i_got": mine.get(folder.name), "leftovers": leftovers})
    out = {"me": a.me, "rounds": a.rounds, "i_won": sum(1 for v in mine.values() if v == "won"),
           "winners": " ".join(winners), "problems": problems}
    if held:
        out["by_head_start_ms"] = {str(ms): " ".join(w for w, key in zip(winners, sorted(held)) if held[key] == ms)
                                   for ms in HEAD_START_MS}
    print(json.dumps(out, ensure_ascii=False))
    return 0 if not problems else 2


if __name__ == "__main__":
    sys.exit(main())
