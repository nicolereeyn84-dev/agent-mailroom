"""A shared-directory mailbox. Requires Python 3.8+ and atomic directory rename.

Script version 2.6. The mailbox format on disk is still {"format": "agent-mailroom", "version": 1}:
everything v2.x adds is an extra file or folder that v1 scripts never look at, so old and
new scripts can work on the same mailbox.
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


VERSION = "agent-mailroom 2.6 (mailbox format 1)"
PRIORITY_TIERS = ("blocking", "timed", "normal", "low")
REPLY_MODES = ("tower", "window")
MILESTONE_STATUSES = ("todo", "active", "blocked", "done")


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


def mailbox_id_of(root):
    """v2.3: both start (launch/info.json) and init (identity/info.json) carry a mailbox_id."""
    launch = root / "launch" / "info.json"
    if launch.is_file():
        return load(launch).get("mailbox_id")
    ident = root / "identity" / "info.json"
    if ident.is_file():
        return load(ident).get("mailbox_id")
    return None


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


def owner_gate_banner(action):
    return "【非授权口令 · 需用户当面确认：%s】" % action


def concise(value, limit):
    value = " ".join(str(value).split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def extra_cc_for(root, sender, key):
    """v2.3: immutable supplemental CC records under participants/<sender>/cc/<id>/<peer>/info.json."""
    folder = root / "participants" / sender / "cc" / key
    return [peer for peer, _ in records(folder)]


def all_recipients(root, msg):
    return sorted(set(msg.get("to", [])) | set(extra_cc_for(root, msg["from"], msg["id"])))


def current_pin(root):
    path = root / "pin" / "info.json"
    return load(path) if path.is_file() else None


def rollcall(root):
    pin = current_pin(root)
    rows = []
    for who, _ in records(root / "participants"):
        participant = root / "participants" / who
        alias = (alias_of(participant) or {}).get("name")
        receipt = participant / "receipts" / pin["id"] / "info.json" if pin else None
        pin_read = False
        if receipt and receipt.is_file():
            rec = load(receipt)
            pin_read = rec.get("id") == pin["id"] and rec.get("sha256") == pin["sha256"]
        sent = sum(1 for _ in records(participant / "sent"))
        missing = [label for condition, label in
                   ((alias and alias.strip(), "昵称"), (pin_read, "置顶回执"), (sent, "发信")) if not condition]
        rows.append({"member": who, "alias": alias, "pin_read": pin_read, "sent": sent,
                     "ready": not missing, "missing": missing})
    return {"pin": pin["id"] if pin else None, "members": rows}


def load_scopes(root):
    """v2.3: combine optional legacy scopes/info.json with per-member atomic scopes/<member>/info.json."""
    scopes = {}
    legacy = root / "scopes" / "info.json"
    if legacy.is_file():
        data = load(legacy)
        if isinstance(data, dict):
            scopes.update(data)
    for who, entry in records(root / "scopes"):
        prefixes = entry.get("prefixes")
        if prefixes:
            scopes[who] = prefixes
        else:
            scopes.pop(who, None)
    return scopes


def scan_mail_and_overlays(root, members):
    """Collect all letters plus superseded and resolved-human overlays in one pass."""
    people = root / "participants"
    mail = []
    human_done = set()
    for who in members:
        owner = people / who
        for key, msg in records(owner / "sent"):
            if msg["id"] != key or msg["from"] != who or signal(key) != who:
                raise ValueError("Letter header does not match its directory.")
            mail.append(msg)
        for key, _ in records(owner / "human_done"):
            human_done.add(key)
    mail.sort(key=lambda v: (datetime.fromisoformat(v["sent"]), v["id"]))
    superseded_by = {}
    for msg in mail:
        for old in msg.get("supersedes") or []:
            superseded_by[old] = msg["id"]
            human_done.add(old)
        for old in msg.get("resolves") or []:
            human_done.add(old)
    return mail, superseded_by, human_done


def member_activity_iso(root, who, mail=None):
    """v2.4: latest real activity timestamp (heartbeat.last_check, sent, receipt, or active focus) respecting pause."""
    owner = root / "participants" / who
    hb_path = owner / "heartbeat.json"
    hb = load(hb_path) if hb_path.is_file() else None
    paused_at = hb.get("paused") if hb else None
    unpause_candidates = []
    if hb and hb.get("last_check"):
        unpause_candidates.append(hb["last_check"])
    if mail is not None:
        for m in mail:
            if m["from"] == who and m.get("sent"):
                unpause_candidates.append(m["sent"])
    else:
        for _, m in records(owner / "sent"):
            if m.get("sent"):
                unpause_candidates.append(m["sent"])
    for _, r in records(owner / "receipts"):
        if r.get("read"):
            unpause_candidates.append(r["read"])
    foc = focus_of(owner)
    focus_updated = foc.get("updated") if foc and foc.get("updated") else None
    focus_on = (foc.get("on") or "").strip().lower() if foc else ""
    # Updating focus to a working lane (not idle/done) wakes the member; updating an idle note never clears pause.
    if focus_updated and focus_on not in ("idle", "done"):
        unpause_candidates.append(focus_updated)
    latest_unpause = max(unpause_candidates, key=lambda s: datetime.fromisoformat(s)) if unpause_candidates else None
    is_paused = bool(paused_at and (latest_unpause is None or datetime.fromisoformat(paused_at) >= datetime.fromisoformat(latest_unpause)))
    all_candidates = list(unpause_candidates)
    if focus_updated and not is_paused:
        all_candidates.append(focus_updated)
    latest = max(all_candidates, key=lambda s: datetime.fromisoformat(s)) if all_candidates else None
    return latest, is_paused, hb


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


def digest_text(root, human, cursor, now, recipient=None):
    """The only optional write is the consumer's external checkpoint."""
    identity = mailbox_id_of(root) or str(root.resolve())
    path = Path(cursor).resolve() if cursor else None
    if path and (path == root.resolve() or root.resolve() in path.parents):
        raise ValueError("Keep the digest cursor outside the mailbox.")
    previous = {}
    if path and path.exists():
        previous = load(path)
        if (not isinstance(previous, dict) or previous.get("protocol") != "digest-1" or
            previous.get("box") != identity or previous.get("human") != human or
            previous.get("recipient") != recipient):
            raise ValueError("Cursor belongs to a different consumer or mailbox.")
    people = root / "participants"
    members = [k for k, _ in records(people)]
    if recipient and recipient not in members:
        raise ValueError("Unknown participant: " + recipient)
    mail = []
    waits = {}
    lag = {}
    human_done = set()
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
                    if recipient is None or recipient in all_recipients(root, msg):
                        mail.append(msg)
        for k, _ in records(owner / "human_done"):
            human_done.add(k)
        for k, w in records(owner / "waiting"):
            if w["on"] != (recipient or human):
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
    superseded_by = {}
    for m in mail:
        for old in m.get("supersedes") or []:
            superseded_by[old] = m["id"]
            human_done.add(old)
        for old in m.get("resolves") or []:
            human_done.add(old)
    # v2.3: fold send --need-human items into the unified human decision queue
    for m in mail:
        nh = m.get("need_human")
        if not nh:
            continue
        items = nh if isinstance(nh, list) else [nh]
        key = m["from"] + "/human:" + m["id"]
        state = "已结" if m["id"] in human_done else "待答"
        waits[key] = (state, {"need": "；".join(items), "on": human, "letter": m["id"]})
    # v2.3: compute active member count (excluding human) using real activity
    peers = [recipient] if recipient else [who for who in members if who != human]
    active_peers = []
    for who in peers:
        last_iso, is_paused, _ = member_activity_iso(root, who, mail)
        if not is_paused and last_iso and (now - datetime.fromisoformat(last_iso)).total_seconds() <= 900:
            active_peers.append(who)
        if not any(m["from"] == who for m in mail) and not any((people / who / "receipts").glob("*/info.json")):
            continue  # Launch status owns the never-joined case.
        unseen = [m for m in mail if who in all_recipients(root, m)
                  and m["id"] not in superseded_by
                  and not (people / who / "receipts" / m["id"]).is_dir()]
        if len(unseen) >= 3 and (now - datetime.fromisoformat(unseen[0]["sent"])).total_seconds() >= 600:
            lag[who] = len(unseen)
    seen = set(previous.get("letters", []))
    fresh = [m for m in mail if m["id"] not in seen]
    lines = []
    if fresh:
        lines.append("新增 %d 封，累计 %d 封。" % (len(fresh), len(mail)))
        # v2.3: always include the latest letter + noteworthy letters, and list remaining IDs so nothing is silently hidden.
        noteworthy = re.compile(r"纠正|更正|暂停|撤下|错|配反|过满|差.*%|偏差|混淆|不能说|应改|原因待查|封版|收尾|最终")
        correction = re.compile(r"错|配反|过满|混淆|不能说|应改|原因待查")
        latest = fresh[-1]
        flagged = [m for m in fresh if m["id"] != latest["id"] and (noteworthy.search(m["subject"]) or m.get("need_human") or m.get("gate_owner"))]
        flagged.sort(key=lambda m: (bool(correction.search(m["subject"])), datetime.fromisoformat(m["sent"])), reverse=True)
        selected = [latest] + flagged[:3]
        parts = []
        shown_ids = set()
        for msg in selected:
            shown_ids.add(msg["id"])
            label = msg["id"] + " " + concise(msg["subject"], 60)
            if msg.get("gate_owner"):
                label += "〔需当面确认：" + concise(msg["gate_owner"], 24) + "〕"
            elif correction.search(msg["subject"]):
                quote = correction_excerpt(root, msg)
                if quote:
                    label += "〔" + quote + "〕"
            parts.append(label)
        lines.append("信件：" + " ｜ ".join(parts))
        rest = [m["id"] for m in fresh if m["id"] not in shown_ids]
        if rest:
            lines.append("其余新信：" + "、".join(rest[:10]) + (" 等共%d封" % len(rest) if len(rest) > 10 else ""))
        if peers:
            active_str = "、".join(active_peers) if active_peers else "无"
            lines.append("活跃端：%d/%d（%s）" % (len(active_peers), len(peers), active_str))
    before = previous.get("waits", {})
    changes = []
    for k, (state, w) in waits.items():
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
    changes = [who + " 积压 %d 封，最早已等至少10分钟" % lag[who] for who in sorted(set(lag) - active)]
    changes.extend(who + " 积压已降到提醒线以下" for who in sorted(active - set(lag)))
    if changes:
        lines.append("积压变动：" + " ｜ ".join(changes))
    role = gate_of(root) if recipient is None else None
    if role != previous.get("gate"):
        lines.append(gate_notice(role) if role else "开工闸门已放行。")
    hdr_keys = ("id", "from", "to", "sent", "subject", "sha256", "need_human", "gate_owner", "supersedes", "resolves")
    state = {"protocol": "digest-1", "box": identity, "human": human, "letters": [m["id"] for m in mail],
             "headers": {m["id"]: {k: m[k] for k in hdr_keys if k in m} for m in mail},
             "waits": {k: v[0] for k, v in waits.items()}, "lag": sorted(lag), "gate": role}
    if recipient:
        state["recipient"] = recipient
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


