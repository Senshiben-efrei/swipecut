"""Core state machine: stories, videos, jobs, decisions (with undo), events and issues.

Everything goes through `Engine`; the HTTP API, the MCP server and the web UI are thin layers on top.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .config import Settings

log = logging.getLogger("swipecut")

KINDS = ("story", "video")
ACTIONS = {"approve": "approved", "reject": "rejected", "request_changes": "changes_requested"}
JOB_STATUSES = ("running", "failed", "done", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  external_id TEXT,
  story_id TEXT,
  revises TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  title TEXT,
  body TEXT,
  description TEXT,
  hashtags TEXT,
  media TEXT,
  poster TEXT,
  duration REAL,
  meta TEXT,
  change_note TEXT,
  revision_note TEXT,
  validated_path TEXT,
  is_test INTEGER NOT NULL DEFAULT 0,
  created_at REAL, updated_at REAL, decided_at REAL, posted_at REAL
);
CREATE INDEX IF NOT EXISTS items_kind_status ON items(kind, status);
CREATE TABLE IF NOT EXISTS decisions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  action TEXT NOT NULL,
  note TEXT,
  prev_status TEXT NOT NULL,
  created_at REAL NOT NULL,
  commit_at REAL NOT NULL,
  committed INTEGER NOT NULL DEFAULT 0,
  undone INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY,
  story_id TEXT,
  title TEXT,
  stage TEXT,
  stages TEXT,
  progress REAL,
  status TEXT NOT NULL,
  message TEXT,
  video_id TEXT,
  is_test INTEGER NOT NULL DEFAULT 0,
  stale_flagged INTEGER NOT NULL DEFAULT 0,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  type TEXT NOT NULL,
  item_id TEXT,
  payload TEXT,
  is_test INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL,
  delivered INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt REAL NOT NULL DEFAULT 0,
  last_error TEXT
);
CREATE TABLE IF NOT EXISTS issues(
  id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  title TEXT NOT NULL,
  detail TEXT,
  item_id TEXT,
  fingerprint TEXT,
  status TEXT NOT NULL,
  resolution TEXT,
  occurrences INTEGER NOT NULL DEFAULT 1,
  created_at REAL, updated_at REAL, resolved_at REAL
);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


class EngineError(Exception):
    status = 400


class NotFound(EngineError):
    status = 404


class Conflict(EngineError):
    status = 409


def _now() -> float:
    return time.time()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return (s[:limit].rstrip("-")) or "untitled"


def normalize_hashtags(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[\s,]+", value)
    else:
        parts = [str(v) for v in value]
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        tag = "#" + p.lstrip("#")
        if tag not in out:
            out.append(tag)
    return out


def _ffprobe_duration(path: Path) -> float | None:
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        return round(float(out.stdout.strip()), 2)
    except (ValueError, subprocess.SubprocessError, OSError):
        return None


def _ffmpeg_poster(src: Path, dest: Path) -> bool:
    exe = shutil.which("ffmpeg")
    if not exe:
        return False
    try:
        subprocess.run(
            [exe, "-y", "-v", "error", "-ss", "1", "-i", str(src), "-frames:v", "1", "-vf", "scale=360:-2", str(dest)],
            capture_output=True, timeout=60,
        )
        return dest.is_file()
    except (subprocess.SubprocessError, OSError):
        return False


class Engine:
    def __init__(self, settings: Settings):
        self.s = settings
        self.s.data_dir.mkdir(parents=True, exist_ok=True)
        self.s.media_dir.mkdir(parents=True, exist_ok=True)
        self.s.validated_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(self.s.db_path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------------ helpers
    def _q(self, sql: str, args: Iterable = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, tuple(args)).fetchall()

    def _x(self, sql: str, args: Iterable = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.db.execute(sql, tuple(args))

    def _row(self, table: str, id_: str, key: str = "id") -> sqlite3.Row:
        rows = self._q(f"SELECT * FROM {table} WHERE {key}=?", (id_,))
        if not rows:
            raise NotFound(f"{table[:-1]} {id_} not found")
        return rows[0]

    def _kv_get(self, k: str, default: str | None = None) -> str | None:
        rows = self._q("SELECT v FROM kv WHERE k=?", (k,))
        return rows[0]["v"] if rows else default

    def _kv_set(self, k: str, v: str) -> None:
        self._x("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))

    def item_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["hashtags"] = json.loads(d["hashtags"] or "[]")
        d["meta"] = json.loads(d["meta"] or "{}")
        d["is_test"] = bool(d["is_test"])
        d.pop("media", None)
        poster = d.pop("poster", None)
        if row["kind"] == "video":
            d["media_url"] = f"/media/{row['id']}"
            d["download_url"] = f"/media/{row['id']}?download=1"
            d["poster_url"] = f"/media/{row['id']}/poster" if poster else None
            d["caption"] = self.caption(row)
            d["too_short"] = bool(row["duration"] and row["duration"] < self.s.min_video_seconds)
            if row["story_id"]:
                st = self._q("SELECT title, version FROM items WHERE id=?", (row["story_id"],))
                d["story_title"] = st[0]["title"] if st else None
        return d

    def caption(self, row: sqlite3.Row) -> str:
        tags = " ".join(json.loads(row["hashtags"] or "[]"))
        desc = (row["description"] or "").strip()
        return (desc + ("\n\n" + tags if tags else "")).strip()

    def get_item(self, item_id: str) -> dict[str, Any]:
        return self.item_dict(self._row("items", item_id))

    def list_items(self, kind: str | None = None, status: str | None = None, limit: int = 100,
                   include_test: bool = True) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM items WHERE 1=1", []
        if kind:
            sql += " AND kind=?"; args.append(kind)
        if status:
            sql += " AND status=?"; args.append(status)
        if not include_test:
            sql += " AND is_test=0"
        sql += " ORDER BY created_at DESC LIMIT ?"; args.append(limit)
        return [self.item_dict(r) for r in self._q(sql, args)]

    # ------------------------------------------------------------------ events
    def emit(self, type_: str, item_id: str | None, payload: dict[str, Any], is_test: bool = False) -> int:
        cur = self._x(
            "INSERT INTO events(type,item_id,payload,is_test,created_at,delivered) VALUES(?,?,?,?,?,?)",
            (type_, item_id, json.dumps(payload), int(is_test), _now(), 0 if self.s.webhook_url else 1),
        )
        return cur.lastrowid

    def _event_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return {"seq": r["seq"], "type": r["type"], "item_id": r["item_id"],
                "payload": json.loads(r["payload"] or "{}"), "created_at": r["created_at"],
                "is_test": bool(r["is_test"])}

    def list_events(self, after: int | None = None, limit: int = 50, include_test: bool = False) -> dict[str, Any]:
        cursor = int(self._kv_get("agent_cursor", "0"))
        start = cursor if after is None else after
        sql = "SELECT * FROM events WHERE seq>?" + ("" if include_test else " AND is_test=0") + " ORDER BY seq LIMIT ?"
        rows = self._q(sql, (start, limit))
        last = self._q("SELECT MAX(seq) m FROM events")[0]["m"] or 0
        return {"events": [self._event_dict(r) for r in rows], "cursor": cursor, "latest_seq": last}

    def ack_events(self, up_to: int) -> dict[str, int]:
        cursor = max(int(self._kv_get("agent_cursor", "0")), int(up_to))
        self._kv_set("agent_cursor", str(cursor))
        return {"cursor": cursor}

    # ------------------------------------------------------------------ issues
    def open_issue(self, source: str, title: str, detail: str = "", item_id: str | None = None,
                   fingerprint: str | None = None, notify: bool = True) -> dict[str, Any]:
        now = _now()
        if fingerprint:
            rows = self._q("SELECT * FROM issues WHERE fingerprint=? AND status='open'", (fingerprint,))
            if rows:
                self._x("UPDATE issues SET occurrences=occurrences+1, detail=?, updated_at=? WHERE id=?",
                        (detail or rows[0]["detail"], now, rows[0]["id"]))
                return self.issue_dict(self._row("issues", rows[0]["id"]))
        iid = _new_id("iss")
        self._x("INSERT INTO issues(id,source,title,detail,item_id,fingerprint,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?, 'open', ?, ?)", (iid, source, title, detail, item_id, fingerprint, now, now))
        log.warning("issue opened [%s] %s", source, title)
        if notify and source != "agent":
            self.emit("issue.opened", item_id, {"issue_id": iid, "source": source, "title": title, "detail": detail})
        return self.issue_dict(self._row("issues", iid))

    def issue_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return dict(r)

    def list_issues(self, status: str | None = "open") -> list[dict[str, Any]]:
        if status:
            rows = self._q("SELECT * FROM issues WHERE status=? ORDER BY updated_at DESC", (status,))
        else:
            rows = self._q("SELECT * FROM issues ORDER BY updated_at DESC LIMIT 200")
        return [self.issue_dict(r) for r in rows]

    def resolve_issue(self, issue_id: str, resolution: str) -> dict[str, Any]:
        self._row("issues", issue_id)
        now = _now()
        self._x("UPDATE issues SET status='resolved', resolution=?, resolved_at=?, updated_at=? WHERE id=?",
                (resolution, now, now, issue_id))
        return self.issue_dict(self._row("issues", issue_id))

    # ------------------------------------------------------------------ submissions
    def submit_story(self, title: str, body: str, external_id: str | None = None, revises: str | None = None,
                     meta: dict | None = None, test: bool = False) -> dict[str, Any]:
        title, body = (title or "").strip(), (body or "").strip()
        if not title or not body:
            raise EngineError("title and body are required")
        version, revision_note = 1, None
        with self.lock:
            if revises:
                prev = self._row("items", revises)
                if prev["kind"] != "story":
                    raise EngineError(f"{revises} is not a story")
                if prev["status"] not in ("changes_requested", "pending"):
                    raise Conflict(f"story {revises} is {prev['status']}; only pending or changes_requested stories can be revised")
                version, revision_note = prev["version"] + 1, prev["change_note"]
                external_id = external_id or prev["external_id"]
                self._x("UPDATE items SET status='superseded', updated_at=? WHERE id=?", (_now(), revises))
            sid, now = _new_id("st"), _now()
            self._x("INSERT INTO items(id,kind,status,external_id,revises,version,title,body,meta,revision_note,"
                    "is_test,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, "story", "pending", external_id, revises, version, title, body, json.dumps(meta or {}),
                     revision_note, int(test), now, now))
        return self.get_item(sid)

    def store_upload(self, filename: str, stream) -> str:
        ext = Path(filename or "upload.mp4").suffix.lower() or ".mp4"
        dest = self.s.media_dir / "uploads" / f"{secrets.token_hex(8)}{ext}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("wb") as fh:
            shutil.copyfileobj(stream, fh, length=1024 * 1024)
        return str(dest)

    def submit_video(self, media_path: str, description: str = "", hashtags: Any = None, story_id: str | None = None,
                     revises: str | None = None, job_id: str | None = None, title: str | None = None,
                     external_id: str | None = None, duration_seconds: float | None = None,
                     meta: dict | None = None, test: bool = False) -> dict[str, Any]:
        src = Path(media_path or "").expanduser()
        if not src.is_file():
            raise EngineError(f"media_path {media_path!r} is not a readable file on the engine's machine")
        version, revision_note = 1, None
        with self.lock:
            if revises:
                prev = self._row("items", revises)
                if prev["kind"] != "video":
                    raise EngineError(f"{revises} is not a video")
                if prev["status"] not in ("changes_requested", "pending"):
                    raise Conflict(f"video {revises} is {prev['status']}; only pending or changes_requested videos can be revised")
                version, revision_note = prev["version"] + 1, prev["change_note"]
                story_id = story_id or prev["story_id"]
                external_id = external_id or prev["external_id"]
                title = title or prev["title"]
            if story_id:
                story = self._row("items", story_id)
                if story["kind"] != "story":
                    raise EngineError(f"{story_id} is not a story")
                title = title or story["title"]
            vid = _new_id("vd")
            dest = self.s.media_dir / f"{vid}{src.suffix.lower() or '.mp4'}"
            try:
                os.link(src, dest)
            except OSError:
                shutil.copy2(src, dest)
            duration = duration_seconds if duration_seconds else _ffprobe_duration(dest)
            poster = self.s.media_dir / f"{vid}.jpg"
            has_poster = _ffmpeg_poster(dest, poster)
            if revises:
                self._x("UPDATE items SET status='superseded', updated_at=? WHERE id=?", (_now(), revises))
            now = _now()
            self._x("INSERT INTO items(id,kind,status,external_id,story_id,revises,version,title,description,hashtags,"
                    "media,poster,duration,meta,revision_note,is_test,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (vid, "video", "pending", external_id, story_id, revises, version, title or "Untitled video",
                     (description or "").strip(), json.dumps(normalize_hashtags(hashtags)), str(dest),
                     str(poster) if has_poster else None, duration, json.dumps(meta or {}), revision_note,
                     int(test), now, now))
            # close the matching preparation job
            if job_id:
                self._row("jobs", job_id)
                self._x("UPDATE jobs SET status='done', progress=100, video_id=?, updated_at=? WHERE id=?",
                        (vid, now, job_id))
            elif story_id:
                self._x("UPDATE jobs SET status='done', progress=100, video_id=?, updated_at=? "
                        "WHERE story_id=? AND status='running'", (vid, now, story_id))
        return self.get_item(vid)

    def media_paths(self, item_id: str) -> tuple[Path | None, Path | None]:
        r = self._row("items", item_id)
        return (Path(r["media"]) if r["media"] else None, Path(r["poster"]) if r["poster"] else None)

    # ------------------------------------------------------------------ jobs
    def job_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        d["stages"] = json.loads(d["stages"] or "[]")
        d["is_test"] = bool(d["is_test"])
        d.pop("stale_flagged", None)
        if r["story_id"]:
            st = self._q("SELECT title FROM items WHERE id=?", (r["story_id"],))
            d["story_title"] = st[0]["title"] if st else None
        return d

    def create_job(self, title: str | None = None, story_id: str | None = None, stages: list[str] | None = None,
                   stage: str | None = None, progress: float = 0, message: str | None = None,
                   test: bool = False) -> dict[str, Any]:
        if story_id:
            story = self._row("items", story_id)
            title = title or story["title"]
        stages = [str(s) for s in (stages or [])]
        jid, now = _new_id("job"), _now()
        self._x("INSERT INTO jobs(id,story_id,title,stage,stages,progress,status,message,is_test,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?, 'running', ?,?,?,?)",
                (jid, story_id, title or "Untitled job", stage or (stages[0] if stages else None), json.dumps(stages),
                 max(0.0, min(100.0, float(progress or 0))), message, int(test), now, now))
        return self.job_dict(self._row("jobs", jid))

    def update_job(self, job_id: str, stage: str | None = None, progress: float | None = None,
                   message: str | None = None, status: str | None = None) -> dict[str, Any]:
        job = self._row("jobs", job_id)
        if status and status not in JOB_STATUSES:
            raise EngineError(f"status must be one of {JOB_STATUSES}")
        fields: dict[str, Any] = {"updated_at": _now(), "stale_flagged": 0}
        if stage is not None:
            fields["stage"] = stage
            stages = json.loads(job["stages"] or "[]")
            if stage not in stages:
                fields["stages"] = json.dumps(stages + [stage])
        if progress is not None:
            fields["progress"] = max(0.0, min(100.0, float(progress)))
        if message is not None:
            fields["message"] = message
        if status:
            fields["status"] = status
        sets = ", ".join(f"{k}=?" for k in fields)
        self._x(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))
        if status == "failed":
            self.open_issue("job", f"Video job failed: {job['title']}", message or "The pipeline reported a failure.",
                            item_id=job["story_id"], fingerprint=f"job-failed:{job_id}", notify=False)
        return self.job_dict(self._row("jobs", job_id))

    def list_jobs(self, status: str | None = "running", include_test: bool = True) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM jobs WHERE 1=1", []
        if status:
            sql += " AND status=?"; args.append(status)
        if not include_test:
            sql += " AND is_test=0"
        return [self.job_dict(r) for r in self._q(sql + " ORDER BY created_at", args)]

    # ------------------------------------------------------------------ decisions
    def decide(self, item_id: str, action: str, note: str | None = None, immediate: bool = False) -> dict[str, Any]:
        if action not in ACTIONS:
            raise EngineError(f"action must be one of {list(ACTIONS)}")
        note = (note or "").strip() or None
        if action == "request_changes" and not note:
            raise EngineError("say what should change")
        with self.lock:
            item = self._row("items", item_id)
            if item["status"] != "pending":
                raise Conflict(f"{item['kind']} is already {item['status']}")
            now = _now()
            grace = 0 if immediate else self.s.undo_grace
            self._x("UPDATE items SET status=?, change_note=?, decided_at=?, updated_at=? WHERE id=?",
                    (ACTIONS[action], note, now, now, item_id))
            self._x("INSERT INTO decisions(item_id,kind,action,note,prev_status,created_at,commit_at) "
                    "VALUES(?,?,?,?,?,?,?)", (item_id, item["kind"], action, note, item["status"], now, now + grace))
        if immediate:
            self.commit_due()
        return self.get_item(item_id)

    def commit_due(self) -> int:
        with self.lock:
            due = self._q("SELECT * FROM decisions WHERE committed=0 AND undone=0 AND commit_at<=? ORDER BY id", (_now(),))
            for d in due:
                self._x("UPDATE decisions SET committed=1 WHERE id=?", (d["id"],))
                self._commit(d)
        return len(due)

    def _payload(self, item: sqlite3.Row, **extra: Any) -> dict[str, Any]:
        p = {"id": item["id"], "kind": item["kind"], "external_id": item["external_id"], "version": item["version"],
             "title": item["title"], "story_id": item["story_id"], "revises": item["revises"]}
        p.update(extra)
        return p

    def _commit(self, d: sqlite3.Row) -> None:
        item = self._row("items", d["item_id"])
        extra: dict[str, Any] = {"note": d["note"]}
        if item["kind"] == "video" and d["action"] == "approve":
            try:
                path = self._export_validated(item)
                self._x("UPDATE items SET validated_path=? WHERE id=?", (str(path), item["id"]))
                extra["validated_path"] = str(path)
            except Exception as exc:  # noqa: BLE001 — any failure becomes an issue
                self.open_issue("engine", f"Could not copy approved video to the validated folder: {item['title']}",
                                repr(exc), item_id=item["id"], fingerprint=f"export:{item['id']}")
        if item["kind"] == "story":
            extra["body"] = item["body"]
        else:
            extra["description"] = item["description"]
            extra["hashtags"] = json.loads(item["hashtags"] or "[]")
        self.emit(f"{item['kind']}.{ACTIONS[d['action']]}", item["id"], self._payload(item, **extra),
                  is_test=bool(item["is_test"]))

    def _export_validated(self, item: sqlite3.Row) -> Path:
        stamp = time.strftime("%Y-%m-%d", time.localtime(item["decided_at"] or _now()))
        folder = self.s.validated_dir / f"{stamp}_{_slug(item['title'])}_{item['id']}"
        folder.mkdir(parents=True, exist_ok=True)
        src = Path(item["media"])
        shutil.copy2(src, folder / f"video{src.suffix or '.mp4'}")
        (folder / "caption.txt").write_text(self.caption(item) + "\n")
        info = {k: item[k] for k in ("id", "external_id", "story_id", "version", "title", "description", "duration")}
        info["hashtags"] = json.loads(item["hashtags"] or "[]")
        (folder / "info.json").write_text(json.dumps(info, indent=2) + "\n")
        return folder

    def undo(self, kind: str) -> dict[str, Any]:
        if kind not in KINDS:
            raise EngineError("kind must be story or video")
        with self.lock:
            rows = self._q("SELECT d.*, i.status AS item_status FROM decisions d JOIN items i ON i.id=d.item_id "
                           "WHERE d.kind=? AND d.undone=0 AND i.is_test=0 ORDER BY d.id DESC LIMIT 1", (kind,))
            if not rows:
                raise Conflict(f"no {kind} decision to rewind")
            d = rows[0]
            if d["item_status"] != ACTIONS[d["action"]]:
                why = {"superseded": "the AI already sent a new version", "posted": "it is marked as posted"}
                raise Conflict(f"can't rewind: {why.get(d['item_status'], 'it changed since')}")
            self._x("UPDATE decisions SET undone=1 WHERE id=?", (d["id"],))
            item = self._row("items", d["item_id"])
            if item["validated_path"]:
                shutil.rmtree(item["validated_path"], ignore_errors=True)
            self._x("UPDATE items SET status=?, change_note=NULL, decided_at=NULL, validated_path=NULL, updated_at=? "
                    "WHERE id=?", (d["prev_status"], _now(), d["item_id"]))
            if d["committed"]:
                self.emit(f"{kind}.decision_undone", item["id"],
                          self._payload(item, undone_action=ACTIONS[d["action"]]), is_test=bool(item["is_test"]))
        out = self.get_item(d["item_id"])
        out["undo_was_committed"] = bool(d["committed"])
        return out

    def set_posted(self, item_id: str, posted: bool = True) -> dict[str, Any]:
        with self.lock:
            item = self._row("items", item_id)
            if item["kind"] != "video":
                raise EngineError("only videos can be marked as posted")
            want_from, want_to = ("approved", "posted") if posted else ("posted", "approved")
            if item["status"] != want_from:
                raise Conflict(f"video is {item['status']}")
            new_path = item["validated_path"]
            if item["validated_path"] and Path(item["validated_path"]).exists():
                src = Path(item["validated_path"])
                target_dir = self.s.validated_dir / "posted" if posted else self.s.validated_dir
                target_dir.mkdir(parents=True, exist_ok=True)
                new_path = str(target_dir / src.name)
                shutil.move(str(src), new_path)
            now = _now()
            self._x("UPDATE items SET status=?, posted_at=?, validated_path=?, updated_at=? WHERE id=?",
                    (want_to, now if posted else None, new_path, now, item_id))
            item = self._row("items", item_id)
            self.emit("video.posted" if posted else "video.unposted", item_id, self._payload(item),
                      is_test=bool(item["is_test"]))
        return self.get_item(item_id)

    # ------------------------------------------------------------------ periodic checks
    def check_stale_jobs(self) -> None:
        limit = _now() - self.s.job_stale_minutes * 60
        for j in self._q("SELECT * FROM jobs WHERE status='running' AND stale_flagged=0 AND updated_at<?", (limit,)):
            self._x("UPDATE jobs SET stale_flagged=1 WHERE id=?", (j["id"],))
            self.open_issue("engine", f"Video job stalled: {j['title']}",
                            f"No progress update for {self.s.job_stale_minutes:g} minutes (last stage: {j['stage']}).",
                            item_id=j["story_id"], fingerprint=f"stale:{j['id']}")

    # ------------------------------------------------------------------ UI snapshot
    def ui_state(self) -> dict[str, Any]:
        def items(kind: str, status: str, order: str = "created_at") -> list[dict[str, Any]]:
            rows = self._q(f"SELECT * FROM items WHERE kind=? AND status=? AND is_test=0 ORDER BY {order}", (kind, status))
            return [self.item_dict(r) for r in rows]

        def can_undo(kind: str) -> bool:
            rows = self._q("SELECT d.action, i.status FROM decisions d JOIN items i ON i.id=d.item_id "
                           "WHERE d.kind=? AND d.undone=0 AND i.is_test=0 ORDER BY d.id DESC LIMIT 1", (kind,))
            return bool(rows) and rows[0]["status"] == ACTIONS[rows[0]["action"]]

        posted = self._q("SELECT * FROM items WHERE kind='video' AND status='posted' AND is_test=0 "
                         "ORDER BY posted_at DESC LIMIT 30")
        waiting = self._q("SELECT * FROM items WHERE status='changes_requested' AND is_test=0 ORDER BY decided_at DESC")
        pending_commits = self._q("SELECT d.item_id, d.kind, d.action, d.commit_at FROM decisions d JOIN items i "
                                  "ON i.id=d.item_id WHERE d.committed=0 AND d.undone=0 AND i.is_test=0")
        return {
            "stories": items("story", "pending"),
            "videos": items("video", "pending"),
            "jobs": self.list_jobs("running", include_test=False),
            "validated": items("video", "approved", "decided_at"),
            "posted": [self.item_dict(r) for r in posted],
            "waiting_revision": [self.item_dict(r) for r in waiting],
            "issues": self.list_issues("open"),
            "can_undo": {k: can_undo(k) for k in KINDS},
            "pending_commits": [dict(r) for r in pending_commits],
            "settings": {"undo_grace": self.s.undo_grace, "min_video_seconds": self.s.min_video_seconds},
            "server_time": _now(),
        }

    # ------------------------------------------------------------------ self-test support
    def cleanup_tests(self) -> dict[str, int]:
        with self.lock:
            rows = self._q("SELECT id, media, poster, validated_path FROM items WHERE is_test=1")
            for r in rows:
                for p in (r["media"], r["poster"]):
                    if p:
                        Path(p).unlink(missing_ok=True)
                if r["validated_path"]:
                    shutil.rmtree(r["validated_path"], ignore_errors=True)
            ids = [r["id"] for r in rows]
            if ids:
                marks = ",".join("?" * len(ids))
                self._x(f"DELETE FROM decisions WHERE item_id IN ({marks})", ids)
            self._x("DELETE FROM items WHERE is_test=1")
            self._x("DELETE FROM jobs WHERE is_test=1")
            n_ev = self._x("DELETE FROM events WHERE is_test=1").rowcount
        return {"items": len(rows), "events": n_ev}
