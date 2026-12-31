"""AgentMailroom v2.3 Multi-Mailbox Air-Traffic-Control Tower (0-Token, 100% Read-Only).

Zero external dependencies (Python 3.8+ stdlib + tkinter for GUI). Zero LLM tokens.
Never writes a single byte to any mailbox.

Modes:
  --once       Print compact CLI radar + human-action queue + latest narrative and exit.
  --watch N    Refresh CLI radar every N seconds.
  --pill       3-State Clickable 28px Dynamic-Island Micro-Pill:
                 State 1: 28px frameless pill (cross-virtual-desktop on Win11)
                 State 2: Hover mini-radar popover
                 State 3: Click to expand Full Command Panel (Human Queue + Live Timeline + Reader + Member Pulse)
  --panel      Launch directly into the Full Command Panel.

Project configuration (no hardcoded personal paths):
  --project "desktop:Label:/path/to/mailbox"   (repeatable)
  --projects-file projects.json                (JSON list of {"desktop","label","root"})
"""
import argparse
import hashlib
import importlib.util
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone, timedelta
from functools import lru_cache
from pathlib import Path

_CACHE_VERSION = 1
_CACHE_DIR_PROVIDER = None
_MEM_CACHE = {}           # canon_root -> {"data": dict, "lock": Lock}
_MEM_CACHE_GUARD = threading.Lock()


def set_cache_dir(provider):
    """Register a local directory (Path or 0-arg callable returning Path) for read-only scan caches.
    Never writes inside any mailbox; safe to call multiple times (e.g. after --state-dir).
    """
    global _CACHE_DIR_PROVIDER
    _CACHE_DIR_PROVIDER = provider


def _canon_root(root_str):
    text = str(root_str or "").strip()
    try:
        return os.path.normcase(os.path.normpath(os.path.abspath(text)))
    except OSError:
        return os.path.normcase(os.path.normpath(text))


def _cache_file(canon):
    prov = _CACHE_DIR_PROVIDER
    if prov is None:
        return None
    try:
        folder = Path(prov() if callable(prov) else prov)
    except Exception:
        return None
    tag = hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]
    return folder / ("scan-%s.json" % tag)


def _get_cache_slot(root_str):
    canon = _canon_root(root_str)
    with _MEM_CACHE_GUARD:
        slot = _MEM_CACHE.get(canon)
        if slot is None:
            slot = {"canon": canon, "lock": threading.Lock(), "data": None, "path": None}
            _MEM_CACHE[canon] = slot
    return slot


def _load_root_cache(slot):
    path = _cache_file(slot["canon"])
    if slot["data"] is not None and slot["path"] == path:
        return slot["data"], path
    data = None
    if path is not None and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("v") == _CACHE_VERSION and raw.get("root") == slot["canon"]:
                if all(isinstance(raw.get(k), dict) for k in ("sent", "receipts", "human_done", "cc")):
                    data = raw
        except (OSError, ValueError):
            data = None
    if data is None:
        data = {"v": _CACHE_VERSION, "root": slot["canon"], "sent": {}, "receipts": {}, "human_done": {}, "cc": {}}
    slot["data"] = data
    slot["path"] = path
    return data, path


def _save_root_cache(path, data):
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".%d.tmp" % threading.get_ident())
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except Exception:
            pass


def _scan_dir_entries(folder: Path):
    """Fast scandir returning [(name, dir_mtime_ns), ...] for non-hidden subdirectories."""
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                    out.append((e.name, e.stat(follow_symlinks=False).st_mtime_ns))
                except OSError:
                    continue
    except OSError:
        return []
    out.sort(key=lambda x: x[0])
    return out


def _sync_sent(root: Path, who: str, cache_sent: dict):
    """Incrementally sync immutable sent/<key>/info.json metadata for one participant."""
    folder = root / "participants" / who / "sent"
    entries = _scan_dir_entries(folder)
    prev = cache_sent.get(who)
    if not isinstance(prev, dict):
        prev = {}
    live_keys = {k for k, _ in entries}
    dirty = False
    for stale in list(prev.keys()):
        if stale not in live_keys:
            del prev[stale]
            dirty = True

    n = len(entries)
    # On small mailboxes (<=60 letters) or the 10 most recently modified letters, also verify info.json
    # (mtime_ns, size) so even in-place edits by tests are detected immediately; historical letters in
    # huge mailboxes reuse cached metadata with 0 extra syscalls.
    if n <= 60:
        verify_idx = set(range(n))
    else:
        verify_idx = set(sorted(range(n), key=lambda k: entries[k][1])[-10:])
    result = []
    for idx, (key, dm) in enumerate(entries):
        rec = prev.get(key)
        hit = False
        if isinstance(rec, list) and len(rec) == 3 and isinstance(rec[2], dict):
            if idx not in verify_idx:
                hit = True
            else:
                try:
                    st = (folder / key / "info.json").stat()
                    if st.st_mtime_ns == rec[0] and st.st_size == rec[1]:
                        hit = True
                except OSError:
                    prev.pop(key, None)
                    dirty = True
                    continue
        if hit:
            result.append((key, rec[2]))
            continue
        info = folder / key / "info.json"
        try:
            st = info.stat()
            msg = load_json(info)
        except (OSError, ValueError):
            if key in prev:
                prev.pop(key, None)
                dirty = True
            continue
        if not isinstance(msg, dict):
            continue
        prev[key] = [st.st_mtime_ns, st.st_size, msg]
        dirty = True
        result.append((key, msg))

    if cache_sent.get(who) is not prev:
        cache_sent[who] = prev
        if prev:
            dirty = True
    return result, dirty


def _sync_receipts(root: Path, who: str, cache_rcp: dict):
    """Incrementally sync receipts/<key>/info.json -> {key: {'read': iso}} with 0 opens on cache hit."""
    folder = root / "participants" / who / "receipts"
    entries = _scan_dir_entries(folder)
    prev = cache_rcp.get(who)
    if not isinstance(prev, dict):
        prev = {}
    live_keys = {k for k, _ in entries}
    dirty = False
    for stale in list(prev.keys()):
        if stale not in live_keys:
            del prev[stale]
            dirty = True

    out = {}
    for key, _dm in entries:
        rec = prev.get(key)
        if isinstance(rec, str):
            out[key] = {"read": rec} if rec else {}
            continue
        info = folder / key / "info.json"
        try:
            d = load_json(info)
        except (OSError, ValueError):
            if key in prev:
                prev.pop(key, None)
                dirty = True
            continue
        read_iso = d.get("read") if isinstance(d, dict) and isinstance(d.get("read"), str) else ""
        prev[key] = read_iso
        dirty = True
        out[key] = {"read": read_iso} if read_iso else {}

    if cache_rcp.get(who) is not prev:
        cache_rcp[who] = prev
        if prev:
            dirty = True
    return out, dirty