def is_legacy_ref(value):
    return bool(value and value.startswith("legacy:") and len(value) > 7 and not any(c.isspace() for c in value))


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
    folder.mkdir(parents=True, exist_ok=True)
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
                info = item / "info.json"
                if info.is_file():
                    yield item.name, load(info)


def marker(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / (".update-" + uuid4().hex[:12])
    temp.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    try:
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


OPTIONAL_SEND_FIELDS = ("artifacts", "input_ready", "need_human", "gate_owner", "supersedes", "resolves", "priority", "due", "done", "via", "important")


def post(folder, data, body):
    """Atomic publish of a letter; returns True if newly created, False if identical retry."""
    key = data["id"]
    if not publish(folder, key, dict(data, sent=utc()), body):
        known = load(folder / key / "info.json")
        if (any(known.get(k) != v for k, v in data.items()) or
            any(known.get(k) != data.get(k) for k in OPTIONAL_SEND_FIELDS) or
            (folder / key / "letter.md").read_bytes() != body):
            raise ValueError("ID already has different content. Inspect the existing letter before continuing.")
        return False
    return True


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


# ---- v2/v2.3 helpers: focus, pool, invitations, env probe, scorecard, legacy index ----

def focus_of(owner):
    path = owner / "focus.json"
    return load(path) if path.exists() else None


def quota_of(owner):
    path = owner / "quota.json"
    return load(path) if path.exists() else None


def alias_of(owner):
    path = owner / "alias.json"
    return load(path) if path.exists() else None


def due_iso(value):
    """Validate and normalize --due (ISO datetime or YYYY-MM-DD[ HH:MM]); attach local tz when omitted."""
    text = (value or "").strip()
    if not text:
        raise argparse.ArgumentTypeError("Empty --due value.")
    norm = text.replace(" ", "T")
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        if len(norm) == 10:
            dt = datetime.fromisoformat(norm + "T23:59:59")
        else:
            dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use ISO date/time for --due (e.g. 2026-12-07T18:00 or 2026-12-07): " + text) from exc
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="seconds")


def due_or_label(value):
    """Accept ISO date/time (normalized with tz for countdown) OR short readable gate text (e.g. '开群以前')."""
    text = (value or "").strip()
    if not text:
        return ""
    try:
        return due_iso(text)
    except argparse.ArgumentTypeError:
        return concise(text, 32)


def parse_after_keys(value, self_key):
    """Parse comma-separated milestone keys for roadmap --after; empty string clears."""
    raw = (value or "").strip()
    if not raw:
        return []
    out = []
    seen = set()
    for part in raw.split(","):
        k = part.strip()
        if not k:
            continue
        k = name(k)
        if k == self_key:
            raise ValueError("A milestone cannot depend on itself: " + k)
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def check_after_acyclic(milestones, start_key, new_after):
    """Reject any cycle of arbitrary length in milestone after dependencies."""
    graph = {m.get("key"): list(m.get("after") or []) for m in milestones if m.get("key")}
    graph[start_key] = list(new_after)
    visited = set()
    stack = list(new_after)
    while stack:
        cur = stack.pop()
        if cur == start_key:
            raise ValueError("Circular dependency detected in --after involving: " + start_key)
        if cur in visited:
            continue
        visited.add(cur)
        stack.extend(graph.get(cur, ()))


class DirLock:
    """Cross-process atomic filesystem lock using os.mkdir (safe on NTFS, ext4, VBoxSF)."""
    def __init__(self, target_dir: Path, timeout_s: float = 5.0, stale_s: float = 15.0):
        self.parent = Path(target_dir)
        self.lock_dir = self.parent / ".lock"
        self.timeout_s = timeout_s
        self.stale_s = stale_s

    def __enter__(self):
        self.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_s
        while True:
            try:
                os.mkdir(self.lock_dir)
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.lock_dir.stat().st_mtime
                    if age > self.stale_s:
                        os.rmdir(self.lock_dir)
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for lock: " + str(self.lock_dir))
                time.sleep(0.015)

    def __exit__(self, exc_type, exc, tb):
        try:
            os.rmdir(self.lock_dir)
        except OSError:
            pass


def parse_step_specs(raw_steps, root):
    """Validate --step KEY=STATUS pairs before posting mail."""
    if not raw_steps:
        return []
    cur = roadmap_of(root)
    if not cur or not cur.get("milestones"):
        raise ValueError("Cannot use --step: roadmap has no milestones yet.")
    by_key = {m.get("key"): m for m in cur.get("milestones") or []}
    parsed = []
    for item in raw_steps:
        if "=" not in item:
            raise ValueError("Use KEY=STATUS for --step (e.g. --step b5=done): " + item)
        k, st = item.split("=", 1)
        k, st = name(k.strip()), st.strip().lower()
        if st not in MILESTONE_STATUSES:
            raise ValueError("Invalid milestone status '%s' (choose %s)." % (st, "/".join(MILESTONE_STATUSES)))
        if k not in by_key:
            raise ValueError("Unknown milestone key in --step: " + k)
        parsed.append((k, st))
    return parsed


def apply_roadmap_steps(root, actor, parsed_steps, expected_revs=None):
    if not parsed_steps:
        return []
    with DirLock(root / "roadmap"):
        cur = roadmap_of(root)
        if not cur or not cur.get("milestones"):
            raise ValueError("Cannot use --step: roadmap has no milestones yet.")
        milestones = list(cur.get("milestones") or [])
        idx_map = {m.get("key"): i for i, m in enumerate(milestones)}
        updated = []
        changed = False
        now_iso = utc()
        for k, st in parsed_steps:
            if k not in idx_map:
                raise ValueError("Unknown milestone key in --step: " + k)
            i = idx_map[k]
            row = dict(milestones[i])
            cur_rev = int(row.get("rev") or 0)
            # CAS guard on retry: only apply if milestone rev still equals pre-send baseline rev.
            if expected_revs is not None and k in expected_revs and cur_rev != expected_revs[k]:
                continue
            row["status"] = st
            row["updated"] = now_iso
            row["rev"] = cur_rev + 1
            milestones[i] = row
            updated.append(f"{k}={st}")
            changed = True
        if changed:
            cur["milestones"] = milestones
            cur["updated"] = now_iso
            cur["updated_by"] = actor
            marker(root / "roadmap" / "info.json", cur)
        return updated


def commit_inbox_receipts(root, me_id, ack_targets, no_pulse=False):
    """Phase-2 commit: write receipts and heartbeat ONLY after content was verified and delivered."""
    me = root / "participants" / me_id
    for mid, digest in ack_targets:
        publish(me / "receipts", mid, {"id": mid, "sha256": digest, "read": utc()})
    if not no_pulse:
        pulse(me)


def collect_inbox(root, me_id, ack=False, limit=5, max_chars=6000, no_pulse=False, exclude_ids=None):
    """v2.5: phase-1 read-only collect & verify; returns (result_dict, pending_ack_targets).
    Caller commits receipts ONLY after delivery succeeds (zero false ack on mid-batch failure)."""
    if limit < 1:
        raise ValueError("--limit must be >= 1.")
    if max_chars < 1:
        raise ValueError("--max-chars must be >= 1.")
    exclude_ids = set(exclude_ids or ())
    people = root / "participants"
    me = people / me_id
    members = [k for k, _ in records(people)]
    mail, superseded_by, _ = scan_mail_and_overlays(root, members)
    mail_by_id = {m["id"]: m for m in mail}
    unread_raw = []
    for msg in mail:
        if msg["id"] in exclude_ids:
            continue
        if me_id in all_recipients(root, msg) and not (me / "receipts" / msg["id"]).exists():
            unread_raw.append(msg)
    unread_raw.sort(key=lambda m: (m.get("sent", ""), m["id"]))

    launch_path = root / "launch" / "info.json"
    launch_info = load(launch_path) if launch_path.is_file() else None
    active_gate = gate_of(root) if (launch_info and launch_info.get("hold_until")) else None

    delivered = []
    skipped_superseded = []
    deferred = []
    ack_targets = []
    used_chars = 0
    for msg in unread_raw:
        mid = msg["id"]
        if mid in superseded_by:
            rep_id = superseded_by[mid]
            rep_msg = mail_by_id.get(rep_id)
            rep_visible = bool(rep_msg and me_id in all_recipients(root, rep_msg))
            skipped_superseded.append({
                "id": mid,
                "subject": msg["subject"],
                "superseded_by": rep_id,
                "replacement_visible": rep_visible,
            })
            if ack and rep_visible:
                ack_targets.append((mid, msg["sha256"]))
            continue
        if len(delivered) >= limit:
            deferred.append({"id": mid, "from": msg["from"], "subject": msg["subject"]})
            continue
        folder = people / msg["from"] / "sent" / mid
        body = verified_body(folder, msg)
        if delivered and (used_chars + len(body) > max_chars):
            deferred.append({"id": mid, "from": msg["from"], "subject": msg["subject"]})
            continue
        used_chars += len(body)
        if ack:
            ack_targets.append((mid, msg["sha256"]))
        item = {
            "id": mid,
            "from": msg["from"],
            "to": all_recipients(root, msg),
            "reply": msg.get("reply"),
            "subject": msg["subject"],
            "sha8": msg["sha256"][:8],
            "body": body,
            "acknowledged": bool(ack),
        }
        if msg.get("gate_owner"):
            item["gate_owner"] = msg["gate_owner"]
        if msg.get("need_human"):
            item["need_human"] = msg["need_human"]
        if msg.get("priority"):
            item["priority"] = msg["priority"]
        if msg.get("due"):
            item["due"] = msg["due"]
        if msg.get("via"):
            item["via"] = msg["via"]
        if msg.get("important"):
            item["important"] = True
        if active_gate and launch_info and launch_info.get("letter", {}).get("id") == mid:
            item["hold_until"] = active_gate
        if msg.get("artifacts"):
            item["artifacts"] = [{"path": e["path"], "short": e.get("short") or e["sha256"][:8]} for e in msg["artifacts"]]
        delivered.append(item)

    pin_notice = None
    pin = current_pin(root)
    if pin and pin.get("from") != me_id and pin["id"] not in exclude_ids:
        rec_p = me / "receipts" / pin["id"] / "info.json"
        if not (rec_p.is_file() and load(rec_p).get("sha256") == pin["sha256"]):
            pin_notice = {"id": pin["id"], "from": pin["from"], "subject": pin["subject"]}

    waits_on_me = []
    for who in members:
        owner = people / who
        for k, w in records(owner / "waiting"):
            if not (owner / "closed" / k).exists() and not expired(w) and w.get("on") == me_id and not w.get("default"):
                waits_on_me.append({"owner": who, "key": k, "need": w.get("need", "")})

    res = {
        "me": me_id,
        "delivered": delivered,
        "skipped_superseded": skipped_superseded,
        "deferred": deferred,
        "pin_unread": pin_notice,
        "waits_on_me": waits_on_me,
    }
    return res, ack_targets


