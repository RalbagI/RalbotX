"""Telegram entry point. Only one explicitly paired private chat is accepted."""
import argparse
import datetime as dt
import fcntl
import getpass
import json
import os
import re
import secrets
import signal
import sqlite3
import stat
import sys
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .core import Store, UTC, ics, validate
from .providers import LIMIT, Planner, Telegram, VendorError

HELP = ("שלחו הודעה, תמונה או הקלטה עם משימה, תזכורת או אירוע. "
        "תראו הצעה לפני השמירה. /tasks משימות · /reminders תזכורות · /events אירועים")
CONFIRM = re.compile(r"(yes|no|done|cancel|file):([a-f0-9]{32})")


def button(label, action, pid):
    return {"text": label, "callback_data": action + ":" + pid}


def owner_message(m, owner):
    return (m.get("chat", {}).get("type") == "private" and m["chat"].get("id") == owner and
            m.get("from", {}).get("id") == owner and not m.get("from", {}).get("is_bot", True))


class App:
    def __init__(self, tg, planner, db, owner, zone, clock=None, calendar=None):
        self.tg, self.planner, self.db, self.owner, self.zone = tg, planner, db, owner, zone
        self.calendar = calendar
        self.clock = clock or (lambda: dt.datetime.now(UTC))

    def describe(self, p):
        heading = {"reminder": "תזכורת", "event": "אירוע ביומן", "task": "משימה"}[p["kind"]]
        when = ""
        if p["when"]:
            when = "\n" + dt.datetime.fromisoformat(p["when"]).astimezone(self.zone).strftime("%d/%m/%Y %H:%M") + " (" + self.zone.key + ")"
        if p["minutes"]:
            when += " · " + str(p["minutes"]) + " דקות"
        return heading + ": " + p["title"] + when + ("\n" + p["notes"] if p["notes"] else "")

    def list_items(self, mode):
        states = {"tasks": ("task",), "reminders": ("scheduled", "uncertain", "missed"),
                  "events": ("calendar", "synced")}[mode]
        rows = self.db.listing(self.owner, states)
        if not rows:
            self.tg.send(self.owner, "אין פריטים להצגה.")
        for row in rows:
            p = json.loads(row["body"])
            text = self.describe(p)
            if row["status"] in ("uncertain", "missed"):
                text += "\n" + ("המסירה לא אומתה" if row["status"] == "uncertain" else "זמן התזכורת עבר כשהבוט לא היה זמין")
            action = {"task": ("בוצע", "done"), "scheduled": ("ביטול", "cancel"),
                      "calendar": ("סנכרון ליומן" if self.calendar else "קובץ ליומן", "file"),
                      "synced": ("קובץ ליומן", "file"), "uncertain": ("הסתרה", "cancel"),
                      "missed": ("הסתרה", "cancel")}[row["status"]]
            if row["status"] == "synced":
                self.tg.send(self.owner, text + "\nנשמר ביומן Tazkir.")
            else:
                self.tg.send(self.owner, text, [[button(*action, row["id"])]])

    def callback(self, c):
        if (c.get("from", {}).get("id") != self.owner or c.get("from", {}).get("is_bot", True) or
                c.get("message", {}).get("chat", {}).get("id") != self.owner or
                c.get("message", {}).get("chat", {}).get("type") != "private"):
            return
        call = CONFIRM.fullmatch(c.get("data") or "")
        if not call:
            return
        action, pid = call.groups()
        row = self.db.get(pid, self.owner)
        answer, output = "הפעולה כבר טופלה או אינה זמינה.", None
        if row:
            if action == "yes" and self.db.approve(pid, self.owner, int(self.clock().timestamp())):
                p = json.loads(row["body"])
                answer = "אושר"
                output = ("file", p) if p["kind"] == "event" else ("text", "נשמר. " + self.describe(p))
            elif action in ("done", "no", "cancel"):
                old = {"done": ("task",), "no": ("pending",), "cancel": ("scheduled", "uncertain", "missed")}[action]
                if any(self.db.transition(pid, self.owner, status, "done" if action == "done" else "cancelled") for status in old):
                    answer = "בוצע" if action == "done" else "בוטל"
            elif action == "file" and row["status"] == "calendar":
                answer, output = "קובץ ליומן", ("file", json.loads(row["body"]))
        try:
            self.tg.call("answerCallbackQuery", callback_query_id=c["id"], text=answer)
        except VendorError:
            pass
        if output:
            if output[0] == "file" and self.calendar:
                try:
                    self.calendar.write(output[1], pid)
                except (VendorError, ValueError):
                    self.tg.send(self.owner, "לא הצלחתי לאמת שהאירוע נשמר בגוגל. אפשר לנסות שוב דרך /events בלי ליצור אירוע נוסף.")
                else:
                    self.db.transition(pid, self.owner, "calendar", "synced")
                    self.tg.send(self.owner, "נשמר ביומן Tazkir בגוגל.")
            elif output[0] == "file":
                try:
                    self.tg.document(self.owner, ics(output[1], pid))
                except VendorError:
                    self.tg.send(self.owner, "האירוע נשמר. אם הקובץ לא הגיע, אפשר להוריד אותו דרך /events.")
            else:
                self.tg.send(self.owner, output[1])

    def handle(self, update):
        if "callback_query" in update:
            self.callback(update["callback_query"])
            return
        m = update.get("message", {})
        if not owner_message(m, self.owner):
            return
        text = (m.get("text") or m.get("caption") or "").strip()
        if text.startswith("/"):
            cmd = text.split()[0].split("@")[0][1:]
            if cmd in ("tasks", "reminders", "events"):
                self.list_items(cmd)
            else:
                self.tg.send(self.owner, HELP)
            return
        row = self.db.by_source(update["update_id"])
        if row and (row["preview"] or row["status"] != "pending"):
            return
        if not row:
            voice, photos = m.get("voice"), m.get("photo") or []
            photo = None
            if not (text or voice or photos):
                self.tg.send(self.owner, HELP)
                return
            try:
                if voice:
                    if voice.get("file_size", 0) > LIMIT or voice.get("duration", 0) > 120:
                        self.tg.send(self.owner, "אפשר לשלוח הקלטה באורך עד שתי דקות ובגודל עד 8MB.")
                        return
                    text += "\n" + self.planner.transcript(self.tg.media(voice["file_id"]))
                if photos:
                    chosen = next((p for p in reversed(photos) if p.get("file_size", 0) <= LIMIT), None)
                    if not chosen:
                        self.tg.send(self.owner, "התמונה גדולה מדי.")
                        return
                    photo = self.tg.media(chosen["file_id"])
                now = self.clock()
                raw = self.planner.classify(text, photo, now, self.zone)
                p = validate(raw, self.zone, now)
            except (VendorError, ValueError, KeyError, TypeError):
                self.tg.send(self.owner, "לא הצלחתי להכין הצעה. נסחו שוב עם תאריך ושעה ברורים, או נסו שוב מאוחר יותר.")
                return
            if p["kind"] == "question":
                self.tg.send(self.owner, p["title"] + "\n\nשלחו מחדש את הבקשה עם הפרט החסר.")
                return
            row = self.db.propose(update["update_id"], self.owner, p, int(now.timestamp()))
        p = json.loads(row["body"])
        self.tg.send(self.owner, self.describe(p) + "\n\nלא נשמר עד שתאשרו. האישור תקף ל־15 דקות.",
                     [[button("אישור", "yes", row["id"]), button("ביטול", "no", row["id"])]])
        self.db.previewed(row["id"])

    def deliver_due(self):
        now = int(self.clock().timestamp())
        self.db.stale(self.owner, now)
        if self.db.reminder_retry_at() > now:
            return
        for row in self.db.due(self.owner, now):
            pid = row["id"]
            if now - row["due"] > 3600:
                self.db.transition(pid, self.owner, "scheduled", "missed")
            elif self.db.transition(pid, self.owner, "scheduled", "sending"):
                p = json.loads(row["body"])
                try:
                    self.tg.send(self.owner, self.describe(p))
                except VendorError as e:
                    if e.status == 429:
                        # A provider-confirmed rejection did not deliver; timeouts may have.
                        retry_at = int(self.clock().timestamp()) + (e.retry_after or 30)
                        self.db.retry(pid, self.owner, retry_at)
                        return
                    self.db.transition(pid, self.owner, "sending", "uncertain")
                    print("Reminder delivery not verified; see /reminders.", file=sys.stderr, flush=True)
                else:
                    self.db.transition(pid, self.owner, "sending", "sent")

    def poll(self, *, deliver_inline=True):
        if deliver_inline:
            self.deliver_due()
        offset = self.db.offset(int(self.clock().timestamp()))
        updates = self.tg.call("getUpdates", offset=offset, timeout=8, limit=20,
                               allowed_updates=["message", "callback_query"])
        if not isinstance(updates, list):
            raise VendorError("invalid update feed")
        for update in updates:
            uid = update.get("update_id") if isinstance(update, dict) else None
            if type(uid) is not int or uid < offset:
                continue
            self.handle(update)
            offset = uid + 1
            self.db.checkpoint(offset, int(self.clock().timestamp()))
            if deliver_inline:
                self.deliver_due()


