"""A shared-directory mailbox. Requires Python 3.8+ and atomic directory rename.

Script version 2.1. The mailbox format on disk is still {"format": "agent-mailroom", "version": 1}:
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
from datetime import datetime, timezone, timedelta
from pathlib import Path, PureWindowsPath
from uuid import uuid4


VERSION = "agent-mailroom 2.1 (mailbox format 1)"


def artifact_file(root, value):
    project = root.resolve().parent
    relative = PureWindowsPath(value)
    if relative.anchor or ".." in relative.parts or ":" in value:
        raise ValueError("Use a shared project-relative artifact path.")
    path = project.joinpath(*relative.parts).resolve()
    if project not in path.parents or not path.is_file():
        raise ValueError("Missing or outside shared project: " + value)
    return path, path.relative_to(project).as_posix()


def artifact_hash(root, value):
    path, relative = artifact_file(root, value)

    def read_once():
        with path.open("rb") as source:
            before = os.fstat(source.fileno())
            digest = hashlib.sha256()
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        after = path.stat()
        # Omit st_dev/st_ino because shared filesystems (e.g. VirtualBox VBoxSF) can synthesize different inodes per handle.
        stable = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
        return digest.hexdigest(), stable

    full, stable = read_once()
    if not stable:
        second, _ = read_once()
        if second != full:
            raise ValueError("Artifact changed while hashing: " + relative)
        full = second
    return {"path": relative, "sha256": full, "short": full[:8]}


def expired(wait, now=None):
    return bool(wait.get("expires") and
                datetime.fromisoformat(wait["expires"]) <= (now or datetime.now(timezone.utc)))


def ttl_minutes(value):
    minutes = int(value)
    if not 1 <= minutes <= 525600:
        raise argparse.ArgumentTypeError("TTL must be 1 to 525600 minutes.")
    return minutes


def gate_of(root):
    launch = root / "launch" / "info.json"
    if not launch.exists():
        return None
    identity = load(launch)
    role = identity.get("hold_until")
    if not role or (root / "launch" / "released" / "info.json").is_file():
        return None
    for _, msg in records(root / "participants" / role / "sent"):
        if msg.get("input_ready"):
            return None
    return role


def gate_notice(role):
    return "当前处于接入核对期，等 %s 发出核心输入就绪后再开主稿。" % role


def concise(value, limit):
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def correction_excerpt(root, msg):
    """Quote one sentence from a flagged letter; leave interpretation to the reader."""
    folder = root / "participants" / msg["from"] / "sent" / msg["id"]
    body = verified_body(folder, msg)
    parts = [s.strip(" #*\t") for s in re.split(r"[。！？\n]", body)]
    parts = [s for s in parts if len(s) >= 12 and s not in msg["subject"] and
             not re.search("主题|回哪封|希望谁|要用户决定", s)]
    cues = ("实测", "不能", "而非", "不是", "改成", "改为", "反推", "缺少", "被拒", "原因待查", "可能", "误差")
    def value(s):
        return sum(cue in s for cue in cues)
    best = max(parts, key=value, default="")
    return concise(best, 93) if value(best) else ""


def digest_text(root, human, cursor, now):
    """The only optional write is the consumer's external checkpoint."""
    launch = root / "launch" / "info.json"
    identity = load(launch)["mailbox_id"] if launch.is_file() else str(root.resolve())
    path = Path(cursor).resolve() if cursor else None
    if path and (path == root.resolve() or root.resolve() in path.parents):
        raise ValueError("Keep the digest cursor outside the mailbox.")
    previous = {}
    if path and path.exists():
        previous = load(path)
        if (not isinstance(previous, dict) or previous.get("protocol") != "digest-1" or
            previous.get("box") != identity or previous.get("human") != human):
            raise ValueError("Cursor belongs to a different consumer or mailbox.")
    people = root / "participants"
    members = [k for k, _ in records(people)]
    mail = []
    waits = {}
    lag = {}
    cached = previous.get("headers", {})
    for who in members:
        owner = people / who
        sent = owner / "sent"
        if sent.exists():
            for folder in sent.iterdir():
                if not folder.name.startswith(".") and folder.is_dir():
                    known = cached.get(folder.name)
                    msg = known if known is not None else load(folder / "info.json")
                    if msg["id"] != folder.name or msg["from"] != who or signal(folder.name) != who:
                        raise ValueError("Letter header does not match its directory.")
                    mail.append(msg)
        for k, w in records(owner / "waiting"):
            if w["on"] != human:
                continue
            key = who + "/" + k
            closed = owner / "closed" / k / "info.json"
            if closed.is_file():
                was_ttl = w.get("expires") and load(closed).get("reason") == "ttl"
                state = "过期" if was_ttl else "已结"
            else:
                state = "过期" if expired(w, now) else "待答"
            waits[key] = (state, w)
    mail.sort(key=lambda v: (datetime.fromisoformat(v["sent"]), v["id"]))
    for who in members:
        if who == human:
            continue
        if not any(m["from"] == who for m in mail) and not any((people / who / "receipts").glob("*/info.json")):
            continue  # Launch status owns the never-joined case.
        unseen = [m for m in mail if who in m["to"] and not (people / who / "receipts" / m["id"]).is_dir()]
        if len(unseen) >= 3 and (now - datetime.fromisoformat(unseen[0]["sent"])).total_seconds() >= 600:
            lag[who] = len(unseen)
    seen = set(previous.get("letters", []))
    fresh = [m for m in mail if m["id"] not in seen]
    lines = []
    if fresh:
        lines.append("新增 %d 封，累计 %d 封。" % (len(fresh), len(mail)))
        # Subjects are authors' own claims. Select change/correction/delivery signals;
        # use the latest subject as a fallback. Never report a keyword hit as an alarm.
        noteworthy = re.compile(r"纠正|更正|暂停|撤下|错|配反|过满|差.*%|偏差|混淆|不能说|应改|原因待查|封版|收尾|最终")
        selected = [m for m in fresh if noteworthy.search(m["subject"])] or fresh[-1:]
        correction = re.compile(r"错|配反|过满|混淆|不能说|应改|原因待查")
        selected.sort(key=lambda m: (bool(correction.search(m["subject"])), datetime.fromisoformat(m["sent"])), reverse=True)
        parts = []
        for msg in selected[:4]:
            label = msg["id"] + " " + concise(msg["subject"], 60)
            if correction.search(msg["subject"]):
                quote = correction_excerpt(root, msg)
                if quote:
                    label += "〔" + quote + "〕"
            parts.append(label)
        if len(selected)>4:
            parts.append("另%d项" % (len(selected)-4))
        lines.append("信件：" + " ｜ ".join(parts))
    before = previous.get("waits", {})
    changes = []
    for k, (state,w) in waits.items():
        if state == before.get(k):
            continue
        if state == "待答":
            detail = concise(w["need"], 68)
            if w.get("default"):
                detail += "（默认 " + concise(w["default"], 24) + "）"
            changes.append(k + " " + detail)
        elif k in before or previous:
            changes.append(k + " " + state)
    if changes:
        lines.append("拍板变动：" + " ｜ ".join(changes))
    active = set(previous.get("lag", []))
    changes = [who + " 积压 %d 封，最早已等至少10分钟" % lag[who] for who in sorted(set(lag)-active)]
    changes.extend(who + " 积压已降到提醒线以下" for who in sorted(active-set(lag)))
    if changes:
        lines.append("积压变动：" + " ｜ ".join(changes))
    role = gate_of(root)
    if role != previous.get("gate"):
        lines.append(gate_notice(role) if role else "开工闸门已放行。")
    state = {"protocol":"digest-1", "box":identity, "human":human, "letters":[m["id"] for m in mail],
             "headers":{m["id"]:{k:m[k] for k in ("id","from","to","sent","subject","sha256")} for m in mail},
             "waits":{k:v[0] for k,v in waits.items()}, "lag":sorted(lag), "gate":role}
    if path and state != previous:
        marker(path, state)
    return "\n".join(lines) or "NO_CHANGE"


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
        optional = ("artifacts", "input_ready")
        if (any(known.get(k) != v for k, v in data.items()) or
            any(known.get(k) != data.get(k) for k in optional) or
            (folder / key / "letter.md").read_bytes() != body):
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
        if a.hold_until and a.hold_until not in [a.by] + a.to:
            raise ValueError("Gate role must participate in the launch.")
        data, body = letter_data(a.by, a.by + "-001", a.to, a.subject, body_bytes(a.body))
    if a.action in ("init", "start"):
        root.mkdir(parents=True, exist_ok=True)
        if not (root / "format").exists() and any(root.iterdir()):
            raise ValueError("Choose an empty folder for a new mailbox.")
        publish(root, "format", fmt)
    if load(root / "format" / "info.json") != fmt:
        raise ValueError("Unsupported mailbox format.")
    if a.action == "digest":
        return digest_text(root, a.human, a.cursor, datetime.now(timezone.utc))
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
            extra = {"hold_until": a.hold_until} if a.hold_until else {}
            publish(root, "launch", {"mailbox_id": uuid4().hex, "letter": data, **extra})
        identity = load(launch)
        if a.hold_until and a.hold_until != identity.get("hold_until"):
            raise ValueError("Existing launch has a different gate.")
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
        result = {"posted": data["id"], "to": data["to"], "mailbox_id": mailbox_id, "invitations": invites}
        if identity.get("hold_until"):
            role = gate_of(root)
            result["hold_until"] = role
            if role:
                for who in invites:
                    invites[who] += " " + gate_notice(role)
        return result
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
    if a.action == "release":
        launch = load(root / "launch" / "info.json")
        if not launch.get("hold_until") or a.me not in (launch["hold_until"], launch["letter"]["from"]):
            raise ValueError("Only the gate role or initiator can release an existing gate.")
        publish(root / "launch", "released", {"by": a.me, "at": utc()})
        return {"released": True}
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
        extras = {}
        if a.attach:
            items = [artifact_hash(root, arg) for arg in a.attach]
            extras["artifacts"] = sorted({v["path"]: v for v in items}.values(), key=lambda v: v["path"])
        if a.input_ready:
            launch = root / "launch" / "info.json"
            if not launch.exists() or load(launch).get("hold_until") != a.me:
                raise ValueError("Only the designated input role may mark its letter ready.")
            extras["input_ready"] = True
        key = a.id
        if not key:
            # v2: number the letter automatically. Running the very same send again (a retry after a
            # timeout) lands on the letter that is already there instead of posting a duplicate.
            last_key, last = last_letter(me / "sent")
            key = "%s-%03d" % (a.me, int(last_key.rpartition("-")[2]) + 1 if last_key else 1)
            if last_key:
                probe, _ = letter_data(a.me, last_key, recipients, a.subject, raw, a.reply)
                if (all(last.get(k) == v for k, v in probe.items()) and
                    all(last.get(k) == extras.get(k) for k in ("artifacts", "input_ready"))):
                    key = last_key
        data, body = letter_data(a.me, key, recipients, a.subject, raw, a.reply)
        data.update(extras)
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
                waits = [v for k, v in records(owner / "waiting")
                         if not (owner / "closed" / k).exists() and not expired(v)]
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
                if expired(w):
                    if publish(owner / "closed", k, {"closed": utc(), "reason": "ttl", "expires": w["expires"]}):
                        out.setdefault("expired", []).append({"owner": who, **w})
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
            if not w.get("default"):
                out["todo"].append("%s 在等你：%s" % (w["owner"], w["need"]))
        if a.nudge_minutes and (quiet is None or quiet >= a.nudge_minutes):
            out["todo"].append("你已 %s 分钟没发进展信，发一封短信说明现在做到哪了。"
                               % ("超过 %d" % a.nudge_minutes if quiet is None else quiet))
        if any(not w.get("default") for w in out["my_open_waits"]):
            lane = (out["me"]["focus"] or {}).get("on")
            if lane in (None, "main"):
                out["todo"].append("主线在等人：切到备胎任务，或从公共池认领一项（pool-claim）。")
        out["warnings"] = []
        role = gate_of(root)
        if role:
            out["hold_until"] = role
            out["todo"].append(gate_notice(role))
        pulse(me, out["warnings"])
        return out

    if a.action == "focus":  # v2: "what I am on now, and what I switch to when blocked"
        current = focus_of(me) or {"main": None, "backup": None, "on": None, "note": None}
        changed = {k: getattr(a, k) for k in ("main", "backup", "on", "note") if getattr(a, k) is not None}
        if changed:
            current.update(changed, updated=utc())
            marker(me / "focus.json", current)
        if a.on is not None and a.on not in ("main", "backup", "idle") and not re.fullmatch(r"pool:[a-z][a-z0-9-]{0,31}", a.on):
            return dict(current, warnings=["已保留原文。推荐 main、backup、idle 或 pool:任务代号。"])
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
            if a.verify:
                checks = []
                for entry in msg.get("artifacts", []):
                    try:
                        actual = artifact_hash(root, entry["path"])["sha256"]
                        state = "match" if actual == entry["sha256"] else "changed"
                    except (OSError, ValueError) as exc:
                        actual, state = None, "unavailable: " + str(exc)
                    checks.append({"path": entry["path"], "state": state, "actual": actual})
                msg["artifact_checks"] = checks
            launch = root / "launch" / "info.json"
            if msg["id"].endswith("-001") and launch.exists():
                identity = load(launch)
                if identity.get("hold_until") and identity["letter"]["id"] == msg["id"]:
                    msg["hold_until"] = gate_of(root)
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
        if a.default:
            data["default"] = a.default
        if a.ttl is not None:
            data["ttl"] = a.ttl
        if (me / "closed" / a.key).exists():
            raise ValueError("This wait is closed. Use a new key.")
        since = utc()
        stored = dict(data, since=since)
        if a.ttl is not None:
            stored["expires"] = (datetime.fromisoformat(since) + timedelta(minutes=a.ttl)).isoformat()
        if not publish(me / "waiting", a.key, stored):
            old = load(me / "waiting" / a.key / "info.json")
            if any(old.get(k) != v for k, v in data.items()) or any(old.get(k) != data.get(k) for k in ("default", "ttl")):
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
    start.add_argument("--hold-until", type=name)
    digest = sub.add_parser("digest", help="Show incremental changes and outstanding human decisions.")
    digest.add_argument("--human", type=name, default="owner")
    digest.add_argument("--cursor", "--since-state", dest="cursor")
    digest.add_argument("--format", choices=["text"], default="text")
    for action in ("init", "join", "send", "check", "read", "ack", "wait", "close", "board", "sent", "status",
                   "triage", "pause", "sync", "focus", "pool", "pool-add", "pool-claim", "pool-done", "doctor", "release"):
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
            cmd.add_argument("--verify", action="store_true", help="Compare all recorded artifact hashes with disk.")
            cmd.add_argument("--expect-box", help="Check the mailbox ID from the invitation before reading.")
            cmd.add_argument("--expect-digest", help="Check the letter digest from the invitation.")
            cmd.add_argument("--ack", action="store_true", help="Register the receipt after a verified read.")
            cmd.add_argument("--text", action="store_true", help="Print the letter as plain text, not JSON.")
        if action == "send":
            cmd.add_argument("--to", type=name, nargs="+", required=True)
            cmd.add_argument("--attach", action="append", help="Shared project-relative artifact. Repeatable.")
            cmd.add_argument("--input-ready", action="store_true", help="Designated role confirms formal input in this letter.")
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
            cmd.add_argument("--default")
            cmd.add_argument("--ttl", type=ttl_minutes, metavar="MINUTES")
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
        if args.action == "digest":
            print(result)
        elif args.action == "read" and args.text:  # v2: a letter a person or an agent can read as is
            print("%s《%s》 %s → %s  回复：%s  摘要：%s%s\n" % (
                result["id"], result["subject"], result["from"], "、".join(result["to"]),
                result["reply"] or "无", result["sha256"], "  [已登记已读]" if result.get("acknowledged") else ""))
            print(result["body"])
            if result.get("hold_until"):
                print(gate_notice(result["hold_until"]))
            for entry in result.get("artifacts", []):
                print("附件 %s  SHA-256 %s" % (entry["path"], entry["short"]))
            for check in result.get("artifact_checks", []):
                print("%s  %s" % (check["path"], check["state"]))
        else:
            print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