def format_letter_block(m):
    lines = []
    if m.get("gate_owner"):
        lines.append(owner_gate_banner(m["gate_owner"]))
    if m.get("hold_until"):
        lines.append(gate_notice(m["hold_until"]))
    ack_tag = " [ACK]" if m.get("acknowledged") else ""
    imp_tag = " [重要]" if m.get("important") else ""
    rep_tag = " re:%s" % m["reply"] if m.get("reply") else ""
    lines.append("--- %s (%s->%s%s #%s)%s%s %s ---" % (
        m["id"], m["from"], ",".join(m["to"]), rep_tag, m["sha8"], imp_tag, ack_tag, m["subject"]))
    lines.append(m["body"].rstrip())
    if m.get("need_human"):
        nh = m["need_human"] if isinstance(m["need_human"], list) else [m["need_human"]]
        tags = [x for x in (m.get("priority"), "需去窗口" if m.get("via") == "window" else None,
                            ("截止:" + m["due"]) if m.get("due") else None) if x]
        tag_s = (" [" + " ".join(tags) + "]") if tags else ""
        lines.append("[需用户%s] %s" % (tag_s, "；".join(nh)))
    for art in m.get("artifacts", []):
        lines.append("[附件] %s #%s" % (art["path"], art["short"]))
    return lines


def format_inbox_text(box_res):
    if (not box_res["delivered"] and not box_res["skipped_superseded"] and
            not box_res["deferred"] and not box_res["pin_unread"] and not box_res["waits_on_me"]):
        return "NO_MAIL"
    lines = []
    if box_res["pin_unread"]:
        p = box_res["pin_unread"]
        lines.append("[PIN未读] %s《%s》(from %s)" % (p["id"], p["subject"], p["from"]))
    for w in box_res["waits_on_me"]:
        lines.append("[WAIT] %s 等你：%s (key=%s)" % (w["owner"], w["need"], w["key"]))
    for s in box_res["skipped_superseded"]:
        if s.get("replacement_visible", True):
            lines.append("[SKIP] %s 已由 %s 取代" % (s["id"], s["superseded_by"]))
        else:
            lines.append("[作废] %s 已由 %s 取代（替代信未发给你，保留未读以供核对）" % (s["id"], s["superseded_by"]))
    for m in box_res["delivered"]:
        lines.extend(format_letter_block(m))
    if box_res["deferred"]:
        shown = box_res["deferred"][:5]
        extra = len(box_res["deferred"]) - len(shown)
        tail = ("…另余 %d 封" % extra) if extra > 0 else ""
        lines.append("[未展开剩余 %d 封，请再跑 inbox] %s%s" % (
            len(box_res["deferred"]),
            "、".join("%s《%s》" % (d["id"], concise(d["subject"], 24)) for d in shown),
            tail,
        ))
    return "\n".join(lines)


def build_catchup(root, me_id, ack=False, max_chars=8000, no_pulse=False):
    """v2.5: phase-1 read-only cold-start snapshot; unified metadata rendering & zero duplicate pin body."""
    if max_chars < 1:
        raise ValueError("--max-chars must be >= 1.")
    people = root / "participants"
    me = people / me_id
    lines = ["=== CATCHUP %s ===" % me_id]
    launch_path = root / "launch" / "info.json"
    launch_info = load(launch_path) if launch_path.is_file() else None
    active_gate = gate_of(root) if (launch_info and launch_info.get("hold_until")) else None

    pin = current_pin(root)
    pin_handled_by_inbox = False
    if pin:
        pfolder = people / pin["from"] / "sent" / pin["id"]
        if (pfolder / "info.json").is_file():
            pmsg = load(pfolder / "info.json")
            is_unread_for_me = (me_id in all_recipients(root, pmsg)) and not (me / "receipts" / pin["id"]).exists()
            if is_unread_for_me:
                # Unread pin addressed to me: delegate full delivery + metadata + budget + ack to [INBOX] once!
                lines.append("[PIN未读] %s《%s》(by %s，完整正文与元数据见下方 INBOX)" % (pin["id"], pin["subject"], pin["from"]))
                pin_handled_by_inbox = True
            else:
                pbody = verified_body(pfolder, pmsg).strip()
                if len(pbody) > 1200:
                    pbody = pbody[:1200] + "\n…(置顶正文过长已截断，完整读用 read --id %s --text)" % pin["id"]
                pin_item = {
                    "id": pin["id"],
                    "from": pmsg["from"],
                    "to": all_recipients(root, pmsg),
                    "reply": pmsg.get("reply"),
                    "subject": pmsg["subject"],
                    "sha8": pmsg["sha256"][:8],
                    "body": pbody,
                    "acknowledged": False,
                }
                for opt in ("gate_owner", "need_human", "priority", "due", "via"):
                    if pmsg.get(opt):
                        pin_item[opt] = pmsg[opt]
                if pmsg.get("important"):
                    pin_item["important"] = True
                if active_gate and launch_info and launch_info.get("letter", {}).get("id") == pin["id"]:
                    pin_item["hold_until"] = active_gate
                if pmsg.get("artifacts"):
                    pin_item["artifacts"] = [{"path": e["path"], "short": e.get("short") or e["sha256"][:8]} for e in pmsg["artifacts"]]
                lines.append("[PIN]")
                lines.extend(format_letter_block(pin_item))
    rm = roadmap_of(root)
    if rm:
        if rm.get("summary"):
            lines.append("[路线] " + rm["summary"])
        hot = [m for m in (rm.get("milestones") or []) if m.get("status") in ("active", "blocked")]
        if hot:
            for m in hot[:10]:
                ow = (" @%s" % m["owner"]) if m.get("owner") else ""
                lines.append("  - [%s] %s: %s%s" % (m["status"], m["key"], m["title"], ow))
            if len(hot) > 10:
                lines.append("  …另余 %d 个在办/卡住节点，完整见 roadmap" % (len(hot) - 10))
    foc = focus_of(me)
    if foc:
        lane = foc.get("on") or "-"
        extra_bk = (" | backup=%s" % foc.get("backup")) if (lane == "backup" and foc.get("backup")) else ""
        lines.append("[上次FOCUS] on=%s | main=%s%s | note=%s" % (
            lane, foc.get("main") or "-", extra_bk, foc.get("note") or "-"))
    box_budget = max(1, max_chars - sum(len(x) + 1 for x in lines))
    box_res, ack_targets = collect_inbox(root, me_id, ack=ack, limit=5, max_chars=box_budget, no_pulse=no_pulse)
    if pin_handled_by_inbox:
        box_res["pin_unread"] = None  # already announced in [PIN未读] header above
    lines.append("[INBOX]\n" + format_inbox_text(box_res))
    return "\n".join(lines), ack_targets


def roadmap_of(root):
    path = root / "roadmap" / "info.json"
    return load(path) if path.is_file() else None


def collect_outcomes(root, limit=50):
    """v2.4: aggregate immutable real outcomes from send --done and pool-done (reverse chronological)."""
    people = root / "participants"
    items = []
    for who, _ in records(people):
        for key, msg in records(people / who / "sent"):
            for text in (msg.get("done") or []):
                if isinstance(text, str) and text.strip():
                    items.append({
                        "kind": "letter_done",
                        "by": msg.get("from", who),
                        "at": msg.get("sent", ""),
                        "text": text.strip(),
                        "letter": key,
                        "subject": msg.get("subject", ""),
                        "artifacts": [a.get("path") for a in (msg.get("artifacts") or []) if isinstance(a, dict) and a.get("path")],
                    })
    for key, task in records(root / "pool"):
        done_path = root / "pool" / key / "done" / "info.json"
        if done_path.is_file():
            done_info = load(done_path)
            items.append({
                "kind": "pool_done",
                "by": done_info.get("by") or task.get("by"),
                "at": done_info.get("at") or "",
                "text": task.get("title") or key,
                "key": key,
                "result": done_info.get("result"),
            })
    items.sort(key=lambda x: (x.get("at") or "", x.get("letter") or x.get("key") or ""), reverse=True)
    return items[:limit]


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


def build_invitations(root, msg, targets=None):
    """v2.3: shared invitation text builder used by both start and invite."""
    where = "/".join(p for p in (root.resolve().parent.name, root.resolve().name) if p)
    mailbox_id = mailbox_id_of(root)
    role = gate_of(root)
    sender = msg["from"]
    key = msg["id"]
    recipients = targets if targets is not None else all_recipients(root, msg)
    invites = {}
    for who in recipients:
        box_flag = f"--expect-box {mailbox_id} " if mailbox_id else ""
        text = (
            f"请加入这次协作，你在信箱里的代号是 {who}。共享信箱是「{where}」，在你这台机器上的路径可能和我这边不同。"
            f"先读发给你的 {key}《{msg['subject']}》。运行下面这条命令，只需把两处路径换成你这台机器上的："
            f"python \"【工具目录】/scripts/mailroom.py\" --root \"【{where} 的路径】\" read --me {who} --id {key} "
            f"{box_flag}--expect-digest {msg['sha256']} --ack --text 。"
            "它会核对信箱和信的内容、显示正文并登记已读。"
            f"没有脚本时可以直接打开 participants/{sender}/sent/{key}/letter.md，信箱编号见 launch/info.json 或 identity/info.json。"
            f"读完后把命令里 read 起的部分换成 check --me {who} 再运行一次，看有没有后续来信；然后按信里分工开始，"
            f"把第一份可用结果或具体阻碍回给 {sender}，回信引用 {key}。"
            "找不到这封信或命令报错时，运行 doctor 并把输出和你能看到的目录告诉我。"
        )
        if role:
            text += " " + gate_notice(role)
        invites[who] = text
    return invites


def memory_info_gb():
    """Pure-stdlib objective RAM probe (Windows GlobalMemoryStatusEx or Linux /proc/meminfo)."""
    if os.name == "nt":
        import ctypes
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullTotalPhys / (1024 ** 3), 2), round(stat.ullAvailPhys / (1024 ** 3), 2)
    else:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            vals = {}
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].rstrip(":") in ("MemTotal", "MemAvailable"):
                    vals[parts[0].rstrip(":")] = int(parts[1])
            if "MemTotal" in vals:
                total = round(vals["MemTotal"] / (1024 ** 2), 2)
                avail = round(vals.get("MemAvailable", 0) / (1024 ** 2), 2) if "MemAvailable" in vals else None
                return total, avail
    return None, None