def _sync_human_done(root: Path, who: str, cache_hd: dict):
    """Incrementally sync human_done/<key>/info.json presence (never parses unused JSON)."""
    folder = root / "participants" / who / "human_done"
    entries = _scan_dir_entries(folder)
    prev = cache_hd.get(who)
    if not isinstance(prev, dict):
        prev = {}
    live_keys = {k for k, _ in entries}
    dirty = False
    for stale in list(prev.keys()):
        if stale not in live_keys:
            del prev[stale]
            dirty = True

    out = set()
    for key, _dm in entries:
        if prev.get(key) == 1:
            out.add(key)
            continue
        if (folder / key / "info.json").is_file():
            prev[key] = 1
            dirty = True
            out.add(key)
        elif key in prev:
            del prev[key]
            dirty = True

    if cache_hd.get(who) is not prev:
        cache_hd[who] = prev
        if prev:
            dirty = True
    return out, dirty


def _sync_cc(root: Path, who: str, cache_cc: dict):
    """Scan participants/<who>/cc ONCE per participant instead of N stat() calls per letter."""
    cc_root = root / "participants" / who / "cc"
    entries = _scan_dir_entries(cc_root)
    prev = cache_cc.get(who)
    if not isinstance(prev, dict):
        prev = {}
    live_keys = {k for k, _ in entries}
    dirty = False
    for stale in list(prev.keys()):
        if stale not in live_keys:
            del prev[stale]
            dirty = True

    out = {}
    for key, dm in entries:
        rec = prev.get(key)
        if isinstance(rec, list) and len(rec) == 2 and rec[0] == dm and isinstance(rec[1], list):
            out[key] = rec[1]
            continue
        peers = [peer for peer, _ in _scan_dir_entries(cc_root / key) if (cc_root / key / peer / "info.json").is_file()]
        try:
            dm = (cc_root / key).stat().st_mtime_ns
        except OSError:
            pass
        prev[key] = [dm, peers]
        dirty = True
        out[key] = peers

    if cache_cc.get(who) is not prev:
        cache_cc[who] = prev
        if prev:
            dirty = True
    return out, dirty


def cached_sent_records(root: Path, who: str):
    """Return [(key, msg_dict), ...] for one participant using the shared local scan cache."""
    slot = _get_cache_slot(str(root))
    with slot["lock"]:
        data, path = _load_root_cache(slot)
        items, dirty = _sync_sent(Path(root), who, data["sent"])
        if dirty:
            _save_root_cache(path, data)
        return items

def local_tz():
    return datetime.now().astimezone().tzinfo


def load_json(path: Path):
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * 2 ** attempt)


