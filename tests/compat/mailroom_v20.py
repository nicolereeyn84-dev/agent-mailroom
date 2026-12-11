"""A shared-directory mailbox. Requires Python 3.8+ and atomic directory rename.

Script version 2.0. The mailbox format on disk is still {"format": "agent-mailroom", "version": 1}:
everything version 2 adds is an extra file or folder that version 1 scripts never look at, so old and
new scripts can work on the same mailbox. Changes from the 1.2 script are tagged "# v2:".
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


VERSION = "agent-mailroom 2.0 (mailbox format 1)"


def name(value):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", value) or re.fullmatch(
        r"con|prn|aux|nul|com[1-9]|lpt[1-9]", value
    ):
        raise argparse.ArgumentTypeError("Use a short, lowercase participant ID.")
    return value


def signal(value):
    sender, sep, number = value.rpartition("-")
    if not sep or not re.fullmatch(r"[0-9]{3,9}", number) or int(number) < 1:
        raise ValueError("Expected sender-001.")
    return name(sender)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def minutes_since(stamp):  # v2
    if not stamp:
        return None
    return int((datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds() // 60)


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    # v2: on Windows a file that is being replaced right now can refuse to open for a moment.
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * 2 ** attempt)


def publish(folder, key, data, body=None):
    """Rename a populated directory. An existing nonempty destination cannot be replaced."""
    folder.mkdir(exist_ok=True)
    dest = folder / key
    # v2: plain mkdir instead of tempfile.mkdtemp. On Windows with Python 3.12.4+ mkdtemp makes the
    # folder readable by its creator only, which would hide letters from other accounts on NTFS/SMB.
    stage = folder / (".new-" + uuid4().hex[:12])
    stage.mkdir()
    try:
        if body is not None:
            (stage / "letter.md").write_bytes(body)
        write(stage / "info.json", data)
        for attempt in range(6):
            try:
                stage.rename(dest)
                return True
            except OSError as exc:
                if (dest / "info.json").is_file():
                    return False
                # v2: seen once on local NTFS: "Access is denied" although the destination did not exist
                # (something else, probably a virus scanner, briefly held the fresh folder). Try again.
                if not isinstance(exc, PermissionError) or attempt == 5:
                    raise
                time.sleep(0.05 * 2 ** attempt)
    finally:
        if stage.exists():
            for item in stage.iterdir():
                item.unlink()
            stage.rmdir()


def records(folder):
    if folder.exists():
        for item in sorted(folder.iterdir()):
            if not item.name.startswith(".") and item.is_dir():
                yield item.name, load(item / "info.json")


def marker(path, data):
    path.parent.mkdir(exist_ok=True)
    temp = path.parent / (".update-" + uuid4().hex[:12])
    temp.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    try:
        # v2: retry. Measured on a VirtualBox mapped drive: about 1 replace in 100 fails with
        # "Access is denied" even with no other process touching the file.
        for attempt in range(6):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * 2 ** attempt)
    finally:
        if temp.exists():
            temp.unlink()


def letter_data(sender, key, recipients, subject, body, reply=None):  # v2: takes bytes, not a path
    if signal(key) != sender:
        raise ValueError("Send under your own participant ID.")
    if not body.decode("utf-8-sig").strip() or not subject.strip():
        raise ValueError("A subject and UTF-8 letter body are required.")
    data = {"id": key, "from": sender, "to": sorted(set(recipients)), "subject": subject,
            "reply": reply, "sha256": hashlib.sha256(body).hexdigest()}
    return data, body


def body_bytes(source):  # v2: "-" reads the letter body from standard input
    return sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()


def post(folder, data, body):
    key = data["id"]
    if not publish(folder, key, dict(data, sent=utc()), body):
        known = load(folder / key / "info.json")
        if any(known[k] != v for k, v in data.items()) or (folder / key / "letter.md").read_bytes() != body:
            raise ValueError("ID already has different content. Inspect the existing letter before continuing.")


def verified_body(folder, msg):
    body = (folder / "letter.md").read_bytes()
    if hashlib.sha256(body).hexdigest() != msg["sha256"]:
        raise ValueError(f"Letter {msg['id']} differs from its posted content.")
    return body.decode("utf-8-sig")


def delivery_status(peer, original):
    """Find one recipient's evidence visible from the sender's mailbox without acknowledging a reply."""
    if load(peer / "info.json").get("id") != peer.name:
        raise ValueError("Participant record does not match its directory.")
    ack = peer / "receipts" / original["id"] / "info.json"
    receipt = load(ack) if ack.exists() else None
    if receipt is not None and (receipt.get("sha256") != original["sha256"] or receipt.get("id") != original["id"]):
        raise ValueError(f"Receipt does not match {original['id']}.")
    replies = []
    for key, msg in records(peer / "sent"):
        if msg["reply"] != original["id"] or original["from"] not in msg["to"]:
            continue
        if msg["from"] != peer.name or msg["id"] != key or signal(key) != peer.name:
            raise ValueError(f"Reply {key} does not match its sender.")
        verified_body(peer / "sent" / key, msg)
        replies.append(key)
    state = "posted"
    if replies:
        state = "replied"
    elif receipt is not None:
        state = "read"
    return {"state": state, "read_at": receipt["read"] if receipt else None, "replies": replies}


# ---- v2 helpers: personal lanes (focus.json) and the shared task pool (pool/) ----

def focus_of(owner):
    path = owner / "focus.json"
    return load(path) if path.exists() else None


def pool_rows(root):
    """Every pool task with its state: open, claimed or done."""
    rows = []
    for key, task in records(root / "pool"):
        folder = root / "pool" / key
        claim = load(folder / "claim" / "info.json") if (folder / "claim" / "info.json").is_file() else None
        done = load(folder / "done" / "info.json") if (folder / "done" / "info.json").is_file() else None
        state = "done" if done else "claimed" if claim else "open"
        rows.append({"key": key, "title": task.get("title"), "detail": task.get("detail"), "by": task.get("by"),
                     "state": state, "claimed_by": claim["by"] if claim else None,
                     "result": done.get("result") if done else None})
    return rows


def last_letter(sent):
    mine = list(records(sent))
    return max(mine, key=lambda kv: int(kv[0].rpartition("-")[2])) if mine else (None, None)


def doctor(a, root, fmt):
    """v2: say in plain words what this side sees, so a broken setup can be reported in one paste."""
    report = {"script": VERSION, "python": sys.version.split()[0], "python_path": sys.executable,
              "output_encoding": getattr(sys.stdout, "encoding", None), "root": str(root),
              "root_full": str(root.resolve()), "me": a.me, "problems": []}
    bad = report["problems"].append
    if sys.version_info < (3, 8):
        bad("Python 版本太旧，需要 3.8 或更新。")
    if not root.is_dir():
        bad("这个路径不存在或不是文件夹。检查 --root（或 MAILROOM_ROOT）是不是你这台机器上的信箱路径。")
        return report
    mark = root / "format" / "info.json"
    if not mark.is_file() or load(mark) != fmt:
        bad("这个文件夹不是信箱（没有 format/info.json）。--root 要指到『信箱』文件夹本身，不是它的上一层。")
        return report
    launch = root / "launch" / "info.json"
    report["mailbox_id"] = load(launch).get("mailbox_id") if launch.is_file() else None
    report["participants"] = [k for k, _ in records(root / "participants")]
    if not a.me:
        bad("没有给出你的代号。加上 --me，或设置环境变量 MAILROOM_ME。")
    elif a.me not in report["participants"]:
        bad("信箱里没有登记代号 %s。已登记的有：%s。" % (a.me, "、".join(report["participants"]) or "无"))
    probe = root / (".doctor-" + uuid4().hex[:12])
    try:
        probe.mkdir()
        first = publish(probe, "a", {"n": 1})
        second = publish(probe, "a", {"n": 2})
        marker(probe / "m.json", {"n": 1})
        marker(probe / "m.json", {"n": 2})
        report["can_write"] = first and not second and load(probe / "m.json") == {"n": 2}
        if not report["can_write"]:
            bad("这个盘上的『先到先得』不可靠：同一个位置写进了两次。不要在这个盘上放信箱。")
    except OSError as exc:
        report["can_write"] = False
        bad("在信箱里写不进文件：%s。检查这个文件夹的写权限，或共享盘是不是只读。" % exc)
    finally:
        if probe.exists():
            for item in sorted(probe.rglob("*"), reverse=True):
                item.rmdir() if item.is_dir() else item.unlink()
            probe.rmdir()
    return report


def pulse(me, warnings=None):
    """v2: a heartbeat that cannot be written must not hide the mail that was just found."""
    try:
        marker(me / "heartbeat.json", {"last_check": utc()})
    except OSError as exc:
        text = "Heartbeat not updated this time: %s" % exc
        print(text, file=sys.stderr)
        if warnings is not None:
            warnings.append(text)


def main(a):
    if not a.root:  # v2
        raise ValueError("Give --root, or set MAILROOM_ROOT to this side's mailbox path.")
    root = Path(a.root)
    fmt = {"format": "agent-mailroom", "version": 1}
    if a.action == "doctor":
        return doctor(a, root, fmt)
    if a.action == "start":
        if a.by in a.to:
            raise ValueError("Choose recipients other than the initiator.")
        data, body = letter_data(a.by, a.by + "-001", a.to, a.subject, body_bytes(a.body))
    if a.action in ("init", "start"):
        root.mkdir(parents=True, exist_ok=True)
        if not (root / "format").exists() and any(root.iterdir()):
            raise ValueError("Choose an empty folder for a new mailbox.")
        publish(root, "format", fmt)
    if load(root / "format" / "info.json") != fmt:
        raise ValueError("Unsupported mailbox format.")
    people = root / "participants"
    if a.action == "start":
        sent = people / a.by / "sent"
        first = sent / data["id"] / "info.json"
        posted = first.is_file()
        if not posted and people.exists() and any(people.glob("*/sent/*/info.json")):
            raise ValueError("This mailbox already has correspondence. Check your inbox and continue with send.")
        if posted:
            post(sent, data, body)  # Check an existing v1.1 letter before adding a mailbox ID.
        launch = root / "launch" / "info.json"
        if not launch.exists():
            publish(root, "launch", {"mailbox_id": uuid4().hex, "letter": data})
        identity = load(launch)
        if identity["letter"] != data:
            raise ValueError("Another assignment owns this mailbox. Read its first letter before continuing.")
        mailbox_id = identity["mailbox_id"]
        if not posted:
            for who in [a.by] + data["to"]:
                publish(people, who, {"id": who})
            post(sent, data, body)
        invites = {}
        # v2: name the project folder too ("项目/信箱"); the mailbox folder alone is the same in every project.
        where = "/".join(p for p in (root.resolve().parent.name, root.resolve().name) if p)
        for who in data["to"]:
            invites[who] = (
                f"请加入这次协作，你在信箱里的代号是 {who}。共享信箱是「{where}」，在你这台机器上的路径可能和我这边不同。"
                f"先读发给你的 {data['id']}《{data['subject']}》。运行下面这条命令，只需把两处路径换成你这台机器上的："
                # v2: one command reads, checks and acknowledges.
                f"python \"【工具目录】/scripts/mailroom.py\" --root \"【{where} 的路径】\" read --me {who} --id {data['id']} "
                f"--expect-box {mailbox_id} --expect-digest {data['sha256']} --ack --text 。"
                "它会核对信箱和信的内容、显示正文并登记已读。"
                f"没有脚本时可以直接打开 participants/{a.by}/sent/{data['id']}/letter.md，信箱编号见 launch/info.json。"
                # v2: a follow-up letter may already be waiting (it happened in round 1).
                f"读完后把命令里 read 起的部分换成 check --me {who} 再运行一次，看有没有后续来信；然后按信里分工开始，"
                f"把第一份可用结果或具体阻碍回给 {a.by}，回信引用 {data['id']}。"
                "找不到这封信或命令报错时，运行 doctor 并把输出和你能看到的目录告诉我。"
            )
        return {"posted": data["id"], "to": data["to"], "mailbox_id": mailbox_id, "invitations": invites}
    if a.action in ("init", "join"):
        for who in a.people:
            publish(people, who, {"id": who})
        return {"participants": [k for k, _ in records(people)]}

    def member(who):
        if not who:  # v2
            raise ValueError("Give --me, or set MAILROOM_ME to your participant ID.")
        if not (people / who / "info.json").is_file():
            raise ValueError("Unknown participant: " + who)
        return people / who

    me = member(a.me)
    if a.action == "status":
        key = a.id or a.me + "-001"
        if signal(key) != a.me:
            raise ValueError("Check the delivery status of one of your own letters.")
        folder = me / "sent" / key
        original = load(folder / "info.json")
        if original["id"] != key or original["from"] != a.me:
            raise ValueError("The letter does not match its sender or ID.")
        verified_body(folder, original)
        rows = []
        for who in original["to"]:
            try:
                status = delivery_status(people / name(who), original)
            except (OSError, ValueError, KeyError, argparse.ArgumentTypeError) as exc:
                status = {"state": "unverified", "reason": str(exc)}
            rows.append({"recipient": who, **status})
        return {"letter": key, "recipients": rows}
    if a.action == "send":
        recipients = sorted(set(a.to))
        for who in recipients:
            member(who)
        if a.reply:
            sender = member(signal(a.reply))
            original = load(sender / "sent" / a.reply / "info.json")
            if a.me not in original["to"] and a.me != signal(a.reply):
                raise ValueError("Reply to a letter addressed to you.")
        raw = body_bytes(a.body)
        key = a.id
        if not key:
            # v2: number the letter automatically. Running the very same send again (a retry after a
            # timeout) lands on the letter that is already there instead of posting a duplicate.
            last_key, last = last_letter(me / "sent")
            key = "%s-%03d" % (a.me, int(last_key.rpartition("-")[2]) + 1 if last_key else 1)
            if last_key:
                probe, _ = letter_data(a.me, last_key, recipients, a.subject, raw, a.reply)
                if all(last.get(k) == v for k, v in probe.items()):
                    key = last_key
        data, body = letter_data(a.me, key, recipients, a.subject, raw, a.reply)
        post(me / "sent", data, body)
        return {"posted": key, "to": recipients}

    if a.action == "pause":
        marker(me / "heartbeat.json", {"paused": utc()})
        return {"monitoring_marker": "paused"}

    if a.action == "sent":
        return [dict(msg, read_by=[who for who in msg["to"]
                                   if (member(who) / "receipts" / key).is_dir()])
                for key, msg in records(me / "sent")]

    if a.action in ("check", "board", "triage"):
        result = []
        for who, _ in records(people):
            owner = member(who)
            if a.action == "check":
                for key, msg in records(owner / "sent"):
                    if a.me in msg["to"] and not (me / "receipts" / key).exists():
                        result.append({k: msg[k] for k in ("id", "subject", "from", "to", "reply")})
            else:
                checkin = owner / "heartbeat.json"
                waits = [v for k, v in records(owner / "waiting") if not (owner / "closed" / k).exists()]
                beat = load(checkin) if checkin.exists() else None
                if a.action == "board":
                    # v2: "focus" is an extra key; v1 readers of board output ignore it.
                    result.append({"member": who, "checkin": beat, "waiting": waits, "focus": focus_of(owner)})
                    continue
                for w in waits:
                    if w["on"] == a.me or (who == a.me and w["on"] == a.human):
                        result.append({"event": "wait", "owner": who, **w})
                if who != a.me and a.stale_minutes and beat and beat.get("last_check"):
                    elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(beat["last_check"])
                    if elapsed.total_seconds() > 60 * a.stale_minutes:
                        result.append({"event": "stale-checkin", "member": who, **beat})
        if a.action == "check" and a.pulse:
            pulse(me)
        return result

    if a.action == "sync":
        # v2: the one command to run after every small milestone, and the one a watchdog calls.
        out = {"unread": [], "waits_on_me": [], "my_open_waits": [], "for_human": [], "stale_peers": [], "todo": []}
        for who, _ in records(people):
            owner = member(who)
            for key, msg in records(owner / "sent"):
                if a.me in msg["to"] and not (me / "receipts" / key).exists():
                    out["unread"].append({k: msg[k] for k in ("id", "subject", "from", "reply")})
            for k, w in records(owner / "waiting"):
                if (owner / "closed" / k).exists():
                    continue
                if a.human and w["on"] == a.human:
                    out["for_human"].append({"owner": who, **w})  # everything the person has to decide
                if w["on"] == a.me:
                    out["waits_on_me"].append({"owner": who, **w})
                elif who == a.me:
                    out["my_open_waits"].append(w)
            beat = load(owner / "heartbeat.json") if (owner / "heartbeat.json").exists() else None
            if who != a.me and a.stale_minutes and beat and beat.get("last_check"):
                if minutes_since(beat["last_check"]) >= a.stale_minutes:
                    out["stale_peers"].append({"member": who, **beat})
        last_key, last = last_letter(me / "sent")
        quiet = minutes_since(last["sent"]) if last else None
        out["pool_open"] = [{"key": r["key"], "title": r["title"]} for r in pool_rows(root) if r["state"] == "open"]
        out["my_pool"] = [r["key"] for r in pool_rows(root) if r["state"] == "claimed" and r["claimed_by"] == a.me]
        out["me"] = {"focus": focus_of(me), "last_letter": last_key, "minutes_since_last_letter": quiet}
        for m in out["unread"]:
            out["todo"].append("读信并登记：%s《%s》（来自 %s）" % (m["id"], m["subject"], m["from"]))
        for w in out["waits_on_me"]:
            out["todo"].append("%s 在等你：%s" % (w["owner"], w["need"]))
        if a.nudge_minutes and (quiet is None or quiet >= a.nudge_minutes):
            out["todo"].append("你已 %s 分钟没发进展信，发一封短信说明现在做到哪了。"
                               % ("超过 %d" % a.nudge_minutes if quiet is None else quiet))
        if out["my_open_waits"]:
            lane = (out["me"]["focus"] or {}).get("on")
            if lane in (None, "main"):
                out["todo"].append("主线在等人：切到备胎任务，或从公共池认领一项（pool-claim）。")
        out["warnings"] = []
        pulse(me, out["warnings"])
        return out

    if a.action == "focus":  # v2: "what I am on now, and what I switch to when blocked"
        current = focus_of(me) or {"main": None, "backup": None, "on": None, "note": None}
        changed = {k: getattr(a, k) for k in ("main", "backup", "on", "note") if getattr(a, k) is not None}
        if changed:
            current.update(changed, updated=utc())
            marker(me / "focus.json", current)
        return current

    if a.action == "pool":  # v2
        return pool_rows(root)

    if a.action in ("pool-add", "pool-claim", "pool-done"):  # v2
        folder = root / "pool" / a.key
        if a.action == "pool-add":
            data = {"key": a.key, "title": a.title, "detail": a.detail, "by": a.me}
            if not publish(root / "pool", a.key, dict(data, added=utc())):
                old = load(folder / "info.json")
                if any(old.get(k) != v for k, v in data.items()):
                    raise ValueError("This key already names a different pool task. Use a new key.")
            return data
        if not (folder / "info.json").is_file():
            raise ValueError("Unknown pool task: " + a.key)
        if a.action == "pool-claim":
            # Same first-wins directory rename as letters: exactly one claimer succeeds.
            if not publish(folder, "claim", {"by": a.me, "at": utc()}):
                owner = load(folder / "claim" / "info.json")["by"]
                if owner != a.me:
                    raise ValueError("Already claimed by %s. Pick another task." % owner)
            return {"claimed": a.key, "by": a.me}
        claim = folder / "claim" / "info.json"
        if not claim.is_file() or load(claim)["by"] != a.me:
            raise ValueError("Claim this task before closing it.")
        publish(folder, "done", {"by": a.me, "at": utc(), "result": a.result})
        return {"done": a.key, "result": load(folder / "done" / "info.json").get("result")}

    if a.action in ("read", "ack"):
        if a.action == "read" and a.expect_box:
            launch = root / "launch" / "info.json"
            if not launch.is_file() or load(launch).get("mailbox_id") != a.expect_box:
                raise ValueError("Mailbox ID does not match the invitation. Check the shared path.")
        dest = member(signal(a.id)) / "sent" / a.id
        msg = load(dest / "info.json")
        if a.me not in msg["to"]:
            raise ValueError("Not addressed to this participant.")
        body = verified_body(dest, msg)
        digest = msg["sha256"]
        if a.action == "read":
            if a.expect_digest and a.expect_digest != digest:
                raise ValueError("Letter digest does not match the invitation. Check the letter ID.")
            if a.ack:  # v2: read and acknowledge in one step; the full body was verified just above
                publish(me / "receipts", a.id, {"id": a.id, "sha256": digest, "read": utc()})
                return dict(msg, body=body, acknowledged=True)
            return dict(msg, body=body)
        if a.digest != digest:
            raise ValueError("Use the digest returned by the successful read.")
        publish(me / "receipts", a.id, {"id": a.id, "sha256": digest, "read": utc()})
        return {"acknowledged": a.id}

    if a.action == "wait":
        member(a.on)
        data = {"key": a.key, "on": a.on, "need": a.need}
        if (me / "closed" / a.key).exists():
            raise ValueError("This wait is closed. Use a new key.")
        if not publish(me / "waiting", a.key, dict(data, since=utc())):
            old = load(me / "waiting" / a.key / "info.json")
            if any(old[k] != v for k, v in data.items()):
                raise ValueError("This key already describes a different wait.")
        # v2: registering a wait answers "so what do I do now?" in the same breath.
        mine = focus_of(me) or {}
        return dict(data, next={"backup": mine.get("backup"),
                                "pool_open": [r["key"] for r in pool_rows(root) if r["state"] == "open"]})
    if not (me / "waiting" / a.key / "info.json").is_file():
        raise ValueError("Unknown wait.")
    publish(me / "closed", a.key, {"closed": utc()})
    return {"closed": a.key}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    # v2: each side sets MAILROOM_ROOT / MAILROOM_ME once instead of repeating them in every command.
    parser.add_argument("--root", default=os.environ.get("MAILROOM_ROOT"))
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("start", help="Open a shared mailbox and post its first assignment.")
    start.add_argument("--by", type=name, default="codex")
    start.add_argument("--to", type=name, nargs="+", required=True)
    start.add_argument("--subject", required=True)
    start.add_argument("--body", required=True)
    for action in ("init", "join", "send", "check", "read", "ack", "wait", "close", "board", "sent", "status",
                   "triage", "pause", "sync", "focus", "pool", "pool-add", "pool-claim", "pool-done", "doctor"):
        cmd = sub.add_parser(action)
        if action in ("init", "join"):
            cmd.add_argument("people", type=name, nargs="+")
            continue
        cmd.add_argument("--me", type=name, default=os.environ.get("MAILROOM_ME"))
        if action in ("read", "ack"):
            cmd.add_argument("--id", required=True)
        if action == "send":
            cmd.add_argument("--id", help="Omit to use your next number.")
        if action == "status":
            cmd.add_argument("--id", help="Outgoing letter to check; defaults to your first letter.")
        if action == "read":
            cmd.add_argument("--expect-box", help="Check the mailbox ID from the invitation before reading.")
            cmd.add_argument("--expect-digest", help="Check the letter digest from the invitation.")
            cmd.add_argument("--ack", action="store_true", help="Register the receipt after a verified read.")
            cmd.add_argument("--text", action="store_true", help="Print the letter as plain text, not JSON.")
        if action == "send":
            cmd.add_argument("--to", type=name, nargs="+", required=True)
            cmd.add_argument("--subject", required=True)
            cmd.add_argument("--body", required=True, help="UTF-8 file, or - for standard input.")
            cmd.add_argument("--reply")
        if action in ("triage", "sync"):
            cmd.add_argument("--human", type=name)
            cmd.add_argument("--stale-minutes", type=int, choices=range(1, 10081), metavar="MINUTES")
        if action == "sync":
            cmd.add_argument("--nudge-minutes", type=int, choices=range(1, 10081), metavar="MINUTES",
                             help="Remind me when my last letter is older than this.")
        if action == "check":
            cmd.add_argument("--pulse", action="store_true")
        if action == "ack":
            cmd.add_argument("--digest", required=True)
        if action in ("wait", "close", "pool-add", "pool-claim", "pool-done"):
            cmd.add_argument("--key", type=name, required=True)
        if action == "wait":
            cmd.add_argument("--on", type=name, required=True)
            cmd.add_argument("--need", required=True)
        if action == "focus":
            cmd.add_argument("--main", help="My main task, in one line.")
            cmd.add_argument("--backup", help="What I switch to when the main task is blocked.")
            cmd.add_argument("--on", help="What I am doing right now: main, backup, pool:KEY or idle.")
            cmd.add_argument("--note")
        if action == "pool-add":
            cmd.add_argument("--title", required=True)
            cmd.add_argument("--detail", help="Shared relative path or one line of context.")
        if action == "pool-done":
            cmd.add_argument("--result", help="Shared relative path of the output, or the letter that reports it.")
    return parser.parse_args()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):  # v2: Chinese output must not depend on the console code page
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    try:
        args = cli()
        result = main(args)
        if args.action == "read" and args.text:  # v2: a letter a person or an agent can read as is
            print("%s《%s》 %s → %s  回复：%s  摘要：%s%s\n" % (
                result["id"], result["subject"], result["from"], "、".join(result["to"]),
                result["reply"] or "无", result["sha256"], "  [已登记已读]" if result.get("acknowledged") else ""))
            print(result["body"])
        else:
            print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