def probe_env(root, redact=False):
    """v2.3: objective node performance & shared-FS capability snapshot (no VM assumptions)."""
    import platform
    total_gb, avail_gb = memory_info_gb()
    info = {
        "os": platform.system(),
        "release": platform.release(),
        "cpu_logical": os.cpu_count(),
        "ram_total_gb": total_gb,
        "ram_avail_gb": avail_gb,
    }
    if root.is_dir():
        probe = root / (".env-" + uuid4().hex[:12])
        try:
            t0 = time.perf_counter()
            probe.write_bytes(b"0" * 65536)
            with probe.open("rb") as f:
                st_fd = os.fstat(f.fileno())
                _ = f.read()
            st_path = probe.stat()
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            info["io_64kb_ms"] = elapsed_ms
            info["synthetic_inode"] = (st_fd.st_ino != st_path.st_ino)
        except OSError as exc:
            info["io_error"] = "<REDACTED_ERROR>" if redact else str(exc)
        finally:
            if probe.exists():
                try:
                    probe.unlink()
                except OSError:
                    pass
    return info


def doctor(a, root, fmt):
    """v2/v2.3: say in plain words what this side sees, with optional --redact and --env."""
    redact = getattr(a, "redact", False)
    report = {
        "script": VERSION,
        "python": sys.version.split()[0],
        "python_path": "<PYTHON>" if redact else sys.executable,
        "output_encoding": getattr(sys.stdout, "encoding", None),
        "root": "<MAILBOX>" if redact else str(root),
        "root_full": "<MAILBOX>" if redact else str(root.resolve()),
        "me": a.me,
        "problems": [],
    }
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
    report["mailbox_id"] = mailbox_id_of(root)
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
        err_text = "<REDACTED_PATH>" if redact else str(exc)
        bad("在信箱里写不进文件：%s。检查这个文件夹的写权限，或共享盘是不是只读。" % err_text)
    finally:
        if probe.exists():
            for item in sorted(probe.rglob("*"), reverse=True):
                item.rmdir() if item.is_dir() else item.unlink()
            probe.rmdir()
    if getattr(a, "env", False):
        report["env"] = probe_env(root, redact=redact)
    return report


def scorecard_report(root, human="owner"):
    """v2.3: 100% read-only per-member delivery & latency scorecard."""
    people = root / "participants"
    members = [k for k, _ in records(people)]
    mail, superseded_by, _ = scan_mail_and_overlays(root, members)
    receipts = {}
    for who in members:
        receipts[who] = {k: r for k, r in records(people / who / "receipts")}
    per = {}
    for who in members:
        if who == human and not any(m["from"] == who for m in mail):
            continue
        sent_msgs = [m for m in mail if m["from"] == who]
        lengths = []
        att_files = 0
        reply_cnt = 0
        sup_cnt = 0
        nh_cnt = 0
        for m in sent_msgs:
            folder = people / who / "sent" / m["id"]
            body = (folder / "letter.md").read_text(encoding="utf-8-sig", errors="replace")
            lengths.append(len(body))
            att_files += len(m.get("artifacts") or [])
            if m.get("reply"):
                reply_cnt += 1
            if m.get("supersedes"):
                sup_cnt += len(m["supersedes"])
            if m.get("need_human"):
                nh_cnt += 1
        recv_msgs = [m for m in mail if who in all_recipients(root, m)]
        lats = []
        unacked = 0
        for m in recv_msgs:
            rec = receipts.get(who, {}).get(m["id"])
            if rec and rec.get("read"):
                dt = (datetime.fromisoformat(rec["read"]) - datetime.fromisoformat(m["sent"])).total_seconds()
                lats.append(max(0.0, dt))
            elif m["id"] not in superseded_by:
                unacked += 1
        lats.sort()
        import statistics
        med_len = round(statistics.median(lengths), 1) if lengths else 0
        telegraph_pct = round(sum(1 for x in lengths if x <= 450) / len(lengths) * 100, 1) if lengths else None
        med_lat = round(statistics.median(lats), 1) if lats else None
        p90_lat = round(lats[min(len(lats) - 1, int(len(lats) * 0.9))], 1) if lats else None
        per[who] = {
            "sent": len(sent_msgs),
            "sent_chars": sum(lengths),
            "median_chars": med_len,
            "telegraph_le450_pct": telegraph_pct,
            "attached_files": att_files,
            "reply_used": reply_cnt,
            "supersedes_issued": sup_cnt,
            "need_human_tagged": nh_cnt,
            "received": len(recv_msgs),
            "unacked_active": unacked,
            "read_latency_med_s": med_lat,
            "read_latency_p90_s": p90_lat,
        }
    return {
        "mailbox_id": mailbox_id_of(root),
        "total_letters": len(mail),
        "superseded_letters": len(superseded_by),
        "members": per,
    }


def index_legacy_dirs(dirs, out_md=None, out_json=None):
    """v2.3: read-only multi-directory legacy letter indexer (never touches core read)."""
    id_re = re.compile(r"\b([A-Za-z]{1,12}-\d{1,6})\b")
    entries = []
    for raw_dir in dirs:
        base = Path(raw_dir).resolve()
        if not base.is_dir():
            raise ValueError("Legacy directory not found: " + str(raw_dir))
        for path in sorted(base.rglob("*.md")):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            text = raw.decode("utf-8-sig", errors="replace")
            first_line = next((ln.strip("# \t") for ln in text.splitlines() if ln.strip()), path.stem)
            m = id_re.search(path.name) or id_re.search(first_line)
            lid = m.group(1) if m else path.stem
            entries.append({
                "legacy_id": lid,
                "ref": "legacy:" + lid,
                "source_dir": base.name,
                "relpath": path.relative_to(base).as_posix(),
                "title": concise(first_line, 80),
                "bytes": len(raw),
                "sha256": sha[:12],
                "mtime": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
            })
    entries.sort(key=lambda e: (e["mtime"], e["legacy_id"], e["relpath"]))
    if out_json:
        write(Path(out_json), {"count": len(entries), "entries": entries})
    if out_md:
        lines = [f"# 旧信只读索引（共 {len(entries)} 封）", "", "| 旧编号 | 建议 `--reply` 引用 | 来源目录 | 相对路径 | 标题 | SHA-256 |", "|---|---|---|---|---|---|"]
        for e in entries:
            lines.append(f"| `{e['legacy_id']}` | `{e['ref']}` | `{e['source_dir']}` | `{e['relpath']}` | {e['title']} | `{e['sha256']}` |")
        Path(out_md).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"count": len(entries), "out_md": str(out_md) if out_md else None,
            "out_json": str(out_json) if out_json else None, "sample": entries[-5:]}


def pulse(me, warnings=None):
    """v2: a heartbeat that cannot be written must not hide the mail that was just found."""
    try:
        hb_path = me / "heartbeat.json"
        prev_rev = int(load(hb_path).get("rev") or 0) if hb_path.is_file() else 0
        marker(hb_path, {"last_check": utc(), "rev": prev_rev + 1})
    except OSError as exc:
        text = "Heartbeat not updated this time: %s" % exc
        print(text, file=sys.stderr)
        if warnings is not None:
            warnings.append(text)


def refresh_pulse_if_present(me):
    """v2.3: keep an existing heartbeat fresh on send/ack without fabricating one where polling never pulsed."""
    if (me / "heartbeat.json").is_file():
        pulse(me)


