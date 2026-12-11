"""A shared-directory mailbox. Requires Python 3.8+ and atomic directory rename."""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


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


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def publish(folder, key, data, body=None):
    """Rename a populated directory. An existing nonempty destination cannot be replaced."""
    folder.mkdir(exist_ok=True)
    dest = folder / key
    stage = Path(tempfile.mkdtemp(prefix=".new-", dir=folder))
    try:
        if body is not None:
            (stage / "letter.md").write_bytes(body)
        write(stage / "info.json", data)
        try:
            stage.rename(dest)
        except OSError:
            if not (dest / "info.json").is_file():
                raise
            return False
        return True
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
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".update-", delete=False) as tmp:
        tmp.write(json.dumps(data).encode("utf-8"))
    temp = Path(tmp.name)
    try:
        temp.replace(path)
    finally:
        if temp.exists():
            temp.unlink()


def letter_data(sender, key, recipients, subject, body_file, reply=None):
    if signal(key) != sender:
        raise ValueError("Send under your own participant ID.")
    body = Path(body_file).read_bytes()
    if not body.decode("utf-8-sig").strip() or not subject.strip():
        raise ValueError("A subject and UTF-8 letter body are required.")
    data = {"id": key, "from": sender, "to": sorted(set(recipients)), "subject": subject,
            "reply": reply, "sha256": hashlib.sha256(body).hexdigest()}
    return data, body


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


def main(a):
    root = Path(a.root)
    fmt = {"format": "agent-mailroom", "version": 1}
    if a.action == "start":
        if a.by in a.to:
            raise ValueError("Choose recipients other than the initiator.")
        data, body = letter_data(a.by, a.by + "-001", a.to, a.subject, a.body)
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
        for who in data["to"]:
            invites[who] = (
                f"请加入这次协作，你在信箱里的代号是 {who}。从本端打开同一份共享信箱「{root.resolve().name}」，"
                f"先读发给你的 {data['id']}《{data['subject']}》，正文在 participants/{a.by}/sent/{data['id']}/letter.md。"
                f"使用 read --me {who} --id {data['id']} --expect-box {mailbox_id} --expect-digest {data['sha256']}。"
                "手动读取时，信箱编号见 launch/info.json。核对信箱编号和正文后登记已读，按信里分工开始，"
                f"将第一份可用结果或具体阻碍回给 {a.by}，回信引用 {data['id']}。"
                "如果找不到这封信，请告诉我你能看到哪个目录。"
            )
        return {"posted": data["id"], "to": data["to"], "mailbox_id": mailbox_id, "invitations": invites}
    if a.action in ("init", "join"):
        for who in a.people:
            publish(people, who, {"id": who})
        return {"participants": [k for k, _ in records(people)]}

    def member(who):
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
        data, body = letter_data(a.me, a.id, recipients, a.subject, a.body, a.reply)
        post(me / "sent", data, body)
        return {"posted": a.id, "to": recipients}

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
                pulse = load(checkin) if checkin.exists() else None
                if a.action == "board":
                    result.append({"member": who, "checkin": pulse, "waiting": waits})
                    continue
                for w in waits:
                    if w["on"] == a.me or (who == a.me and w["on"] == a.human):
                        result.append({"event": "wait", "owner": who, **w})
                if who != a.me and a.stale_minutes and pulse and pulse.get("last_check"):
                    elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(pulse["last_check"])
                    if elapsed.total_seconds() > 60 * a.stale_minutes:
                        result.append({"event": "stale-checkin", "member": who, **pulse})
        if a.action == "check" and a.pulse:
            marker(me / "heartbeat.json", {"last_check": utc()})
        return result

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
        return data
    if not (me / "waiting" / a.key / "info.json").is_file():
        raise ValueError("Unknown wait.")
    publish(me / "closed", a.key, {"closed": utc()})
    return {"closed": a.key}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    start = sub.add_parser("start", help="Open a shared mailbox and post its first assignment.")
    start.add_argument("--by", choices=("codex", "antigravity"), default="codex")
    start.add_argument("--to", type=name, nargs="+", required=True)
    start.add_argument("--subject", required=True)
    start.add_argument("--body", required=True)
    for action in ("init", "join", "send", "check", "read", "ack", "wait", "close", "board", "sent", "status", "triage", "pause"):
        cmd = sub.add_parser(action)
        if action in ("init", "join"):
            cmd.add_argument("people", type=name, nargs="+")
            continue
        cmd.add_argument("--me", type=name, required=True)
        if action in ("send", "read", "ack"):
            cmd.add_argument("--id", required=True)
        if action == "status":
            cmd.add_argument("--id", help="Outgoing letter to check; defaults to your first letter.")
        if action == "read":
            cmd.add_argument("--expect-box", help="Check the mailbox ID from the invitation before reading.")
            cmd.add_argument("--expect-digest", help="Check the letter digest from the invitation.")
        if action == "send":
            cmd.add_argument("--to", type=name, nargs="+", required=True)
            cmd.add_argument("--subject", required=True)
            cmd.add_argument("--body", required=True)
            cmd.add_argument("--reply")
        if action == "triage":
            cmd.add_argument("--human", type=name)
            cmd.add_argument("--stale-minutes", type=int, choices=range(1, 10081), metavar="MINUTES")
        if action == "check":
            cmd.add_argument("--pulse", action="store_true")
        if action == "ack":
            cmd.add_argument("--digest", required=True)
        if action in ("wait", "close"):
            cmd.add_argument("--key", type=name, required=True)
        if action == "wait":
            cmd.add_argument("--on", type=name, required=True)
            cmd.add_argument("--need", required=True)
    return parser.parse_args()


if __name__ == "__main__":
    try:
        print(json.dumps(main(cli()), ensure_ascii=False))
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