def parse_iso(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def records(folder: Path):
    if folder.exists():
        for item in sorted(folder.iterdir()):
            if not item.name.startswith(".") and item.is_dir():
                info = item / "info.json"
                if info.is_file():
                    try:
                        yield item.name, load_json(info)
                    except (OSError, ValueError):
                        continue


def fmt_age(mins):
    if mins is None:
        return "无记录"
    if mins < 1:
        return "刚刚"
    if mins < 60:
        return f"{int(round(mins))}m前"
    hrs = mins / 60.0
    if hrs < 24:
        return f"{hrs:.1f}h前"
    return f"{hrs / 24.0:.1f}天前"


def concise(value, limit=60):
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def optional_json(path):
    try:
        return load_json(path) if path.is_file() else None
    except (ValueError, OSError):
        return None


@lru_cache(maxsize=1)
def discussion_kernel():
    """Use the packaged kernel's visibility policy. Never import from a mailbox."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "mailroom.py"
    if not script.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_tower_mailroom", script)
    kernel = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kernel)
    return kernel if hasattr(kernel, "discussion_view") else None


def scan_discussions(root, human):
    parent = root / "discussions"
    if not parent.is_dir():
        return []
    kernel = discussion_kernel()
    if kernel is None:
        return []
    topics = []
    for folder in kernel.topic_dirs(parent):
        try:
            meta, entries = kernel.discussion_snapshot(folder)
            if human != "owner" and human not in meta["members"] and human != meta["chair"]:
                if not kernel.manages(root, human):
                    continue
            view = kernel.discussion_view(meta, entries, human)
            topics.append({"meta": view["meta"], "entries": view["entries"],
                           "submitted": view["submitted"], "pending": view["pending"]})
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return topics


def project_summary(root, participants):
    data = optional_json(root / "project.json")
    if not isinstance(data, dict):
        data = {}
    count = len(participants)
    kernel = discussion_kernel()
    leads, roles = kernel.seats(data, participants) if kernel else ([], {})
    mode = data.get("mode")
    if mode not in ("solo", "duo", "team"):
        mode = "solo" if count <= 2 else "duo" if count == 3 else "team"
    return {"mode": mode, "goal": data["goal"] if isinstance(data.get("goal"), str) else "",
            "archived": data.get("archived") is True, "leads": leads, "roles": roles}


def event_time(value):
    stamp = parse_iso(value) if isinstance(value, str) else None
    if stamp is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def showcase_items(root):
    data = optional_json(root / "showcase" / "items.json")
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    items = [row for row in rows if isinstance(row, dict)
             and all(isinstance(row.get(k), str) and row[k] for k in ("id", "title", "updated"))]
    return sorted(items, key=lambda r: (r.get("pinned") is True, event_time(r["updated"]),
                                        len(r["id"]), r["id"]), reverse=True)


def kb_items(root):
    """v3.1.0: lock-free read-only scan of mailbox/kb/kb-*.json metadata (bodies loaded on demand)."""
    folder = root / "kb"
    if not folder.is_dir():
        return []
    rows = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    for p in entries:
        if not p.is_file() or p.suffix != ".json" or not p.stem.startswith("kb-"):
            continue
        num_s = p.stem[3:]
        if not num_s.isdigit():
            continue
        row = optional_json(p)
        if not isinstance(row, dict) or row.get("id") != p.stem or not isinstance(row.get("title"), str):
            continue
        rows.append(row)
    rows.sort(key=lambda r: (
        r.get("pinned") is True,
        (r.get("status") or "active") == "active",
        len(r.get("verified_by") or []),
        str(r.get("updated_at") or ""),
        int(r["id"][3:]),
    ), reverse=True)
    return rows


def aggregate_progress(base, letters, outcomes):
    """Read the full scan, before the legacy 20-letter and 50-outcome display limits."""
    events = []

    def event(kind, key, ts, title, actor, ref, detail="", step=""):
        if not isinstance(ts, str) or not parse_iso(ts):
            return
        events.append({"id": kind + ":" + key, "ts": ts, "kind": kind, "title": title or "",
                       "detail": detail or "", "actor": actor or "", "ref": ref, "step": step or ""})

    roadmap = base["roadmap"]
    milestones = roadmap.get("milestones") if isinstance(roadmap, dict) else None
    progress = base["roadmap_progress"]
    for m in milestones if isinstance(milestones, list) else []:
        if not isinstance(m, dict) or not isinstance(m.get("key"), str):
            continue
        status = m.get("status")
        progress[status if status in ("todo", "active", "blocked", "done") else "todo"] += 1
        progress["total"] += 1
        if status == "done":
            key = m["key"]
            event("milestone_done", key, m.get("done_at") or m.get("updated"), m.get("title") or key,
                  m.get("done_by") or m.get("owner"), key, m.get("note"), key)
    if progress["total"]:
        progress["pct"] = round(100 * progress["done"] / progress["total"])

    counts = {}
    for row in outcomes:
        ref = row.get("letter") or row["key"]
        prefix = row["kind"] + ":" + ref
        counts[prefix] = counts.get(prefix, 0) + 1
        event("outcome", "%s:%d" % (prefix, counts[prefix]), row["at"], row["text"],
              row["by"], ref, row.get("result") or row.get("subject"))
    for msg in letters:
        if msg["important"]:
            event("important_letter", msg["id"], msg["sent"], msg["subject"], msg["from"], msg["id"])
    for item in base["showcase"]:
        event("showcase", item["id"], item.get("created") or item["updated"], item["title"], item.get("by"),
              item["id"], item.get("note"), item.get("step"))
    for topic in base["discussions"]:
        meta = topic["meta"]
        verdict = meta.get("verdict")
        if meta["phase"] == "closed" and isinstance(verdict, dict):
            event("verdict", meta["id"], verdict.get("ts") or meta.get("updated"), meta.get("title"),
                  verdict.get("by"), meta["id"], verdict.get("summary"), verdict.get("step"))
    events.sort(key=lambda e: (event_time(e["ts"]), e["id"]), reverse=True)
    base["chronicle"] = events[:60]


def scan_mailbox(desktop: str, label: str, root_str: str, human: str = "owner", now=None):
    """Read-only scan of a format-1 mailbox through v3.0."""
    root = Path(root_str)
    now = now or datetime.now(timezone.utc)
    base = {
        "desktop": desktop,
        "label": label,
        "root": root_str,
        "level": "grey",      # red | yellow | green | grey | dormant
        "icon": "⚪",
        "status_text": "未初始化",
        "total_letters": 0,
        "latest": None,
        "timeline": [],       # newest 20 letters with badges and body path
        "project_meta": {"mode": "solo", "goal": "", "archived": False, "leads": [], "roles": {}},
        "members": [],
        "discussions": [],
        "roadmap_progress": {"done": 0, "active": 0, "blocked": 0, "todo": 0, "total": 0, "pct": 0},
        "showcase": [],
        "kb": [],
        "chronicle": [],      # mixed project events, independent of the letter timeline
        "human_queue": [],    # blocking agent items (red light on pill)
        "human_tasks": [],    # v2.4: all 4-tier agent tasks (blocking/timed/normal/low)
        "soft_waits": [],     # soft owner waits (with default)
        "peer_waits": [],     # agent waiting on agent
        "unread_alerts": [],  # non-paused agent with unread >= 3 and >= 10m
        "active_members": [],
        "standby_members": [],
        "paused_members": [],
        "idle_members": [],
        "member_rows": [],    # per-member rich status with stale-focus auto-fallback
        "participants": [],
        "aliases": {},        # v2.4: who -> display name
        "roadmap": None,      # v2.4: milestones from roadmap/info.json
        "roadmap_stale": {"letters_since": 0, "verdicts_since": 0, "stale": False},
        "outcomes": [],       # v2.4: aggregated send --done + pool-done outcomes
        "pin": None,
        "hint": "",
    }
    if not (root / "format" / "info.json").is_file():
        return base

    people_dir = root / "participants"
    participants = [k for k, _ in records(people_dir)]
    base["participants"] = participants
    base["project_meta"] = project_summary(root, participants)
    base["discussions"] = scan_discussions(root, human)
    base["members"] = base["member_rows"]
    base["showcase"] = showcase_items(root)
    base["kb"] = kb_items(root)
    pin_path = root / "pin" / "info.json"
    if pin_path.is_file():
        try:
            base["pin"] = load_json(pin_path)
        except (OSError, ValueError):
            pass
    rm_path = root / "roadmap" / "info.json"
    if rm_path.is_file():
        try:
            base["roadmap"] = load_json(rm_path)
        except (OSError, ValueError):
            pass

    receipts = {}
    human_done = set()
    aliases = {}
    sent_by_who = {}
    cc_by_who = {}
    slot = _get_cache_slot(root_str)
    with slot["lock"]:
        cache_data, cache_path = _load_root_cache(slot)
        cache_dirty = False
        live_people = set(participants)
        for bucket in ("sent", "receipts", "human_done", "cc"):
            for stale_who in list(cache_data[bucket].keys()):
                if stale_who not in live_people:
                    del cache_data[bucket][stale_who]
                    cache_dirty = True
        for who in participants:
            p = people_dir / who
            rcp, d1 = _sync_receipts(root, who, cache_data["receipts"])
            receipts[who] = rcp
            hd, d2 = _sync_human_done(root, who, cache_data["human_done"])
            human_done.update(hd)
            s_rows, d3 = _sync_sent(root, who, cache_data["sent"])
            sent_by_who[who] = s_rows
            cc_map, d4 = _sync_cc(root, who, cache_data["cc"])
            cc_by_who[who] = cc_map
            if d1 or d2 or d3 or d4:
                cache_dirty = True
            al_path = p / "alias.json"
            if al_path.is_file():
                try:
                    al = load_json(al_path)
                    if al and al.get("name"):
                        aliases[who] = al["name"]
                except (OSError, ValueError):
                    pass
        if cache_dirty:
            _save_root_cache(cache_path, cache_data)
    base["aliases"] = aliases

    # Pass 1: collect letters, extra CCs, supersedes, resolves, done outcomes
    letters = []
    outcomes = []
    superseded_by = {}
    for who in participants:
        p = people_dir / who
        cc_map = cc_by_who.get(who) or {}
        for key, msg in sent_by_who.get(who) or ():
            extra_cc = cc_map.get(key) or ()
            eff_to = sorted(set(msg.get("to", [])) | set(extra_cc))
            for old in msg.get("supersedes") or []:
                superseded_by[old] = key
                human_done.add(old)
            for old in msg.get("resolves") or []:
                human_done.add(old)
            sent_dt = parse_iso(msg.get("sent"))
            age_m = (now - sent_dt).total_seconds() / 60.0 if sent_dt else None
            done_list = [s.strip() for s in (msg.get("done") or []) if isinstance(s, str) and s.strip()]
            for dt_item in done_list:
                outcomes.append({
                    "kind": "letter_done",
                    "by": msg.get("from", who),
                    "at": msg.get("sent", ""),
                    "at_local": sent_dt.astimezone().strftime("%m-%d %H:%M") if sent_dt else "",
                    "text": dt_item,
                    "letter": key,
                    "subject": msg.get("subject", ""),
                    "artifacts": [a.get("path") for a in (msg.get("artifacts") or []) if isinstance(a, dict) and a.get("path")],
                })
            letters.append({
                "id": key,
                "from": msg.get("from", who),
                "to": eff_to,
                "subject": msg.get("subject", ""),
                "sent": msg.get("sent", ""),
                "sent_dt": sent_dt,
                "sent_local": sent_dt.astimezone().strftime("%m-%d %H:%M") if sent_dt else "",
                "age_min": age_m,
                "need_human": msg.get("need_human"),
                "human_options": msg.get("human_options"),
                "priority": msg.get("priority"),
                "due": msg.get("due"),
                "via": msg.get("via"),
                "important": bool(msg.get("important")),
                "done": done_list,
                "gate_owner": msg.get("gate_owner"),
                "artifacts": msg.get("artifacts") or [],
                "letter_path": str(p / "sent" / key / "letter.md"),
            })

    # Also aggregate pool-done outcomes
    for pkey, ptask in records(root / "pool"):
        done_path = root / "pool" / pkey / "done" / "info.json"
        if done_path.is_file():
            try:
                dinfo = load_json(done_path)
                ddt = parse_iso(dinfo.get("at"))
                outcomes.append({
                    "kind": "pool_done",
                    "by": dinfo.get("by") or ptask.get("by"),
                    "at": dinfo.get("at") or "",
                    "at_local": ddt.astimezone().strftime("%m-%d %H:%M") if ddt else "",
                    "text": ptask.get("title") or pkey,
                    "key": pkey,
                    "result": dinfo.get("result"),
                })
            except (OSError, ValueError):
                pass
    outcomes.sort(key=lambda x: (x.get("at") or "", x.get("letter") or x.get("key") or ""), reverse=True)
    base["outcomes"] = outcomes[:50]
    aggregate_progress(base, letters, outcomes)

    letters.sort(key=lambda x: (x["sent"], x["id"]))
    for l in letters:
        l["superseded_by"] = superseded_by.get(l["id"])
        l["unread_by"] = [r for r in l["to"] if r != human and l["id"] not in receipts.get(r, {})]
        badges = []
        if l.get("superseded_by"):
            badges.append("已取代→" + l["superseded_by"])
        if l.get("gate_owner"):
            badges.append("需当面:" + concise(l["gate_owner"], 14))
        if l.get("need_human") and l["id"] not in human_done:
            badges.append("待你处理")
        if l.get("done"):
            badges.append(f"成果{len(l['done'])}")
        if l.get("artifacts"):
            badges.append(f"附件{len(l['artifacts'])}")
        l["badges"] = badges

    base["total_letters"] = len(letters)
    base["latest"] = letters[-1] if letters else None
    base["timeline"] = list(reversed(letters[-20:]))

    valid_tiers = ("blocking", "timed", "normal", "low")

    # Pass 2: unified human tasks (4 tiers) & legacy human_queue (blocking only)
    for l in letters:
        nh = l.get("need_human")
        if nh and l["id"] not in human_done:
            items = nh if isinstance(nh, list) else [nh]
            raw_tier = (l.get("priority") or "").strip().lower()
            tier = raw_tier if raw_tier in valid_tiers else ("timed" if l.get("due") else "blocking")
            raw_via = (l.get("via") or "").strip().lower()
            via = "window" if l.get("gate_owner") else (raw_via if raw_via in ("tower", "window") else "tower")
            raw_opts = l.get("human_options") if isinstance(l.get("human_options"), list) else []
            opts = [[str(x).strip() for x in g if str(x).strip()][:8] for g in raw_opts if isinstance(g, list)][:12]
            art_names = []
            for a in l.get("artifacts") or []:
                if isinstance(a, dict) and a.get("path"):
                    art_names.append(str(a["path"]).rsplit("/", 1)[-1])
            entry = {
                "kind": "need_human",
                "from": l["from"],
                "key": l["id"],
                "source_letter_id": l["id"],
                "tier": tier,
                "due": l.get("due"),
                "via": via,
                "need": "；".join(items),
                "items": items,
                "options": opts,
                "arts": art_names[:8],
                "gate_owner": l.get("gate_owner"),
                "age_min": l["age_min"],
                "letter_path": l["letter_path"],
                "scope": "agent",
            }
            base["human_tasks"].append(entry)
            if tier == "blocking":
                base["human_queue"].append(entry)

    peers = [who for who in participants if who != human]
    for who in peers:
        p = people_dir / who
        hb = load_json(p / "heartbeat.json") if (p / "heartbeat.json").is_file() else None
        focus = load_json(p / "focus.json") if (p / "focus.json").is_file() else None
        my_sent = [l for l in letters if l["from"] == who]
        last_sent = my_sent[-1] if my_sent else None
        last_read_dts = [parse_iso(r.get("read")) for r in receipts.get(who, {}).values() if parse_iso(r.get("read"))]
        last_chk_dt = parse_iso(hb.get("last_check")) if hb and hb.get("last_check") else None
        paused_dt = parse_iso(hb.get("paused")) if hb and hb.get("paused") else None
        f_updated = parse_iso(focus.get("updated")) if focus else None
        on_val = (focus.get("on") or "").strip().lower() if focus else ""

        unpause_candidates = [d for d in ([last_chk_dt] + ([last_sent["sent_dt"]] if last_sent and last_sent["sent_dt"] else []) + last_read_dts) if d]
        if f_updated and on_val not in ("idle", "done"):
            unpause_candidates.append(f_updated)
        latest_unpause = max(unpause_candidates) if unpause_candidates else None
        is_paused = bool(paused_dt and (latest_unpause is None or paused_dt >= latest_unpause))

        act_candidates = list(unpause_candidates)
        if f_updated and not is_paused:
            act_candidates.append(f_updated)
        last_act_dt = max(act_candidates) if act_candidates else None
        act_age_m = (now - last_act_dt).total_seconds() / 60.0 if last_act_dt else None

        if is_paused:
            state_tag = "paused"
            base["paused_members"].append(who)
        elif act_age_m is not None and act_age_m <= 20.0:
            sent_after_idle_focus = bool(
                last_sent and last_sent["sent_dt"] and last_sent["age_min"] is not None and last_sent["age_min"] <= 15.0
                and (f_updated is None or last_sent["sent_dt"] >= f_updated)
            )
            if on_val in ("idle", "done") and not sent_after_idle_focus:
                state_tag = "standby"
                base["standby_members"].append(who)
            else:
                state_tag = "active"
                base["active_members"].append(who)
        else:
            state_tag = "idle"
            base["idle_members"].append(who)

        # Stale-focus auto-fallback: if focus.updated is >30m older than last_sent, show latest sent subject instead.
        focus_text = ""
        focus_stale = False
        if focus and (focus.get("note") or focus.get("main")):
            focus_text = focus.get("note") or focus.get("main") or ""
            if last_sent and last_sent["sent_dt"] and (not f_updated or (last_sent["sent_dt"] - f_updated).total_seconds() > 1800):
                focus_stale = True
                focus_text = f"{last_sent['id']} {last_sent['subject']}（焦点已过时，显示最新发信）"
        elif last_sent:
            focus_text = f"{last_sent['id']} {last_sent['subject']}"

        # Unread backlog for this peer (ignoring superseded letters; paused members never alert!)
        unseen = [l for l in letters if who in l["to"] and not l.get("superseded_by") and l["id"] not in receipts.get(who, {})]
        paused_unread_count = len(unseen) if is_paused else 0
        if not is_paused and len(unseen) >= 3 and unseen[0]["age_min"] is not None and unseen[0]["age_min"] >= 10:
            base["unread_alerts"].append({"who": who, "count": len(unseen), "oldest_min": unseen[0]["age_min"]})

        # Optional wait-expiry marker written by pollers when exiting on timeout (v3.0.2)
        watch_expired = ""
        we = optional_json(p / "watch_expired.json")
        if isinstance(we, dict) and we.get("expired_at"):
            we_dt = parse_iso(we.get("expired_at"))
            if we_dt:
                if we_dt.tzinfo is None:
                    we_dt = we_dt.replace(tzinfo=timezone.utc)
                if (now - we_dt).total_seconds() <= 86400 and (last_act_dt is None or we_dt >= last_act_dt):
                    watch_expired = we.get("expired_at")

        seat = base["project_meta"]["roles"].get(who, {})
        base["member_rows"].append({
            "who": who,
            "is_lead": who in base["project_meta"]["leads"],
            "role": seat.get("role", ""),
            "squad": seat.get("squad", ""),
            "alias": aliases.get(who),
            "state": state_tag,
            "sent_count": len(my_sent),
            "unread_count": len(unseen),
            "paused_unread_count": paused_unread_count,
            "last_active_min": act_age_m,
            "focus_on": (focus.get("on") if focus else None) or "-",
            "focus_text": concise(focus_text, 72),
            "focus_stale": focus_stale,
            "watch_expired": watch_expired,
        })

        for k, v in records(p / "waiting"):
            if (p / "closed" / k).exists():
                continue
            exp = parse_iso(v.get("expires"))
            if exp and exp <= now:
                continue
            since_dt = parse_iso(v.get("since"))
            age_m = (now - since_dt).total_seconds() / 60.0 if since_dt else None
            raw_tier = (v.get("priority") or "").strip().lower()
            if raw_tier in valid_tiers:
                tier = raw_tier
            elif v.get("default"):
                tier = "normal"
            elif v.get("due"):
                tier = "timed"
            else:
                tier = "blocking"
            raw_via = (v.get("via") or "").strip().lower()
            via = raw_via if raw_via in ("tower", "window") else "tower"
            entry = {
                "kind": "wait",
                "from": who,
                "key": k,
                "source_letter_id": None,
                "on": v.get("on"),
                "tier": tier,
                "due": v.get("due"),
                "via": via,
                "need": v.get("need", ""),
                "default": v.get("default"),
                "age_min": age_m,
                "letter_path": None,
                "scope": "agent",
            }
            if v.get("on") == human:
                base["human_tasks"].append(entry)
                if tier == "blocking":
                    base["human_queue"].append(entry)
                else:
                    base["soft_waits"].append(entry)
            else:
                base["peer_waits"].append(entry)

    # Sort human queue / tasks: tier priority then newest/most urgent
    tier_rank = {"blocking": 0, "timed": 1, "normal": 2, "low": 3}
    base["human_queue"].sort(key=lambda x: (x["age_min"] if x["age_min"] is not None else 1e9))
    base["human_tasks"].sort(key=lambda x: (tier_rank.get(x.get("tier"), 9), x["age_min"] if x["age_min"] is not None else 1e9))

    # Determine traffic-light level (quiet/dormant projects never show yellow alert!)
    latest_age = base["latest"]["age_min"] if base["latest"] else None
    n_peers = len(peers)
    n_active = len(base["active_members"])
    n_standby = len(base["standby_members"])
    all_dormant = bool(n_peers > 0 and n_active == 0 and n_standby == 0 and not base["human_queue"] and not base["unread_alerts"])
    archived_quiet = bool(latest_age is not None and latest_age > 720 and n_active == 0 and n_standby == 0)

    if base["human_queue"]:
        base["level"], base["icon"], base["status_text"] = "red", "🔴", f"待你处理({len(base['human_queue'])})"
        base["hint"] = concise(base["human_queue"][0]["need"], 48)
    elif base["unread_alerts"]:
        a0 = base["unread_alerts"][0]
        base["level"], base["icon"], base["status_text"] = "yellow", "🟡", f"{a0['who']}积压{a0['count']}封"
        base["hint"] = f"{a0['who']} 最早未读 {fmt_age(a0['oldest_min'])}"
    elif archived_quiet or all_dormant:
        base["level"], base["icon"], base["status_text"] = "dormant", "⚪", "已休眠"
        if latest_age is not None:
            base["hint"] = f"末信 {base['latest']['id']} ({fmt_age(latest_age)})" if base["latest"] else "全员休眠中"
        else:
            base["hint"] = "全员休眠中"
    elif n_active > 0:
        base["level"], base["icon"], base["status_text"] = "green", "🟢", f"运行中({n_active}/{n_peers})"
        if base["latest"]:
            base["hint"] = f"{base['latest']['id']} {concise(base['latest']['subject'], 42)}"
    elif n_standby > 0:
        base["level"], base["icon"], base["status_text"] = "grey", "⚪", f"待命中({n_standby}/{n_peers})"
        if base["latest"]:
            base["hint"] = f"末信 {base['latest']['id']} ({fmt_age(latest_age)})"
    else:
        base["level"], base["icon"], base["status_text"] = "dormant", "⚪", "已休眠"
        if base["latest"]:
            base["hint"] = f"末信 {base['latest']['id']} ({fmt_age(latest_age)})"
    # v3.0.2: roadmap staleness telemetry (count new non-superseded letters & closed verdicts since roadmap.updated)
    rm_upd = parse_iso((base.get("roadmap") or {}).get("updated")) if isinstance(base.get("roadmap"), dict) else None
    if rm_upd and rm_upd.tzinfo is None:
        rm_upd = rm_upd.replace(tzinfo=timezone.utc)
    n_let_since = sum(1 for l in letters if not l.get("superseded_by") and l.get("sent_dt") and (rm_upd is None or l["sent_dt"] > rm_upd))
    n_ver_since = 0
    for d in base.get("discussions") or []:
        dm = d.get("meta") if isinstance(d, dict) else None
        if isinstance(dm, dict) and dm.get("phase") == "closed":
            vdt = parse_iso(((dm.get("verdict") or {}).get("ts")) or dm.get("updated"))
            if vdt and vdt.tzinfo is None:
                vdt = vdt.replace(tzinfo=timezone.utc)
            if vdt and (rm_upd is None or vdt > rm_upd):
                n_ver_since += 1
    base["roadmap_stale"] = {
        "letters_since": n_let_since,
        "verdicts_since": n_ver_since,
        "stale": bool(n_let_since >= 6 or n_ver_since >= 2),
    }
    return base


def load_projects(args):
    projects = []
    if args.projects_file:
        data = load_json(Path(args.projects_file))
        for item in data:
            projects.append((item.get("desktop", "proj"), item["label"], item["root"]))
    for raw in args.project or []:
        parts = raw.split(":", 2)
        if len(parts) != 3:
            raise ValueError("Use --project 'desktop:Label:Path' format: " + raw)
        projects.append((parts[0], parts[1], parts[2]))
    if not projects:
        for cand in (Path.cwd() / "tower-projects.json", Path(__file__).resolve().parent / "tower-projects.json"):
            if cand.is_file():
                for item in load_json(cand):
                    projects.append((item.get("desktop", "proj"), item["label"], item["root"]))
                break
    return projects


def print_cli(projects, human):
    now_str = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    print(f"=== AgentMailroom v2.3 塔台雷达 [{now_str}] ===")
    if not projects:
        print("未配置项目。请传入 --project '桌面:项目名:信箱路径' 或 --projects-file projects.json。")
        return
    for desktop, label, root in projects:
        s = scan_mailbox(desktop, label, root, human=human)
        n_act, n_tot = len(s["active_members"]), len(s["member_rows"])
        print(f"{s['icon']} [{desktop}] {label} | {s['status_text']} | 共{s['total_letters']}封 | 活跃 {n_act}/{n_tot} | {s['hint']}")
        for h in s["human_queue"][:5]:
            print(f"   🔴 待你处理 [{h['from']}/{h['key']} · {fmt_age(h['age_min'])}]: {h['need']}")
        for m in s["timeline"][:3]:
            b = (" [" + "·".join(m["badges"]) + "]") if m["badges"] else ""
            print(f"   📜 [{m['sent_local']}] {m['id']} ({m['from']}→{','.join(m['to'])}) {concise(m['subject'], 52)}{b}")


def run_gui(projects, human, start_panel=False, refresh_sec=10):
    import tkinter as tk
    from tkinter import scrolledtext

    BG = "#161922"
    CARD = "#1F2433"
    BORDER = "#31384D"
    FG = "#E8ECF5"
    MUTED = "#9AA4BD"
    ACCENT = "#6EA8FE"
    RED_BG = "#3D1E26"
    RED_FG = "#FF8DA1"
    GREEN_FG = "#6CE5A3"
    YELLOW_FG = "#FFD166"

    root = tk.Tk()
    root.title("AgentMailroom 塔台")
    root.configure(bg=BG)
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    try:
        root.attributes("-alpha", 0.94)
    except tk.TclError:
        pass

    # Win11 cross-virtual-desktop support via WS_EX_TOOLWINDOW
    if os.name == "nt":
        try:
            import ctypes
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_APPWINDOW = 0x00040000
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        except Exception:
            pass

    state = {"snapshots": [], "selected_idx": 0, "panel": None, "hover": None, "drag": None, "hover_job": None}

    pill_frame = tk.Frame(root, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=8, pady=3)
    pill_frame.pack(fill="both", expand=True)
    pill_label = tk.Label(pill_frame, text="✈ 加载中…", bg=CARD, fg=FG, font=("Microsoft YaHei UI", 9, "bold"), cursor="hand2")
    pill_label.pack(side="left")

    # Position top-right by default
    sw = root.winfo_screenwidth()
    root.geometry(f"+{max(40, sw - 380)}+8")

    def refresh_data():
        state["snapshots"] = [scan_mailbox(d, l, r, human=human) for d, l, r in projects]
        if not state["snapshots"]:
            pill_label.config(text="✈ 未配置信箱")
        else:
            parts = []
            for s in state["snapshots"]:
                tag = f"{s['icon']}{s['label']}"
                if s["human_queue"]:
                    tag += f"({len(s['human_queue'])}待你)"
                elif s["active_members"]:
                    tag += f"({len(s['active_members'])}/{len(s['member_rows'])})"
                parts.append(tag)
            pill_label.config(text="✈  " + "  ".join(parts))
        if state["panel"] and state["panel"].winfo_exists():
            render_panel()
        root.after(int(refresh_sec * 1000), refresh_data)

    def hide_hover(_=None):
        if state["hover_job"]:
            root.after_cancel(state["hover_job"])
            state["hover_job"] = None
        if state["hover"] and state["hover"].winfo_exists():
            state["hover"].destroy()
            state["hover"] = None

    def show_hover():
        if state["panel"] and state["panel"].winfo_exists():
            return
        if state["hover"] and state["hover"].winfo_exists():
            return
        tip = tk.Toplevel(root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        x = root.winfo_rootx()
        y = root.winfo_rooty() + root.winfo_height() + 4
        tip.geometry(f"+{x}+{y}")
        box = tk.Frame(tip, bg=CARD, padx=10, pady=8)
        box.pack()
        for s in state["snapshots"]:
            n_act, n_tot = len(s["active_members"]), len(s["member_rows"])
            line = f"{s['icon']} [{s['desktop']}] {s['label']} · {s['status_text']} · 活跃 {n_act}/{n_tot} · 共{s['total_letters']}封"
            tk.Label(box, text=line, bg=CARD, fg=FG, font=("Microsoft YaHei UI", 9, "bold"), anchor="w").pack(fill="x")
            if s["hint"]:
                tk.Label(box, text="   " + s["hint"], bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 8), anchor="w").pack(fill="x", pady=(0, 4))
        tk.Label(box, text="点击小胶囊展开完整指挥大屏（待办队列 + 实时脉络 + 全文阅读）", bg=CARD, fg=ACCENT,
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(2, 0))
        state["hover"] = tip

    def on_enter(_):
        if state["hover_job"]:
            root.after_cancel(state["hover_job"])
        state["hover_job"] = root.after(140, show_hover)

    def on_leave(_):
        hide_hover()

    panel_widgets = {}

    def render_panel():
        if not state["snapshots"]:
            return
        idx = min(state["selected_idx"], len(state["snapshots"]) - 1)
        s = state["snapshots"][idx]
        # Rebuild tab bar
        tabs = panel_widgets["tabs"]
        for w in tabs.winfo_children():
            w.destroy()
        for i, snap in enumerate(state["snapshots"]):
            bg_c = ACCENT if i == idx else CARD
            fg_c = "#10141F" if i == idx else FG
            btn = tk.Button(tabs, text=f"{snap['icon']} {snap['label']} ({snap['total_letters']})",
                            bg=bg_c, fg=fg_c, relief="flat", padx=10, pady=4,
                            font=("Microsoft YaHei UI", 9, "bold"),
                            command=lambda k=i: (state.__setitem__("selected_idx", k), render_panel()))
            btn.pack(side="left", padx=(0, 6))

        # Human queue
        hq_box = panel_widgets["hq_box"]
        for w in hq_box.winfo_children():
            w.destroy()
        if s["human_queue"]:
            for item in s["human_queue"]:
                row = tk.Frame(hq_box, bg=RED_BG, padx=8, pady=5)
                row.pack(fill="x", pady=2)
                title = f"🔴 [{item['from']} · {item['key']} · {fmt_age(item['age_min'])}]  {item['need']}"
                tk.Label(row, text=title, bg=RED_BG, fg=RED_FG, font=("Microsoft YaHei UI", 9, "bold"),
                         anchor="w", justify="left", wraplength=820).pack(fill="x")
        else:
            tk.Label(hq_box, text="🟢 当前无待你拍板或亲临窗口处理的阻塞项。", bg=CARD, fg=GREEN_FG,
                     font=("Microsoft YaHei UI", 9), anchor="w").pack(fill="x", padx=6, pady=4)

        # Timeline list
        tl = panel_widgets["timeline_list"]
        tl.delete(0, "end")
        for m in s["timeline"]:
            b = (" [" + "·".join(m["badges"]) + "]") if m["badges"] else ""
            tl.insert("end", f"[{m['sent_local']}] {m['id']} ({m['from']}→{','.join(m['to'])})  {m['subject']}{b}")

        # Member status
        mem_box = panel_widgets["mem_box"]
        for w in mem_box.winfo_children():
            w.destroy()
        n_act, n_tot = len(s["active_members"]), len(s["member_rows"])
        hdr_color = GREEN_FG if n_act >= 2 else (YELLOW_FG if n_act == 1 else MUTED)
        tk.Label(mem_box, text=f"活跃端：{n_act}/{n_tot}    状态：{s['status_text']}    刷新时间：{datetime.now().astimezone().strftime('%H:%M:%S')}",
                 bg=CARD, fg=hdr_color, font=("Microsoft YaHei UI", 9, "bold"), anchor="w").pack(fill="x", pady=(0, 4))
        for mr in s["member_rows"]:
            dot = "🟢" if mr["state"] == "active" else ("⏸" if mr["state"] == "paused" else "⚪")
            line = f"{dot} {mr['who']} | 发{mr['sent_count']}封 未读{mr['unread_count']}封 | 最近活跃 {fmt_age(mr['last_active_min'])} | {mr['focus_text']}"
            tk.Label(mem_box, text=line, bg=CARD, fg=FG if mr["state"] == "active" else MUTED,
                     font=("Microsoft YaHei UI", 8), anchor="w").pack(fill="x")

    def open_panel():
        hide_hover()
        if state["panel"] and state["panel"].winfo_exists():
            state["panel"].destroy()
            state["panel"] = None
            return
        win = tk.Toplevel(root)
        win.title("AgentMailroom v2.3 指挥大屏（只读 · 0 Token）")
        win.configure(bg=BG)
        win.geometry("920x660")
        state["panel"] = win

        top = tk.Frame(win, bg=BG, padx=12, pady=8)
        top.pack(fill="x")
        tabs = tk.Frame(top, bg=BG)
        tabs.pack(side="left", fill="x", expand=True)
        tk.Button(top, text="立即刷新", bg=CARD, fg=FG, relief="flat", padx=10, pady=4,
                  command=refresh_data).pack(side="right", padx=(6, 0))
        tk.Button(top, text="收起", bg=CARD, fg=MUTED, relief="flat", padx=10, pady=4,
                  command=win.destroy).pack(side="right")

        # Section 1: Unified Human Queue
        tk.Label(win, text="🔴 待你处理 / 需亲临窗口队列（集中收口）", bg=BG, fg=FG,
                 font=("Microsoft YaHei UI", 10, "bold"), anchor="w").pack(fill="x", padx=12)
        hq_box = tk.Frame(win, bg=CARD, padx=8, pady=6, highlightbackground=BORDER, highlightthickness=1)
        hq_box.pack(fill="x", padx=12, pady=(4, 8))

        # Section 2: Live Narrative Timeline + Letter Reader
        tk.Label(win, text="📜 实时脉络流（点击任意信件直接阅读全文 · 0 Token）", bg=BG, fg=FG,
                 font=("Microsoft YaHei UI", 10, "bold"), anchor="w").pack(fill="x", padx=12)
        mid = tk.PanedWindow(win, orient="horizontal", bg=BG, sashwidth=6, sashrelief="flat")
        mid.pack(fill="both", expand=True, padx=12, pady=(4, 8))

        tl_frame = tk.Frame(mid, bg=CARD)
        tl = tk.Listbox(tl_frame, bg=CARD, fg=FG, selectbackground=ACCENT, selectforeground="#10141F",
                        font=("Microsoft YaHei UI", 9), relief="flat", activestyle="none")
        tl.pack(fill="both", expand=True, padx=4, pady=4)
        mid.add(tl_frame, width=460)

        reader = scrolledtext.ScrolledText(mid, bg="#12151E", fg=FG, insertbackground=FG,
                                           font=("Microsoft YaHei UI", 9), wrap="word", relief="flat", padx=8, pady=8)
        reader.insert("1.0", "← 点击左侧任意一封信，在此直接阅读完整正文（100% 只读，不消耗任何 Token）。")
        reader.config(state="disabled")
        mid.add(reader, width=420)

        def on_select(_):
            sel = tl.curselection()
            if not sel or not state["snapshots"]:
                return
            snap = state["snapshots"][min(state["selected_idx"], len(state["snapshots"]) - 1)]
            m = snap["timeline"][sel[0]]
            try:
                text = Path(m["letter_path"]).read_text(encoding="utf-8-sig", errors="replace")
            except OSError as exc:
                text = f"无法读取信件：{exc}"
            banners = []
            if m.get("gate_owner"):
                banners.append(f"【非授权口令 · 需用户当面确认：{m['gate_owner']}】")
            if m.get("superseded_by"):
                banners.append(f"【提示：本信已被 {m['superseded_by']} 取代，可跳过】")
            if m.get("need_human"):
                items = m["need_human"] if isinstance(m["need_human"], list) else [m["need_human"]]
                banners.append("【需用户介入】" + "；".join(items))
            banner_txt = ("\n".join(banners) + "\n\n") if banners else ""
            header = f"{banner_txt}{m['id']}《{m['subject']}》\n{m['from']} → {', '.join(m['to'])}  ｜  {m['sent_local']}\n" + "=" * 48 + "\n\n"
            reader.config(state="normal")
            reader.delete("1.0", "end")
            reader.insert("1.0", header + text)
            reader.config(state="disabled")

        tl.bind("<<ListboxSelect>>", on_select)

        # Section 3: Member Pulse & Bottleneck
        mem_box = tk.Frame(win, bg=CARD, padx=10, pady=6, highlightbackground=BORDER, highlightthickness=1)
        mem_box.pack(fill="x", padx=12, pady=(0, 8))

        # Section 4: Sudden Human Instruction Quick-Copy Bar (100% Read-Only Safe)
        cmd_bar = tk.Frame(win, bg=BG, padx=12, pady=(0, 10))
        cmd_bar.pack(fill="x")
        tk.Label(cmd_bar, text="⚡ 突发指令快写：", bg=BG, fg=ACCENT, font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
        entry = tk.Entry(cmd_bar, bg=CARD, fg=FG, insertbackground=FG, relief="flat", font=("Microsoft YaHei UI", 9))
        entry.pack(side="left", fill="x", expand=True, padx=6, ipady=4)
        status_lbl = tk.Label(cmd_bar, text="", bg=BG, fg=GREEN_FG, font=("Microsoft YaHei UI", 8))
        status_lbl.pack(side="right", padx=(6, 0))

        def copy_sudden():
            txt = entry.get().strip()
            if not txt:
                return
            stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
            formatted = f"【用户突发指令 · {stamp}】{txt}（请在途无冲突任务不撤回，下一拍对齐并广播口径）"
            win.clipboard_clear()
            win.clipboard_append(formatted)
            status_lbl.config(text="已复制，贴给中枢即可")
            win.after(2500, lambda: status_lbl.config(text="") if status_lbl.winfo_exists() else None)

        tk.Button(cmd_bar, text="复制带时间戳指令", bg=ACCENT, fg="#10141F", relief="flat", padx=10, pady=4,
                  font=("Microsoft YaHei UI", 9, "bold"), command=copy_sudden).pack(side="right")

        panel_widgets.update(tabs=tabs, hq_box=hq_box, timeline_list=tl, mem_box=mem_box)
        render_panel()

    def on_press(e):
        state["drag"] = (e.x_root, e.y_root, root.winfo_x(), root.winfo_y(), False)

    def on_motion(e):
        if not state["drag"]:
            return
        x0, y0, wx, wy, moved = state["drag"]
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) > 4 or abs(dy) > 4:
            moved = True
            hide_hover()
            root.geometry(f"+{wx + dx}+{wy + dy}")
            state["drag"] = (x0, y0, wx, wy, moved)

    def on_release(_):
        drag = state["drag"]
        state["drag"] = None
        if drag and not drag[4]:
            open_panel()

    def on_right_click(e):
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="展开/收起指挥大屏", command=open_panel)
        menu.add_command(label="立即刷新", command=refresh_data)
        menu.add_separator()
        menu.add_command(label="退出塔台", command=root.destroy)
        menu.tk_popup(e.x_root, e.y_root)

    for w in (pill_frame, pill_label):
        w.bind("<Enter>", on_enter)
        w.bind("<Leave>", on_leave)
        w.bind("<ButtonPress-1>", on_press)
        w.bind("<B1-Motion>", on_motion)
        w.bind("<ButtonRelease-1>", on_release)
        w.bind("<Button-3>", on_right_click)

    refresh_data()
    if start_panel:
        root.after(200, open_panel)
    root.mainloop()


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", action="append", help="Project spec 'desktop:Label:MailboxPath'. Repeatable.")
    ap.add_argument("--projects-file", help="JSON file listing projects.")
    ap.add_argument("--human", default="owner")
    ap.add_argument("--once", action="store_true", help="Print CLI radar once and exit.")
    ap.add_argument("--watch", type=float, metavar="SECONDS", help="Refresh CLI radar every N seconds.")
    ap.add_argument("--pill", action="store_true", help="Launch 3-state clickable 28px micro-pill HUD.")
    ap.add_argument("--panel", action="store_true", help="Launch directly into the full command panel.")
    ap.add_argument("--refresh-seconds", type=float, default=10.0)
    args = ap.parse_args()
    projects = load_projects(args)
    if args.pill or args.panel:
        run_gui(projects, args.human, start_panel=args.panel, refresh_sec=args.refresh_seconds)
    elif args.watch:
        while True:
            os.system("cls" if os.name == "nt" else "clear")
            print_cli(projects, args.human)
            time.sleep(args.watch)
    else:
        print_cli(projects, args.human)


if __name__ == "__main__":
    main()