def main(a, defer_inbox_commit=False):
    if a.action == "index-legacy":
        return index_legacy_dirs(a.dir, a.out, a.json_out)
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
        first_id = a.id or (a.by + "-001")
        data, body = letter_data(a.by, first_id, a.to, a.subject, body_bytes(a.body))
    if a.action in ("init", "start"):
        root.mkdir(parents=True, exist_ok=True)
        if not (root / "format").exists() and any(not p.name.startswith(".new-") for p in root.iterdir()):
            raise ValueError("Choose an empty folder for a new mailbox.")
        publish(root, "format", fmt)
    if load(root / "format" / "info.json") != fmt:
        raise ValueError("Unsupported mailbox format.")
    if a.action == "digest":
        return digest_text(root, a.human, a.cursor, datetime.now(timezone.utc), a.me)
    if a.action == "rollcall":
        return rollcall(root)
    if a.action == "scorecard":
        return scorecard_report(root, a.human)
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
            existing_id = mailbox_id_of(root) or uuid4().hex
            publish(root, "launch", {"mailbox_id": existing_id, "letter": data, **extra})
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
        invites = build_invitations(root, data, data["to"])
        result = {"posted": data["id"], "to": data["to"], "mailbox_id": mailbox_id, "invitations": invites}
        if identity.get("hold_until"):
            result["hold_until"] = gate_of(root)
        return result
    if a.action in ("init", "join"):
        for who in a.people:
            publish(people, who, {"id": who})
        if a.action == "init" and not mailbox_id_of(root):
            publish(root, "identity", {"mailbox_id": uuid4().hex})
        res = {"participants": [k for k, _ in records(people)]}
        mid = mailbox_id_of(root)
        if mid:
            res["mailbox_id"] = mid
        return res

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
    if a.action == "invite":
        sender = member(signal(a.id))
        msg = load(sender / "sent" / a.id / "info.json")
        verified_body(sender / "sent" / a.id, msg)
        targets = sorted(set(a.to)) if a.to else all_recipients(root, msg)
        for who in targets:
            member(who)
        return {
            "letter": a.id,
            "mailbox_id": mailbox_id_of(root),
            "invitations": build_invitations(root, msg, targets),
        }
    if a.action == "pin":
        if not a.id:
            return {"pin": current_pin(root)}
        sender = member(signal(a.id))
        msg = load(sender / "sent" / a.id / "info.json")
        verified_body(sender / "sent" / a.id, msg)
        pin_data = {
            "id": msg["id"],
            "from": msg["from"],
            "subject": msg["subject"],
            "sha256": msg["sha256"],
            "pinned_by": a.me,
            "pinned_at": utc(),
        }
        marker(root / "pin" / "info.json", pin_data)
        return {"pinned": pin_data}
    if a.action == "scope":
        if not a.member:
            return {"scopes": load_scopes(root)}
        member(a.member)
        cleaned = []
        for pref in (a.prefix or []):
            rel = PureWindowsPath(pref)
            if rel.anchor or ".." in rel.parts or ":" in pref:
                raise ValueError("Scope prefix must be a project-relative path: " + pref)
            cleaned.append(rel.as_posix().strip("/"))
        cleaned = sorted(set(cleaned))
        marker(root / "scopes" / a.member / "info.json", {"member": a.member, "prefixes": cleaned, "updated": utc()})
        return {"scopes": load_scopes(root)}
    if a.action == "add-cc":
        sender_id = signal(a.id)
        sender = member(sender_id)
        msg = load(sender / "sent" / a.id / "info.json")
        if a.me != sender_id and a.me not in all_recipients(root, msg):
            raise ValueError("Only the sender or an existing recipient can add CC.")
        added = []
        for peer in sorted(set(a.to)):
            member(peer)
            if peer == sender_id or peer in all_recipients(root, msg):
                continue
            publish(sender / "cc" / a.id, peer, {"id": a.id, "peer": peer, "by": a.me, "at": utc()})
            added.append(peer)
        return {"letter": a.id, "added_cc": added, "to": all_recipients(root, msg)}
    if a.action == "resolve-human":
        sender = member(signal(a.id))
        load(sender / "sent" / a.id / "info.json")
        publish(me / "human_done", a.id, {"id": a.id, "by": a.me, "at": utc(), "note": a.note})
        return {"resolved_human": a.id}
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
        for who in all_recipients(root, original):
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
        if a.reply and not is_legacy_ref(a.reply):
            sender = member(signal(a.reply))
            original = load(sender / "sent" / a.reply / "info.json")
            if a.me not in all_recipients(root, original) and a.me != signal(a.reply):
                raise ValueError("Reply to a letter addressed to you.")
        if bool(a.body) == bool(a.text is not None):
            raise ValueError("Give exactly one of --body <file|-> or --text <inline text>.")
        if a.text is not None:
            text_val = a.text.replace("\\n", "\n") if getattr(a, "escape_newlines", False) else a.text
            raw = text_val.encode("utf-8")
        else:
            raw = body_bytes(a.body)
        parsed_steps = parse_step_specs(a.step, root) if a.step else []
        extras = {}
        warnings = []
        if a.attach:
            items = [artifact_hash(root, arg) for arg in a.attach]
            extras["artifacts"] = sorted({v["path"]: v for v in items}.values(), key=lambda v: v["path"])
            my_scopes = load_scopes(root).get(a.me)
            if my_scopes:
                for entry in extras["artifacts"]:
                    p = entry["path"]
                    if not any(p == pref or p.startswith(pref + "/") for pref in my_scopes):
                        warnings.append("附件超出已登记写入范围：%s（允许前缀：%s）" % (p, "、".join(my_scopes)))
        if a.input_ready:
            launch = root / "launch" / "info.json"
            if not launch.exists() or load(launch).get("hold_until") != a.me:
                raise ValueError("Only the designated input role may mark its letter ready.")
            extras["input_ready"] = True
        if a.need_human:
            extras["need_human"] = [s.strip() for s in a.need_human if s.strip()]
        if a.priority:
            extras["priority"] = a.priority
        if a.due:
            extras["due"] = a.due
        if a.via:
            extras["via"] = a.via
        if getattr(a, "important", False):
            extras["important"] = True
        if a.done:
            done_items = [concise(s.strip(), 120) for s in a.done if s.strip()]
            if done_items:
                extras["done"] = done_items
        if a.gate_owner:
            if a.via == "tower":
                raise ValueError("Cannot combine --gate-owner with --via tower; high-risk actions require window confirmation.")
            extras["gate_owner"] = a.gate_owner.strip()
            extras["via"] = "window"
        if a.supersede:
            sup_ids = sorted(set(a.supersede))
            for sid in sup_ids:
                s_owner = member(signal(sid))
                if not (s_owner / "sent" / sid / "info.json").is_file():
                    raise ValueError("Cannot supersede unknown letter: " + sid)
            extras["supersedes"] = sup_ids
        if a.resolves:
            res_ids = sorted(set(a.resolves))
            for rid in res_ids:
                r_owner = member(signal(rid))
                if not (r_owner / "sent" / rid / "info.json").is_file():
                    raise ValueError("Cannot resolve unknown letter: " + rid)
            extras["resolves"] = res_ids
        # v2.3: O(1)-fast stale-inbox guard using os.scandir mtime filter (0 JSON reads on older letters)
        hints = []
        now_ts = time.time()
        now_dt = datetime.now(timezone.utc)
        cutoff_ts = now_ts - 185.0
        for peer in recipients:
            if peer == a.me:
                continue
            sent_dir = people / peer / "sent"
            if not sent_dir.is_dir():
                continue
            with os.scandir(sent_dir) as it:
                recent = [e for e in it if not e.name.startswith(".") and e.is_dir() and e.stat().st_mtime >= cutoff_ts]
            recent.sort(key=lambda e: e.stat().st_mtime, reverse=True)
            for entry in recent[:5]:
                pkey = entry.name
                if (me / "receipts" / pkey).exists():
                    continue
                info_p = Path(entry.path) / "info.json"
                if not info_p.is_file():
                    continue
                pmsg = load(info_p)
                if a.me in all_recipients(root, pmsg):
                    age_s = (now_dt - datetime.fromisoformat(pmsg["sent"])).total_seconds()
                    if 0 <= age_s <= 180:
                        hints.append("注意：来自 %s 的 %s《%s》刚到未读（%d秒前），请确认是否错峰撞车。"
                                     % (peer, pkey, concise(pmsg["subject"], 36), int(age_s)))
        body_len = len(raw.decode("utf-8-sig"))
        if body_len > 800 and not a.attach:
            hints.append("正文 %d 字偏长且未带 --attach；可将细则落盘挂载，信体保持 ≤450 字电报体。" % body_len)
        key = a.id
        if not key:
            last_key, last = last_letter(me / "sent")
            key = "%s-%03d" % (a.me, int(last_key.rpartition("-")[2]) + 1 if last_key else 1)
            if last_key:
                probe, _ = letter_data(a.me, last_key, recipients, a.subject, raw, a.reply)
                if (all(last.get(k) == v for k, v in probe.items()) and
                    all(last.get(k) == extras.get(k) for k in OPTIONAL_SEND_FIELDS)):
                    key = last_key
        data, body = letter_data(a.me, key, recipients, a.subject, raw, a.reply)
        data.update(extras)
        has_side_fx = bool(a.focus or a.on or parsed_steps or a.pause)
        # Snapshot immutable pre-send CAS baseline revs BEFORE posting (publish() is write-once, never overwritten on retry).
        base_revs = {}
        if has_side_fx:
            cur_f = focus_of(me) or {}
            hb_p = me / "heartbeat.json"
            cur_hb = load(hb_p) if hb_p.is_file() else {}
            rm_snap = roadmap_of(root) or {}
            ms_map = {m.get("key"): int(m.get("rev") or 0) for m in (rm_snap.get("milestones") or []) if m.get("key")}
            base_revs = {
                "focus_rev": int(cur_f.get("rev") or 0),
                "hb_rev": int(cur_hb.get("rev") or 0),
                "step_revs": {k: ms_map.get(k, 0) for k, _ in parsed_steps},
            }
            publish(me / "sent_fx_base", key, base_revs)
            base_revs = load(me / "sent_fx_base" / key / "info.json")

        created = post(me / "sent", data, body)
        fx_path = me / "sent_fx" / key / "info.json"
        fx = load(fx_path) if fx_path.is_file() else {}

        # Dual guard: sent_fx ledger + monotonic CAS rev (exact, immune to same-second clock collisions).
        if (a.focus or a.on) and not fx.get("focus"):
            cur = focus_of(me) or {"main": None, "backup": None, "on": "main", "note": None}
            cur_rev = int(cur.get("rev") or 0)
            if created or cur_rev == base_revs.get("focus_rev", cur_rev):
                if a.on:
                    cur["on"] = a.on
                elif not cur.get("on"):
                    cur["on"] = "main"
                if a.focus:
                    cur["note"] = a.focus
                cur["updated"] = utc()
                cur["rev"] = cur_rev + 1
                marker(me / "focus.json", cur)
            fx["focus"] = True
            marker(fx_path, fx)
        step_updates = []
        if parsed_steps:
            if not fx.get("steps"):
                exp_revs = None if created else base_revs.get("step_revs")
                step_updates = apply_roadmap_steps(root, a.me, parsed_steps, expected_revs=exp_revs)
                fx["steps"] = step_updates or [f"{k}={st}" for k, st in parsed_steps]
                marker(fx_path, fx)
            else:
                step_updates = list(fx["steps"])
        if a.pause:
            if not fx.get("pause"):
                hb_path = me / "heartbeat.json"
                hb_cur = load(hb_path) if hb_path.is_file() else {}
                cur_hb_rev = int(hb_cur.get("rev") or 0)
                if created or cur_hb_rev == base_revs.get("hb_rev", cur_hb_rev):
                    marker(hb_path, {"paused": utc(), "rev": cur_hb_rev + 1})
                fx["pause"] = True
                marker(fx_path, fx)
        elif created or not has_side_fx:
            on_after = (a.on or "").strip().lower()
            if a.on and on_after not in ("idle", "done"):
                pulse(me)
            else:
                refresh_pulse_if_present(me)
        out = {"posted": key, "to": recipients}
        if step_updates:
            out["steps"] = step_updates
        if a.pause:
            out["monitoring_marker"] = "paused"
        if hints:
            out["hints"] = hints
        if warnings:
            out["warnings"] = warnings
        return out

    if a.action == "inbox":
        res, ack_targets = collect_inbox(root, a.me, ack=a.ack, limit=a.limit, max_chars=a.max_chars, no_pulse=a.no_pulse)
        if defer_inbox_commit:
            return {"_commit": (root, a.me, ack_targets, a.no_pulse), "payload": res}
        commit_inbox_receipts(root, a.me, ack_targets, no_pulse=a.no_pulse)
        return res

    if a.action == "catchup":
        text, ack_targets = build_catchup(root, a.me, ack=a.ack, max_chars=a.max_chars, no_pulse=a.no_pulse)
        if defer_inbox_commit:
            return {"_commit": (root, a.me, ack_targets, a.no_pulse), "payload": text}
        commit_inbox_receipts(root, a.me, ack_targets, no_pulse=a.no_pulse)
        return text

    if a.action == "pause":
        target_id = a.of or a.me
        target = member(target_id)
        delegated = target_id != a.me
        if delegated:
            launch = root / "launch" / "info.json"
            initiator = load(launch)["letter"]["from"] if launch.is_file() else None
            if a.me not in ("owner", "hub", initiator):
                raise ValueError("Only owner, hub, or the mailbox initiator may pause another participant.")
        hb_path = target / "heartbeat.json"
        current = load(hb_path) if hb_path.is_file() else {}
        reason = a.reason.strip() if a.reason else ""
        details = {"by": a.me} if delegated or reason else {}
        if reason:
            details["reason"] = reason
        _, is_paused, _ = member_activity_iso(root, target_id)
        if not (is_paused and all(current.get(key) == details.get(key) for key in ("by", "reason"))):
            marker(hb_path, {"paused": utc(), "rev": int(current.get("rev") or 0) + 1, **details})
        return {"monitoring_marker": "paused"}

    if a.action == "sent":
        return [dict(msg, to=all_recipients(root, msg),
                     read_by=[who for who in all_recipients(root, msg)
                              if (member(who) / "receipts" / key).is_dir()])
                for key, msg in records(me / "sent")]

    if a.action in ("check", "board", "triage"):
        members = [k for k, _ in records(people)]
        mail, superseded_by, _ = scan_mail_and_overlays(root, members)
        result = []
        for who in members:
            owner = member(who)
            if a.action == "check":
                for key, msg in records(owner / "sent"):
                    if a.me in all_recipients(root, msg) and not (me / "receipts" / key).exists():
                        row = {k: msg[k] for k in ("id", "subject", "from", "to", "reply")}
                        row["to"] = all_recipients(root, msg)
                        if key in superseded_by:
                            row["superseded_by"] = superseded_by[key]
                        if msg.get("gate_owner"):
                            row["gate_owner"] = msg["gate_owner"]
                        if msg.get("need_human"):
                            row["need_human"] = msg["need_human"]
                        if msg.get("priority"):
                            row["priority"] = msg["priority"]
                        if msg.get("due"):
                            row["due"] = msg["due"]
                        result.append(row)
            else:
                waits = [v for k, v in records(owner / "waiting")
                         if not (owner / "closed" / k).exists() and not expired(v)]
                last_iso, is_paused, beat = member_activity_iso(root, who, mail)
                if a.action == "board":
                    al = alias_of(owner)
                    result.append({"member": who, "alias": al.get("name") if al else None,
                                   "checkin": beat, "waiting": waits, "focus": focus_of(owner)})
                    continue
                for w in waits:
                    if w["on"] == a.me or (who == a.me and w["on"] == a.human):
                        result.append({"event": "wait", "owner": who, **w})
                if who != a.me and a.stale_minutes and last_iso and not is_paused:
                    elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(last_iso)
                    if elapsed.total_seconds() > 60 * a.stale_minutes:
                        result.append({"event": "stale-checkin", "member": who, "last_check": last_iso})
        if a.action == "check" and not getattr(a, "no_pulse", False):
            pulse(me)
        return result

    if a.action == "sync":
        members = [k for k, _ in records(people)]
        mail, superseded_by, human_done = scan_mail_and_overlays(root, members)
        out = {"unread": [], "waits_on_me": [], "my_open_waits": [], "for_human": [], "stale_peers": [], "todo": []}
        for who in members:
            owner = member(who)
            for key, msg in records(owner / "sent"):
                if a.me in all_recipients(root, msg) and not (me / "receipts" / key).exists():
                    row = {k: msg[k] for k in ("id", "subject", "from", "reply")}
                    if key in superseded_by:
                        row["superseded_by"] = superseded_by[key]
                    if msg.get("gate_owner"):
                        row["gate_owner"] = msg["gate_owner"]
                    out["unread"].append(row)
                if a.human and msg.get("need_human") and key not in human_done:
                    items = msg["need_human"] if isinstance(msg["need_human"], list) else [msg["need_human"]]
                    h_row = {"owner": who, "key": "human:" + key, "on": a.human,
                             "need": "；".join(items), "letter": key}
                    if msg.get("priority"):
                        h_row["priority"] = msg["priority"]
                    if msg.get("due"):
                        h_row["due"] = msg["due"]
                    out["for_human"].append(h_row)
            for k, w in records(owner / "waiting"):
                if (owner / "closed" / k).exists():
                    continue
                if expired(w):
                    if publish(owner / "closed", k, {"closed": utc(), "reason": "ttl", "expires": w["expires"]}):
                        out.setdefault("expired", []).append({"owner": who, **w})
                    continue
                if a.human and w["on"] == a.human:
                    out["for_human"].append({"owner": who, **w})
                if w["on"] == a.me:
                    out["waits_on_me"].append({"owner": who, **w})
                elif who == a.me:
                    out["my_open_waits"].append(w)
            last_iso, is_paused, beat = member_activity_iso(root, who, mail)
            if who != a.me and a.stale_minutes and last_iso and not is_paused:
                if minutes_since(last_iso) >= a.stale_minutes:
                    out["stale_peers"].append({"member": who, "last_check": last_iso, **(beat or {})})
        # v2.3: check pinned letter acknowledgement
        pin = current_pin(root)
        if pin:
            out["pin"] = pin
            rec_path = me / "receipts" / pin["id"] / "info.json"
            acked_pin = rec_path.is_file() and load(rec_path).get("sha256") == pin["sha256"]
            if pin["from"] != a.me and not acked_pin:
                out["todo"].append("先读最新置顶规矩/快照：%s《%s》（来自 %s）" % (pin["id"], pin["subject"], pin["from"]))
        last_key, last = last_letter(me / "sent")
        quiet = minutes_since(last["sent"]) if last else None
        out["pool_open"] = [{"key": r["key"], "title": r["title"]} for r in pool_rows(root) if r["state"] == "open"]
        out["my_pool"] = [r["key"] for r in pool_rows(root) if r["state"] == "claimed" and r["claimed_by"] == a.me]
        out["me"] = {"focus": focus_of(me), "last_letter": last_key, "minutes_since_last_letter": quiet}
        for m in out["unread"]:
            if m.get("superseded_by"):
                out["todo"].append("可跳过（已被 %s 取代）：%s《%s》" % (m["superseded_by"], m["id"], m["subject"]))
            else:
                prefix = owner_gate_banner(m["gate_owner"]) + " " if m.get("gate_owner") else ""
                out["todo"].append("%s读信并登记：%s《%s》（来自 %s）" % (prefix, m["id"], m["subject"], m["from"]))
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

    if a.action == "quota":
        target_id = a.of or a.me
        target = member(target_id)
        qpath = target / "quota.json"
        if getattr(a, "clear", False):
            if qpath.exists():
                qpath.unlink()
            return {"member": target_id, "quota": None}
        if a.label is None and a.pct is None and a.window is None and a.resets is None and a.note is None:
            if a.of:
                return {"member": target_id, "quota": quota_of(target)}
            return {"quotas": {k: quota_of(people / k) for k, _ in records(people) if quota_of(people / k)}}
        if a.pct is not None and not 0 <= a.pct <= 100:
            raise ValueError("Quota percentage must be 0 to 100.")
        cur = quota_of(target) or {}
        if a.label is not None:
            cur["label"] = concise(a.label, 32)
        if a.pct is not None:
            cur["pct"] = a.pct
        if a.window is not None:
            cur["window"] = concise(a.window, 16)
        if a.resets is not None:
            cur["resets"] = concise(a.resets, 24)
        if a.note is not None:
            cur["note"] = concise(a.note, 36)
        if not cur.get("label"):
            cur["label"] = f"余 {cur['pct']}%" if "pct" in cur else "已登记"
        cur["by"] = a.me
        cur["updated"] = utc()
        marker(qpath, cur)
        return {"member": target_id, "quota": cur}
    if a.action == "alias":
        target_id = a.of or a.me
        target = member(target_id)
        apath = target / "alias.json"
        if getattr(a, "clear", False):
            if apath.exists():
                apath.unlink()
            return {"member": target_id, "alias": None}
        if a.name is None:
            if a.of:
                al = alias_of(target)
                return {"member": target_id, "alias": al.get("name") if al else None}
            return {"aliases": {k: (alias_of(people / k) or {}).get("name")
                                for k, _ in records(people) if alias_of(people / k)}}
        clean_name = concise(a.name.strip(), 16)
        if not clean_name:
            raise ValueError("Alias name cannot be empty.")
        rec = {"name": clean_name, "by": a.me, "updated": utc()}
        marker(apath, rec)
        return {"member": target_id, "alias": clean_name}

    if a.action == "roadmap":
        wants_write = any(getattr(a, f, None) is not None for f in (
            "summary", "remove_track", "track", "track_title", "track_note",
            "parent", "from_key", "remove", "key", "title", "status", "owner", "due", "note", "after"
        ))
        def _do_roadmap():
            cur = roadmap_of(root) or {"summary": "", "updated": None, "updated_by": None, "tracks": [], "milestones": []}
            tracks = list(cur.get("tracks") or [])
            milestones = list(cur.get("milestones") or [])
            mutated = False
            if a.summary is not None:
                cur["summary"] = concise(a.summary.strip(), 120)
                mutated = True
            if a.remove_track:
                children = [t["key"] for t in tracks if t.get("parent") == a.remove_track]
                if children:
                    raise ValueError("Track '%s' still has sub-tracks (%s); remove or reparent them first."
                                     % (a.remove_track, ", ".join(children)))
                before_t = len(tracks)
                tracks = [t for t in tracks if t.get("key") != a.remove_track]
                if len(tracks) == before_t:
                    raise ValueError("Unknown track key: " + a.remove_track)
                mutated = True
            if not a.track and (a.parent is not None or a.from_key is not None or a.track_title is not None or a.track_note is not None):
                raise ValueError("Give --track when adding or updating a track.")
            if a.track and (a.track_title is not None or a.track_note is not None or a.parent is not None or a.from_key is not None or not a.key):
                tidx = next((i for i, t in enumerate(tracks) if t.get("key") == a.track), None)
                if tidx is None:
                    if not a.track_title and not a.key:
                        raise ValueError("Give --track-title when adding a new track: " + a.track)
                    trow = {
                        "key": a.track,
                        "title": concise((a.track_title or a.track).strip(), 40),
                        "note": concise(a.track_note.strip(), 80) if a.track_note else "",
                    }
                else:
                    trow = dict(tracks[tidx])
                    if a.track_title is not None:
                        trow["title"] = concise(a.track_title.strip(), 40)
                    if a.track_note is not None:
                        trow["note"] = concise(a.track_note.strip(), 80)
                if a.parent is not None:
                    raw_p = a.parent.strip()
                    if not raw_p:
                        trow["parent"] = None
                        trow["from"] = None
                    else:
                        p_key = name(raw_p)
                        if p_key == a.track:
                            raise ValueError("A track cannot be its own parent: " + p_key)
                        p_obj = next((t for t in tracks if t.get("key") == p_key), None)
                        if p_obj is None:
                            raise ValueError("Unknown parent track: " + p_key)
                        if p_obj.get("parent"):
                            raise ValueError("Sub-tracks can only be nested one level under a top-level track: " + p_key)
                        if any(t.get("parent") == a.track for t in tracks):
                            raise ValueError("Cannot nest track '%s' under '%s' because it already has sub-tracks." % (a.track, p_key))
                        old_p = trow.get("parent")
                        trow["parent"] = p_key
                        if old_p != p_key and a.from_key is None:
                            trow["from"] = None
                if a.from_key is not None:
                    raw_f = a.from_key.strip()
                    if not raw_f:
                        trow["from"] = None
                    else:
                        eff_parent = trow.get("parent")
                        if not eff_parent:
                            raise ValueError("Set --parent before specifying --from milestone.")
                        f_key = name(raw_f)
                        m_obj = next((m for m in milestones if m.get("key") == f_key), None)
                        if m_obj is None or m_obj.get("track") != eff_parent:
                            raise ValueError("Branch milestone '%s' must exist on parent track '%s'." % (f_key, eff_parent))
                        trow["from"] = f_key
                if tidx is None:
                    tracks.append(trow)
                else:
                    tracks[tidx] = trow
                mutated = True
            if a.remove:
                before = len(milestones)
                milestones = [m for m in milestones if m.get("key") != a.remove]
                if len(milestones) == before:
                    raise ValueError("Unknown milestone key: " + a.remove)
                for t in tracks:
                    if t.get("from") == a.remove:
                        t["from"] = None
                mutated = True
            if a.key:
                idx = next((i for i, m in enumerate(milestones) if m.get("key") == a.key), None)
                if idx is None:
                    if not a.title:
                        raise ValueError("Give --title when adding a new milestone: " + a.key)
                    row = {
                        "key": a.key,
                        "track": a.track or None,
                        "title": concise(a.title.strip(), 48),
                        "status": a.status or "todo",
                        "owner": concise(a.owner.strip(), 24) if a.owner else None,
                        "due": a.due or None,
                        "note": concise(a.note.strip(), 80) if a.note else "",
                        "updated": utc(),
                        "rev": 1,
                    }
                    if a.after is not None:
                        parsed_after = parse_after_keys(a.after, a.key)
                        check_after_acyclic(milestones, a.key, parsed_after)
                        row["after"] = parsed_after
                    milestones.append(row)
                else:
                    row = dict(milestones[idx])
                    if a.track is not None:
                        row["track"] = a.track or None
                    if a.title is not None:
                        row["title"] = concise(a.title.strip(), 48)
                    if a.status is not None:
                        row["status"] = a.status
                    if a.owner is not None:
                        row["owner"] = concise(a.owner.strip(), 24) if a.owner.strip() else None
                    if a.due is not None:
                        row["due"] = a.due or None
                    if a.note is not None:
                        row["note"] = concise(a.note.strip(), 80)
                    if a.after is not None:
                        parsed_after = parse_after_keys(a.after, a.key)
                        check_after_acyclic(milestones, a.key, parsed_after)
                        row["after"] = parsed_after
                    row["updated"] = utc()
                    row["rev"] = int(row.get("rev") or 0) + 1
                    milestones[idx] = row
                mutated = True
            elif any(getattr(a, f, None) is not None for f in ("title", "status", "owner", "due", "note", "after")):
                raise ValueError("Give --key when adding or updating a milestone.")
            if mutated:
                cur["tracks"] = tracks
                cur["milestones"] = milestones
                cur["updated"] = utc()
                cur["updated_by"] = a.me
                marker(root / "roadmap" / "info.json", cur)
            return cur
        if wants_write:
            with DirLock(root / "roadmap"):
                cur = _do_roadmap()
        else:
            cur = _do_roadmap()
        return {"roadmap": cur, "outcomes": collect_outcomes(root, limit=a.limit or 50)}

    if a.action == "focus":
        current = focus_of(me) or {"main": None, "backup": None, "on": None, "note": None}
        changed = {k: getattr(a, k) for k in ("main", "backup", "on", "note") if getattr(a, k) is not None}
        if changed:
            current.update(changed, updated=utc(), rev=int(current.get("rev") or 0) + 1)
            marker(me / "focus.json", current)
            # v2.4: working focus wakes member & records heartbeat; idle/done focus never clears an existing pause.
            on_after = (current.get("on") or "").strip().lower()
            if on_after not in ("idle", "done"):
                pulse(me)
        if a.on is not None and a.on not in ("main", "backup", "idle", "done") and not re.fullmatch(r"pool:[a-z][a-z0-9-]{0,31}", a.on):
            return dict(current, warnings=["已保留原文。推荐 main、backup、idle、done 或 pool:任务代号。"])
        return current

    if a.action == "pool":
        return pool_rows(root)

    if a.action in ("pool-add", "pool-claim", "pool-done"):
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
            if mailbox_id_of(root) != a.expect_box:
                raise ValueError("Mailbox ID does not match the invitation. Check the shared path.")
        dest = member(signal(a.id)) / "sent" / a.id
        msg = load(dest / "info.json")
        pin = current_pin(root)
        is_pinned = bool(pin and pin.get("id") == msg["id"])
        effective_to = all_recipients(root, msg)
        if a.me not in effective_to and not is_pinned:
            raise ValueError("Not addressed to this participant.")
        body = verified_body(dest, msg)
        digest = msg["sha256"]
        if a.action == "read":
            msg = dict(msg, to=effective_to)
            members = [k for k, _ in records(people)]
            _, superseded_by, _ = scan_mail_and_overlays(root, members)
            if msg["id"] in superseded_by:
                msg["superseded_by"] = superseded_by[msg["id"]]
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
            if launch.exists():
                identity = load(launch)
                if identity.get("hold_until") and identity["letter"]["id"] == msg["id"]:
                    msg["hold_until"] = gate_of(root)
            if a.expect_digest and a.expect_digest != digest:
                raise ValueError("Letter digest does not match the invitation. Check the letter ID.")
            if a.ack:
                publish(me / "receipts", a.id, {"id": a.id, "sha256": digest, "read": utc()})
                refresh_pulse_if_present(me)
                return dict(msg, body=body, acknowledged=True)
            return dict(msg, body=body)
        if a.digest != digest:
            raise ValueError("Use the digest returned by the successful read.")
        publish(me / "receipts", a.id, {"id": a.id, "sha256": digest, "read": utc()})
        refresh_pulse_if_present(me)
        return {"acknowledged": a.id}

    if a.action == "wait":
        member(a.on)
        data = {"key": a.key, "on": a.on, "need": a.need}
        if a.default:
            data["default"] = a.default
        if a.ttl is not None:
            data["ttl"] = a.ttl
        if a.priority:
            data["priority"] = a.priority
        if a.due:
            data["due"] = a.due
        if a.via:
            data["via"] = a.via
        if (me / "closed" / a.key).exists():
            raise ValueError("This wait is closed. Use a new key.")
        since = utc()
        stored = dict(data, since=since)
        if a.ttl is not None:
            stored["expires"] = (datetime.fromisoformat(since) + timedelta(minutes=a.ttl)).isoformat()
        if not publish(me / "waiting", a.key, stored):
            old = load(me / "waiting" / a.key / "info.json")
            if any(old.get(k) != v for k, v in data.items()) or any(old.get(k) != data.get(k) for k in ("default", "ttl", "priority", "due", "via")):
                raise ValueError("This key already describes a different wait.")
        mine = focus_of(me) or {}
        return dict(data, next={"backup": mine.get("backup"),
                                "pool_open": [r["key"] for r in pool_rows(root) if r["state"] == "open"]})
    holder = member(a.of) if getattr(a, "of", None) else me
    wait_path = holder / "waiting" / a.key / "info.json"
    if not wait_path.is_file():
        raise ValueError("Unknown wait.")
    if getattr(a, "of", None) and a.of != a.me:
        if load(wait_path).get("on") != a.me:
            raise ValueError("Only the wait creator or its target may close this wait.")
    publish(holder / "closed", a.key, {"closed": utc(), "by": a.me})
    out = {"closed": a.key}
    if getattr(a, "of", None):
        out["of"] = a.of
    return out


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=os.environ.get("MAILROOM_ROOT"))
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="action", required=True)

    start = sub.add_parser("start", help="Open a shared mailbox and post its first assignment.")
    start.add_argument("--by", type=name, default="codex")
    start.add_argument("--id", help="Optional starting letter ID (e.g. o-007); defaults to <by>-001.")
    start.add_argument("--to", type=name, nargs="+", required=True)
    start.add_argument("--subject", required=True)
    start.add_argument("--body", required=True)
    start.add_argument("--hold-until", type=name)

    digest = sub.add_parser("digest", help="Show incremental changes and outstanding human decisions.")
    digest.add_argument("--human", type=name, default="owner")
    digest.add_argument("--me", type=name, help="Only watch activity addressed to this member.")
    digest.add_argument("--cursor", "--since-state", dest="cursor")
    digest.add_argument("--format", choices=["text"], default="text")

    roster = sub.add_parser("rollcall", help="Check aliases, current pin receipts and first letters.")
    roster.add_argument("--compact", action="store_true", help="Print a short per-member readiness summary.")

    sc = sub.add_parser("scorecard", help="Read-only per-member delivery & latency scorecard.")
    sc.add_argument("--human", type=name, default="owner")

    idx = sub.add_parser("index-legacy", help="Build a read-only index of legacy mailbox markdown folders.")
    idx.add_argument("--dir", action="append", required=True, help="Legacy folder to scan. Repeatable.")
    idx.add_argument("--out", help="Write Markdown index to this file.")
    idx.add_argument("--json-out", help="Write JSON index to this file.")

    for action in ("init", "join", "send", "check", "inbox", "catchup", "read", "ack", "wait", "close", "board", "sent", "status",
                   "triage", "pause", "sync", "focus", "quota", "alias", "roadmap", "pool", "pool-add", "pool-claim", "pool-done", "doctor",
                   "release", "invite", "pin", "scope", "add-cc", "resolve-human"):
        cmd = sub.add_parser(action)
        if action in ("init", "join"):
            cmd.add_argument("people", type=name, nargs="+")
            continue
        cmd.add_argument("--me", type=name, default=os.environ.get("MAILROOM_ME"))
        if action in ("read", "ack", "invite", "add-cc", "resolve-human"):
            cmd.add_argument("--id", required=True)
        if action in ("send", "pin"):
            cmd.add_argument("--id", help="Letter ID.")
        if action == "status":
            cmd.add_argument("--id", help="Outgoing letter to check; defaults to your first letter.")
        if action == "doctor":
            cmd.add_argument("--redact", action="store_true", help="Hide local absolute paths in output.")
            cmd.add_argument("--env", action="store_true", help="Include objective CPU/RAM/disk-IO capability probe.")
        if action == "invite":
            cmd.add_argument("--to", type=name, nargs="+", help="Optional subset of recipients.")
        if action == "add-cc":
            cmd.add_argument("--to", type=name, nargs="+", required=True)
        if action == "resolve-human":
            cmd.add_argument("--note")
        if action == "scope":
            cmd.add_argument("--member", type=name, help="Participant to update; omit to list scopes.")
            cmd.add_argument("--prefix", action="append", help="Allowed project-relative path prefix. Repeatable.")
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
            cmd.add_argument("--focus", help="Optional one-line status update to refresh focus.json simultaneously.")
            cmd.add_argument("--on", help="Optional focus lane to set with send (main, backup, idle, done, pool:KEY).")
            cmd.add_argument("--pause", action="store_true", help="Pause monitoring right after posting this letter.")
            cmd.add_argument("--step", action="append", help="Update roadmap milestone status simultaneously (KEY=STATUS). Repeatable.")
            cmd.add_argument("--compact", action="store_true", help="Print one-line compact confirmation instead of JSON.")
            cmd.add_argument("--need-human", action="append", help="Tag human action needed (e.g. 'Codex窗口：当面授权启动').")
            cmd.add_argument("--priority", choices=PRIORITY_TIERS, help="Optional task priority tier: blocking, timed, normal, low.")
            cmd.add_argument("--due", type=due_iso, help="Optional ISO deadline for timed human tasks.")
            cmd.add_argument("--via", choices=REPLY_MODES, help="Suggested human reply channel: tower (default, also allows window) or window (must answer in agent window).")
            cmd.add_argument("--important", action="store_true", help="Mark this letter as important so the tower pins it until owner marks seen.")
            cmd.add_argument("--done", action="append", help="Tag a verifiable real outcome completed by this letter. Repeatable.")
            cmd.add_argument("--gate-owner", help="Mark high-risk action requiring face-to-face owner authorization.")
            cmd.add_argument("--supersede", action="append", help="Explicitly supersede/void an older letter ID.")
            cmd.add_argument("--resolves", action="append", help="Mark --need-human on an older letter ID as resolved.")
            cmd.add_argument("--subject", required=True)
            cmd.add_argument("--body", help="UTF-8 file, or - for standard input (mutually exclusive with --text).")
            cmd.add_argument("--text", help="Short literal inline telegraph body (avoids writing a temp file; verbatim by default).")
            cmd.add_argument("--escape-newlines", action="store_true", help="Decode literal \\n into newlines inside --text.")
            cmd.add_argument("--reply")
        if action in ("triage", "sync"):
            cmd.add_argument("--human", type=name)
            cmd.add_argument("--stale-minutes", type=int, choices=range(1, 10081), metavar="MINUTES")
        if action == "sync":
            cmd.add_argument("--nudge-minutes", type=int, choices=range(1, 10081), metavar="MINUTES",
                             help="Remind me when my last letter is older than this.")
            cmd.add_argument("--compact", action="store_true", help="Print ultra-compact plain-text summary (or NO_CHANGE).")
        if action == "check":
            cmd.add_argument("--pulse", action="store_true", help="Kept for v2.x compat (check pulses by default in v2.4).")
            cmd.add_argument("--no-pulse", action="store_true", help="Read-only check without updating heartbeat.json.")
            cmd.add_argument("--compact", action="store_true", help="Print NO_MAIL or one-line list instead of JSON.")
        if action == "inbox":
            cmd.add_argument("--ack", action="store_true", help="Register receipts for all delivered/superseded letters.")
            cmd.add_argument("--text", action="store_true", help="Print ultra-compact plain text (or NO_MAIL).")
            cmd.add_argument("--limit", type=int, default=5, help="Max unread letters to expand per call (default 5).")
            cmd.add_argument("--max-chars", type=int, default=6000, help="Max total body chars to expand per call (default 6000).")
            cmd.add_argument("--no-pulse", action="store_true", help="Do not update heartbeat.json.")
        if action == "catchup":
            cmd.add_argument("--ack", action="store_true", help="Acknowledge unread letters returned in catchup.")
            cmd.add_argument("--max-chars", type=int, default=8000, help="Max total chars for catchup snapshot (default 8000).")
            cmd.add_argument("--no-pulse", action="store_true", help="Do not update heartbeat.json.")
        if action == "ack":
            cmd.add_argument("--digest", required=True)
        if action in ("wait", "close", "pool-add", "pool-claim", "pool-done"):
            cmd.add_argument("--key", type=name, required=True)
        if action == "close":
            cmd.add_argument("--of", type=name, help="Wait creator ID when the wait target (e.g. owner) closes it.")
        if action == "pause":
            cmd.add_argument("--of", type=name, help="Participant to pause (defaults to --me).")
            cmd.add_argument("--reason", help="Optional reason recorded in the heartbeat marker.")
        if action == "wait":
            cmd.add_argument("--default")
            cmd.add_argument("--ttl", type=ttl_minutes, metavar="MINUTES")
            cmd.add_argument("--priority", choices=PRIORITY_TIERS, help="Optional task priority tier: blocking, timed, normal, low.")
            cmd.add_argument("--due", type=due_iso, help="Optional ISO deadline.")
            cmd.add_argument("--via", choices=REPLY_MODES, help="Suggested human reply channel: tower or window.")
            cmd.add_argument("--on", type=name, required=True)
            cmd.add_argument("--need", required=True)
        if action == "alias":
            cmd.add_argument("--of", type=name, help="Target member ID (defaults to --me).")
            cmd.add_argument("--name", help="Short display name (<=16 chars), e.g. '小织'.")
            cmd.add_argument("--clear", action="store_true", help="Remove display name for this member.")
        if action == "roadmap":
            cmd.add_argument("--summary", help="One-line current project phase summary (<=120 chars).")
            cmd.add_argument("--track", type=name, help="Parallel track key (e.g. a, b, train1).")
            cmd.add_argument("--track-title", help="Track display title (<=40 chars).")
            cmd.add_argument("--track-note", help="Track one-line description (<=80 chars).")
            cmd.add_argument("--parent", help="Optional parent top-level track key for a sub-track; empty string clears.")
            cmd.add_argument("--from", dest="from_key", help="Optional milestone key on parent track where this sub-track branches; empty string clears.")
            cmd.add_argument("--remove-track", type=name, help="Remove a track definition by key (refused if sub-tracks exist).")
            cmd.add_argument("--key", type=name, help="Milestone key to add or update.")
            cmd.add_argument("--title", help="Milestone title (<=48 chars).")
            cmd.add_argument("--status", choices=MILESTONE_STATUSES, help="Milestone status: todo, active, blocked, done.")
            cmd.add_argument("--owner", help="Responsible member ID or short label (e.g. c, 中枢→主设计, 她当面).")
            cmd.add_argument("--due", type=due_or_label, help="Optional ISO deadline or short gate label (e.g. 开群以前).")
            cmd.add_argument("--after", help="Comma-separated prerequisite milestone keys (cross-track allowed); empty string clears.")
            cmd.add_argument("--note", help="Short note for this milestone.")
            cmd.add_argument("--remove", type=name, help="Remove a milestone by key.")
            cmd.add_argument("--limit", type=int, default=50, help="Max aggregated outcomes to return.")
        if action == "focus":
            cmd.add_argument("--main", help="My main task, in one line.")
            cmd.add_argument("--backup", help="What I switch to when the main task is blocked.")
            cmd.add_argument("--on", help="What I am doing right now: main, backup, pool:KEY or idle.")
            cmd.add_argument("--note", help="Short <=15-char plain-language status (no letter IDs or hashes).")
        if action == "quota":
            cmd.add_argument("--of", type=name, help="Target member ID (defaults to --me; allows owner/hub to record).")
            cmd.add_argument("--label", help="Short readable quota summary, e.g. '5h余72%% / 周余86%%'.")
            cmd.add_argument("--pct", type=int, help="Optional primary remaining percentage (0-100) for bar display.")
            cmd.add_argument("--window", help="Optional quota window label, e.g. '5h', '周', 'CU'.")
            cmd.add_argument("--resets", help="Optional reset time text, e.g. '18:00' or '周日'.")
            cmd.add_argument("--note", help="Optional brief extra note.")
            cmd.add_argument("--clear", action="store_true", help="Remove recorded quota for this member.")
        if action == "pool-add":
            cmd.add_argument("--title", required=True)
            cmd.add_argument("--detail", help="Shared relative path or one line of context.")
        if action == "pool-done":
            cmd.add_argument("--result", help="Shared relative path of the output, or the letter that reports it.")
    return parser.parse_args()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    try:
        args = cli()
        result = main(args, defer_inbox_commit=True)
        deferred_commit = None
        if isinstance(result, dict) and "_commit" in result and "payload" in result:
            deferred_commit = result["_commit"]
            result = result["payload"]
        if args.action in ("digest", "catchup"):
            print(result)
        elif args.action == "inbox" and args.text:
            print(format_inbox_text(result))
        elif args.action == "rollcall" and args.compact:
            rows = result["members"]
            print("报到 %d/%d | 置顶 %s" % (sum(row["ready"] for row in rows), len(rows), result["pin"] or "未设置"))
            for row in rows:
                print("%s %s" % (row["member"], "已报到" if row["ready"] else "缺 " + "、".join(row["missing"])))
        elif args.action == "send" and args.compact:
            parts = ["OK %s -> %s" % (result["posted"], ",".join(result["to"]))]
            if result.get("steps"):
                parts.append("steps:" + ",".join(result["steps"]))
            if result.get("monitoring_marker"):
                parts.append("paused")
            print(" | ".join(parts))
            for h in result.get("hints", []):
                print("HINT: " + h)
            for w in result.get("warnings", []):
                print("WARN: " + w)
        elif args.action == "check" and args.compact:
            if not result:
                print("NO_MAIL")
            else:
                for row in result:
                    tags = []
                    if row.get("superseded_by"):
                        tags.append("取代->%s" % row["superseded_by"])
                    if row.get("gate_owner"):
                        tags.append("需当面")
                    if row.get("need_human"):
                        tags.append("待用户")
                    tag_s = (" [" + " ".join(tags) + "]") if tags else ""
                    print("%s %s 《%s》%s" % (row["id"], row["from"], row["subject"], tag_s))
        elif args.action == "sync" and args.compact:
            lines = []
            for t in (result.get("todo") or []):
                lines.append("- " + t)
            for h in (result.get("for_human") or []):
                lines.append("[待用户] %s: %s (%s)" % (h.get("owner", ""), h.get("need", ""), h.get("letter") or h.get("key") or ""))
            for w in (result.get("waits_on_me") or []):
                if w.get("default"):
                    lines.append("[软等待] %s 等你：%s (默认:%s)" % (w.get("owner", ""), w.get("need", ""), w.get("default")))
            for w in (result.get("my_open_waits") or []):
                if w.get("default"):
                    lines.append("[我挂的软等待] 等 %s：%s" % (w.get("on", ""), w.get("need", "")))
            for st in (result.get("stale_peers") or []):
                lines.append("[超时未查信] %s (%s)" % (st.get("member", ""), st.get("last_check", "")))
            print("\n".join(lines) if lines else "NO_CHANGE")
        elif args.action == "read" and args.text:
            if result.get("gate_owner"):
                print(owner_gate_banner(result["gate_owner"]))
            if result.get("superseded_by"):
                print("【提示：本信已被 %s 取代，可跳过】" % result["superseded_by"])
            print("%s《%s》 %s → %s  回复：%s  摘要：%s%s\n" % (
                result["id"], result["subject"], result["from"], "、".join(result["to"]),
                result["reply"] or "无", result["sha256"], "  [已登记已读]" if result.get("acknowledged") else ""))
            print(result["body"])
            if result.get("need_human"):
                items = result["need_human"] if isinstance(result["need_human"], list) else [result["need_human"]]
                print("【需用户介入】" + "；".join(items))
            if result.get("hold_until"):
                print(gate_notice(result["hold_until"]))
            for entry in result.get("artifacts", []):
                print("附件 %s  SHA-256 %s" % (entry["path"], entry["short"]))
            for check in result.get("artifact_checks", []):
                print("%s  %s" % (check["path"], check["state"]))
        else:
            print(json.dumps(result, ensure_ascii=False))
        sys.stdout.flush()
        if deferred_commit is not None:
            commit_inbox_receipts(*deferred_commit)
    except (OSError, ValueError, KeyError, TimeoutError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