def schedule_worker(path, tg, owner, zone, stop):
    db = Store(path)
    app = App(tg, None, db, owner, zone)
    try:
        while not stop.is_set():
            try:
                app.deliver_due()
            except (OSError, RuntimeError, sqlite3.Error):
                # Keep the worker alert without including local paths or payloads.
                print("Reminder worker could not access its state.", file=sys.stderr, flush=True)
            stop.wait(2)
    finally:
        db.close()


def setup(path):
    if path.exists():
        raise ValueError("configuration already exists; edit or back it up first")
    tz = input("IANA timezone [Asia/Jerusalem]: ").strip() or "Asia/Jerusalem"
    ZoneInfo(tz)
    tg_token = getpass.getpass("Telegram bot token, from @BotFather: ").strip()
    tg = Telegram(tg_token)
    me, hook = tg.call("getMe"), tg.call("getWebhookInfo")
    if (not isinstance(me, dict) or me.get("is_bot") is not True or me.get("id") != tg.bot_id or
            not re.fullmatch(r"[A-Za-z0-9_]{5,64}", str(me.get("username", ""))) or
            not isinstance(hook, dict) or hook.get("url") != ""):
        raise ValueError("use a dedicated Telegram bot without a webhook")
    print("Use a new dedicated bot; stop any other poller before continuing.")
    code = secrets.token_urlsafe(14)
    print("In a PRIVATE chat with @" + me["username"] + ", send exactly:\n/pair " + code, flush=True)
    cutoff, offset, owner = time.monotonic() + 120, 0, None
    while not owner and time.monotonic() < cutoff:
        updates = tg.call("getUpdates", offset=offset, timeout=8, allowed_updates=["message", "callback_query"])
        for update in updates:
            offset = update["update_id"] + 1
            m = update.get("message", {})
            cid = m.get("chat", {}).get("id")
            if isinstance(cid, int) and cid > 0 and owner_message(m, cid) and secrets.compare_digest(
                m.get("text", "").encode(), ("/pair " + code).encode()
            ):
                owner = cid
                break
    if not owner:
        raise ValueError("pairing timed out")
    key = getpass.getpass("OpenAI API key (not your ChatGPT password): ").strip()
    if not key:
        raise ValueError("API key required")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(dict(owner=owner, telegram_token=tg_token, openai_api_key=key,
                       timezone=tz, start_offset=offset), f, indent=2)
    print("Pairing saved. Run python3 -m tazkir to start.")


