"""Local workflow core. Model output never executes commands."""
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
KINDS = ["question", "task", "reminder", "event"]
FIELDS = ["kind", "title", "when", "minutes", "notes"]
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": FIELDS,
    "properties": {
        "kind": {"type": "string", "enum": KINDS},
        "title": {"type": "string"}, "when": {"type": ["string", "null"]},
        "minutes": {"type": ["integer", "null"]}, "notes": {"type": "string"},
    },
}


def validate(raw, zone, now):
    if not isinstance(raw, dict) or set(raw) != set(FIELDS):
        raise ValueError("invalid plan")
    k, title, when, minutes, notes = (raw[x] for x in FIELDS)
    if k not in KINDS or not isinstance(title, str) or not isinstance(notes, str):
        raise ValueError("invalid plan")
    title, notes = " ".join(title.split()), notes.strip()
    if not title or len(title) > 160 or len(notes) > 600 or any(
        ord(c) < 32 and c not in "\r\n\t" or c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
        for c in title + notes
    ):
        raise ValueError("invalid text")
    if k in ("event", "reminder"):
        if not isinstance(when, str):
            raise ValueError("missing date")
        d = datetime.fromisoformat(when)
        if d.tzinfo is None or d.second or d.microsecond:
            raise ValueError("explicit offset and minute precision required")
        local = d.astimezone(zone)
        if local.replace(tzinfo=None) != d.replace(tzinfo=None) or local.utcoffset() != d.utcoffset():
            raise ValueError("offset does not match configured zone")
        if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
            raise ValueError("ambiguous local time")
        if not now < d <= now + timedelta(days=366):
            raise ValueError("date outside supported range")
        when = d.astimezone(UTC).isoformat()
    elif when is not None:
        raise ValueError("unexpected date")
    if k == "event":
        if type(minutes) is not int or not 5 <= minutes <= 480:
            raise ValueError("invalid event length")
    elif minutes is not None:
        raise ValueError("unexpected duration")
    return dict(zip(FIELDS, [k, title, when, minutes, notes]))


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS plans (
                id TEXT PRIMARY KEY, source INTEGER UNIQUE NOT NULL, owner INTEGER NOT NULL,
                body TEXT NOT NULL, created INTEGER NOT NULL, due INTEGER,
                status TEXT NOT NULL DEFAULT 'pending',
                preview INTEGER NOT NULL DEFAULT 0
            );
        """)
        columns = {r["name"] for r in self.db.execute("PRAGMA table_info(plans)")}
        if "next_try" not in columns:
            self.db.execute("ALTER TABLE plans ADD COLUMN next_try INTEGER NOT NULL DEFAULT 0")
        self.db.execute("CREATE INDEX IF NOT EXISTS plans_due ON plans(owner,status,due,next_try)")
        self.db.commit()

    def close(self):
        self.db.close()

    def bind(self, owner, bot_id):
        with self.db:
            for key, value in (("owner", owner), ("bot", bot_id)):
                row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
                if row and row[0] != value:
                    raise ValueError("state belongs to another owner or bot; use a new configuration directory")
            if self.db.execute("SELECT 1 FROM plans WHERE owner!=? LIMIT 1", (owner,)).fetchone():
                raise ValueError("existing plans belong to another owner")
            self.db.executemany("INSERT OR IGNORE INTO state(key,value) VALUES (?,?)",
                                (("owner", owner), ("bot", bot_id)))

    def retry(self, pid, owner, eligible_at):
        with self.db:
            self.db.execute("UPDATE plans SET status='scheduled', next_try=? "
                            "WHERE id=? AND owner=? AND status='sending'", (eligible_at, pid, owner))
            self.db.execute("INSERT INTO state VALUES ('reminder_retry',?) ON CONFLICT(key) "
                            "DO UPDATE SET value=max(state.value, excluded.value)", (eligible_at,))

    def reminder_retry_at(self):
        row = self.db.execute("SELECT value FROM state WHERE key='reminder_retry'").fetchone()
        return row[0] if row else 0

    def offset(self, now=None):
        rows = dict(self.db.execute("SELECT key,value FROM state WHERE key IN ('offset','cursor_time')"))
        if now is not None and now - rows.get("cursor_time", now) >= 6 * 86400:
            return 0
        return rows.get("offset", 0)

    def initialize_cursor(self, seed, now):
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO state(key,value) VALUES (?,?)",
                                (("offset", seed), ("cursor_time", now)))

    def checkpoint(self, n, now):
        # Only the single poller updates the cursor, in Telegram delivery order.
        with self.db:
            self.db.executemany("INSERT INTO state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                (("offset", n), ("cursor_time", now)))

    def by_source(self, update):
        return self.db.execute("SELECT * FROM plans WHERE source=?", (update,)).fetchone()

    def propose(self, update, owner, plan, now):
        due = int(datetime.fromisoformat(plan["when"]).timestamp()) if plan["when"] else None
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO plans(id,source,owner,body,created,due) VALUES (?,?,?,?,?,?)",
                            (uuid.uuid4().hex, update, owner, json.dumps(plan, ensure_ascii=False), now, due))
        return self.by_source(update)

    def previewed(self, pid):
        with self.db:
            self.db.execute("UPDATE plans SET preview=1 WHERE id=?", (pid,))

    def get(self, pid, owner):
        return self.db.execute("SELECT * FROM plans WHERE id=? AND owner=?", (pid, owner)).fetchone()

    def transition(self, pid, owner, old, new):
        with self.db:
            return self.db.execute("UPDATE plans SET status=? WHERE id=? AND owner=? AND status=?",
                                   (new, pid, owner, old)).rowcount == 1

    def approve(self, pid, owner, now):
        row = self.get(pid, owner)
        if not row or row["status"] != "pending":
            return None
        if now - row["created"] >= 900 or row["due"] is not None and row["due"] <= now:
            self.transition(pid, owner, "pending", "expired")
            return None
        kind = json.loads(row["body"])["kind"]
        dest = {"task": "task", "reminder": "scheduled", "event": "calendar"}[kind]
        return row if self.transition(pid, owner, "pending", dest) else None

    def listing(self, owner, states):
        slots = ",".join("?" for _ in states)
        return self.db.execute("SELECT * FROM plans WHERE owner=? AND status IN (" + slots +
                               ") ORDER BY coalesce(due,created),id LIMIT 10", (owner, *states)).fetchall()

    def due(self, owner, now):
        return self.db.execute("SELECT * FROM plans WHERE owner=? AND status='scheduled' "
                               "AND due<=? AND next_try<=? ORDER BY due,id LIMIT 20", (owner, now, now)).fetchall()

    def stale(self, owner, now):
        with self.db:
            self.db.execute("UPDATE plans SET status='missed' WHERE owner=? AND status='scheduled' AND due<?",
                            (owner, now - 3600))

    def recover(self, owner):
        with self.db:
            self.db.execute("UPDATE plans SET status='uncertain' WHERE owner=? AND status='sending'", (owner,))


def ics(plan, pid):
    def esc(s):
        return s.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")

    def ts(d):
        return d.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    def fold(row):
        out, part = [], ""
        for c in row:
            if len((part + c).encode()) > 75:
                out.append(part)
                part = " "
            part += c
        return "\r\n".join([*out, part])

    start = datetime.fromisoformat(plan["when"])
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Tazkir//Personal Assistant//EN",
             "CALSCALE:GREGORIAN", "BEGIN:VEVENT", "UID:" + pid + "@tazkir.invalid",
             "DTSTAMP:" + ts(datetime.now(UTC)), "DTSTART:" + ts(start),
             "DTEND:" + ts(start + timedelta(minutes=plan["minutes"])), "SUMMARY:" + esc(plan["title"]),
             "DESCRIPTION:" + esc(plan["notes"]), "END:VEVENT", "END:VCALENDAR"]
    return ("\r\n".join(map(fold, lines)) + "\r\n").encode()