def open_lock(directory):
    fd = os.open(directory / "run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("lock must be a regular file")
    lock = os.fdopen(fd, "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise ValueError("another instance already uses this configuration") from None
    return lock


def main():
    args = argparse.ArgumentParser(description="Tazkir personal assistant")
    args.add_argument("--config", default="~/.config/tazkir/config.json")
    args.add_argument("--google-client-json")
    args.add_argument("command", nargs="?", choices=["run", "setup", "google-setup"], default="run")
    a = args.parse_args()
    os.umask(0o077)
    path = Path(a.config).expanduser()
    try:
        if a.command == "setup":
            setup(path)
            return
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise ValueError("configuration must be a private regular file (chmod 600)")
        cal_path = path.parent / "google-calendar.json"
        if a.command == "google-setup":
            if not a.google_client_json:
                raise ValueError("google-setup requires --google-client-json")
            from .calendar import enroll
            with open_lock(path.parent):
                enroll(a.google_client_json, cal_path)
            print("Dedicated Tazkir calendar configured. Restart the bot.")
            return
        calendar = None
        if cal_path.exists():
            from .calendar import Calendar
            calendar = Calendar(cal_path)
        with path.open(encoding="utf-8") as f:
            config = json.load(f)
        owner = config["owner"]
        if type(owner) is not int or owner <= 0:
            raise ValueError("invalid owner")
        with open_lock(path.parent):
            tg = Telegram(config["telegram_token"])
            zone = ZoneInfo(config["timezone"])
            db_path = path.parent / "assistant.sqlite3"
            for state in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
                if state.is_symlink() or state.exists() and not state.is_file():
                    raise ValueError("state must consist of regular files")
            db = Store(db_path)
            db.bind(owner, tg.bot_id)
            start_offset = config.get("start_offset", 0)
            if type(start_offset) is not int or start_offset < 0:
                raise ValueError("invalid pairing offset")
            db.initialize_cursor(start_offset, int(time.time()))
            db.recover(owner)
            planner = Planner(config["openai_api_key"], config.get("openai_model", "gpt-4.1-mini"),
                              config.get("anthropic_api_key"))
            app = App(tg, planner, db, owner, zone, calendar=calendar)
            stop = threading.Event()
            worker = threading.Thread(target=schedule_worker, args=(db_path, tg, owner, zone, stop),
                                      name="reminder-worker")
            worker.start()
            print("Tazkir is running.", flush=True)
            delay = 1
            try:
                while True:
                    try:
                        app.poll(deliver_inline=False)
                        delay = 1
                    except (VendorError, ValueError, KeyError, TypeError) as e:
                        print("Polling interrupted: " + type(e).__name__ + "; retrying.", file=sys.stderr, flush=True)
                        wait = e.retry_after if isinstance(e, VendorError) else None
                        time.sleep(wait or delay)
                        delay = min(delay * 2, 30)
            finally:
                stop.set()
                worker.join()
                db.close()
    except KeyboardInterrupt:
        return
    except (OSError, ValueError, KeyError, VendorError, ZoneInfoNotFoundError, ModuleNotFoundError) as e:
        # Avoid logging request URLs, credentials or raw provider output.
        details = str(e) if type(e) in (ValueError, VendorError) and type(e) is not json.JSONDecodeError else type(e).__name__
        print("Setup or startup failed: " + details, file=sys.stderr)
        raise SystemExit(1) from None


def terminate(_signum, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    main()
