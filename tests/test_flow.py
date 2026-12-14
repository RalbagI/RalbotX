import datetime as dt
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from zoneinfo import ZoneInfo

from tazkir.__main__ import App
from tazkir.calendar import confirms_event
from tazkir.core import UTC, Store, ics, validate
from tazkir.providers import Planner, Telegram, VendorError

NOW = dt.datetime(2026, 12, 14, 16, 0, tzinfo=UTC)
ZONE = ZoneInfo("Asia/Jerusalem")
OWNER = 123
WHEN = "2026-12-14T19:00:00+02:00"


def plan(kind, when=None, minutes=None):
    return {"kind": kind, "title": "להביא ציוד", "when": when, "minutes": minutes, "notes": "שורה, אחת"}


class FakeTelegram:
    def __init__(self):
        self.messages, self.docs, self.answers, self.updates, self.downloads = [], [], [], [], []
        self.fail = False

    def send(self, owner, text, keyboard=None):
        if self.fail:
            raise VendorError("ambiguous delivery")
        self.messages.append((owner, text, keyboard))

    def document(self, owner, data):
        self.docs.append((owner, data))

    def media(self, fid):
        self.downloads.append(fid)
        return b"fake"

    def call(self, method, **kw):
        if method == "getUpdates":
            return [x for x in self.updates if x["update_id"] >= kw["offset"]]
        self.answers.append(kw)


class FakePlanner:
    def __init__(self):
        self.result, self.inputs = plan("reminder", WHEN), []

    def classify(self, text, photo, *_):
        self.inputs.append((text, photo))
        return self.result

    def transcript(self, _):
        return "voice contents"


class FakeCalendar:
    def __init__(self):
        self.writes = []
        self.fail = False

    def write(self, payload, event_id):
        self.writes.append((payload, event_id))
        if self.fail:
            raise VendorError("ambiguous delivery")


class Flow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        self.tg, self.p = FakeTelegram(), FakePlanner()
        self.now = NOW
        self.db = Store(self.path)
        self.a = App(self.tg, self.p, self.db, OWNER, ZONE, lambda: self.now)

    def msg(self, text="תזכיר לי להכין ציוד", owner=OWNER, room="private", **extra):
        return {"update_id": 10, "message": {"chat": {"id": owner, "type": room},
                    "from": {"id": owner, "is_bot": False}, "text": text, **extra}}

    def cb(self, data, user=OWNER, room="private"):
        return {"update_id": 11, "callback_query": {"id": "fake", "data": data,
                "from": {"id": user, "is_bot": False}, "message": {"chat": {"id": OWNER, "type": room}}}}

    def approve(self):
        data = self.tg.messages[-1][2][0][0]["callback_data"]
        return self.cb(data)

    def test_reminder_requires_approval_then_survives_restart(self):
        self.a.handle(self.msg())
        cb = self.approve()
        self.assertFalse(self.db.due(OWNER, int(NOW.timestamp()) + 3600))
        self.a.handle(cb)
        self.a.handle(cb)
        self.now += dt.timedelta(hours=1)
        second_db = Store(self.path)
        self.addCleanup(second_db.db.close)
        second = App(self.tg, self.p, second_db, OWNER, ZONE, lambda: self.now)
        first = len(self.tg.messages)
        second.deliver_due()
        second.deliver_due()
        self.assertEqual(len(self.tg.messages), first + 1)

    def test_pairing_does_not_allow_other_user_or_group(self):
        self.a.handle(self.msg(owner=999, photo=[{"file_id": "foreign"}]))
        self.a.handle(self.msg(room="group"))
        self.assertEqual(self.tg.downloads, [])
        self.assertEqual(self.p.inputs, [])
        self.a.handle(self.msg())
        self.a.handle(self.cb(self.approve()["callback_query"]["data"], user=999))
        self.assertEqual(self.db.by_source(10)["status"], "pending")

    def test_replayed_update_does_not_reclassify(self):
        self.tg.updates = [self.msg()]
        self.a.poll()
        self.a.poll()
        self.a.handle(self.msg())
        self.assertEqual(len(self.p.inputs), 1)
        self.assertEqual(self.db.offset(), 11)

    def test_calendar_file_approval_is_idempotent(self):
        self.p.result = plan("event", WHEN, 30)
        self.a.handle(self.msg())
        cb = self.approve()
        self.a.handle(cb)
        self.a.handle(cb)
        self.assertEqual(len(self.tg.docs), 1)
        data = self.tg.docs[0][1].decode()
        self.assertIn("DTSTART:20261214T170000Z", data)
        self.assertIn("DTEND:20261214T173000Z", data)
        self.assertIn("שורה\\, אחת", data)

    def test_calendar_retry_preserves_id_and_does_not_export_on_unknown(self):
        calendar = FakeCalendar()
        calendar.fail = True
        self.a.calendar = calendar
        self.p.result = plan("event", WHEN, 30)
        self.a.handle(self.msg())
        self.a.handle(self.approve())
        self.assertEqual(self.tg.docs, [])
        row = self.db.by_source(10)
        self.assertEqual(row["status"], "calendar")
        calendar.fail = False
        self.a.handle(self.cb("file:" + row["id"]))
        self.a.handle(self.cb("file:" + row["id"]))
        self.assertEqual([x[1] for x in calendar.writes], [row["id"]] * 2)
        self.assertEqual(self.db.by_source(10)["status"], "synced")

    def test_expiry(self):
        self.a.handle(self.msg())
        cb = self.approve()
        self.now += dt.timedelta(minutes=15)
        self.a.handle(cb)
        self.assertEqual(self.db.by_source(10)["status"], "expired")

    def test_voice_photo_and_task_completion(self):
        self.p.result = plan("task")
        self.a.handle(self.msg(text="", voice={"file_id": "voice", "duration": 30},
                               photo=[{"file_id": "photo"}]))
        self.assertEqual(self.p.inputs, [("\nvoice contents", b"fake")])
        self.a.handle(self.approve())
        pid = self.db.by_source(10)["id"]
        self.a.handle(self.cb("done:" + pid))
        self.assertEqual(self.db.by_source(10)["status"], "done")

    def test_does_not_guess_ambiguous_time(self):
        self.p.result = plan("question")
        self.a.handle(self.msg())
        self.assertIsNone(self.db.by_source(10))
        self.assertIsNone(self.tg.messages[-1][2])

    def test_reminder_uncertainty_is_not_retried(self):
        self.a.handle(self.msg())
        self.a.handle(self.approve())
        self.now += dt.timedelta(hours=1)
        self.tg.fail = True
        self.a.deliver_due()
        self.assertEqual(self.db.by_source(10)["status"], "uncertain")
        self.tg.fail = False
        before = len(self.tg.messages)
        self.a.deliver_due()
        self.assertEqual(len(self.tg.messages), before)

    def test_confirmed_reminder_rate_limit_is_retried_only_after_delay(self):
        self.a.handle(self.msg())
        self.a.handle(self.approve())
        self.now += dt.timedelta(hours=1)
        send = self.tg.send
        with patch.object(self.tg, "send", side_effect=VendorError("HTTP 429", status=429, retry_after=120)) as attempt:
            self.a.deliver_due()
            self.now += dt.timedelta(seconds=119)
            self.a.deliver_due()
            self.assertEqual(attempt.call_count, 1)
        self.now += dt.timedelta(seconds=1)
        with patch.object(self.tg, "send", wraps=send) as attempt:
            self.a.deliver_due()
            self.a.deliver_due()
            self.assertEqual(attempt.call_count, 1)
        self.assertEqual(self.db.by_source(10)["status"], "sent")

    def test_rate_limit_pauses_other_scheduled_deliveries(self):
        self.a.handle(self.msg())
        self.a.handle(self.approve())
        self.a.handle(dict(self.msg(), update_id=44))
        self.a.handle(self.approve())
        self.now += dt.timedelta(hours=1)
        with patch.object(self.tg, "send", side_effect=VendorError("rate", status=429, retry_after=60)) as attempt:
            self.a.deliver_due()
            self.a.deliver_due()
            self.assertEqual(attempt.call_count, 1)
        self.now += dt.timedelta(seconds=60)
        self.a.deliver_due()
        self.assertEqual(self.db.by_source(10)["status"], "sent")
        self.assertEqual(self.db.by_source(44)["status"], "sent")

    def test_stale_retry_never_sends_outside_delivery_window(self):
        self.a.handle(self.msg())
        self.a.handle(self.approve())
        self.now += dt.timedelta(hours=1)
        with patch.object(self.tg, "send", side_effect=VendorError("rate", status=429, retry_after=3601)):
            self.a.deliver_due()
        self.now += dt.timedelta(seconds=3601)
        self.a.deliver_due()
        self.assertEqual(self.db.by_source(10)["status"], "missed")

    def test_cursor_accepts_reseed_after_idle_without_replaying_recent_updates(self):
        ts = int(NOW.timestamp())
        self.db.initialize_cursor(5000, ts)
        self.tg.updates = [self.msg("prior id")]
        self.a.poll()
        self.assertEqual(self.p.inputs, [])
        self.now += dt.timedelta(days=7)
        self.a.poll()
        self.assertEqual(len(self.p.inputs), 1)
        self.assertEqual(self.db.offset(), 11)
        self.db.initialize_cursor(5000, int(self.now.timestamp()))
        self.assertEqual(self.db.offset(), 11)

    def test_state_is_tied_to_owner_and_bot(self):
        self.db.bind(OWNER, 321)
        self.db.bind(OWNER, 321)
        with self.assertRaises(ValueError):
            self.db.bind(OWNER, 987)
        with self.assertRaises(ValueError):
            self.db.bind(OWNER + 1, 321)

    def test_malformed_update_does_not_block_valid_message(self):
        self.tg.updates = [None, {"update_id": "bad"}, self.msg()]
        with patch.object(self.tg, "call", return_value=self.tg.updates):
            self.a.poll()
        self.assertEqual(self.db.offset(), 11)

    def test_recovery_and_stale(self):
        self.a.handle(self.msg())
        self.a.handle(self.approve())
        self.now += dt.timedelta(hours=3)
        self.a.deliver_due()
        self.assertEqual(self.db.by_source(10)["status"], "missed")
        row = self.db.by_source(10)
        self.db.transition(row["id"], OWNER, "missed", "sending")
        self.db.recover(OWNER)
        self.assertEqual(self.db.by_source(10)["status"], "uncertain")


class Validation(unittest.TestCase):
    def test_reject_unknown_action_and_properties(self):
        for p in [plan("shell"), dict(plan("task"), command="ls"), plan("event", WHEN, True)]:
            with self.assertRaises(ValueError):
                validate(p, ZONE, NOW)

    def test_reject_past_time_and_nonexistent_local_time(self):
        for when in ["2026-12-13T19:00:00+02:00", "2026-12-14T19:15:00+03:00",
                     "2027-03-26T02:30:00+02:00", "2027-10-31T01:30:00+03:00", "2026-12-14T19:00:00"]:
            with self.assertRaises(ValueError):
                validate(plan("reminder", when), ZONE, NOW)

    def test_fold_injection_and_utf8(self):
        raw = validate(dict(plan("event", WHEN, 30), title="מ" * 150, notes="א\nBEGIN:VEVENT"), ZONE, NOW)
        data = ics(raw, "event")
        self.assertTrue(all(len(row) <= 75 for row in data.split(b"\r\n")))
        self.assertEqual(data.split(b"\r\n").count(b"BEGIN:VEVENT"), 1)
        data.decode("utf-8")

    def test_confirmed_rate_limit_keeps_provider_backoff(self):
        tg = Telegram("123456:" + "X" * 24)
        with patch("tazkir.providers.request", return_value=b'{"ok":false,"error_code":429,"parameters":{"retry_after":75}}'):
            with self.assertRaises(VendorError) as result:
                tg.send(1, "test")
        self.assertEqual((result.exception.status, result.exception.retry_after), (429, 75))

    def test_incomplete_ai_results_never_become_proposals(self):
        service = Planner("test", "test")
        for status in ("failed", "incomplete"):
            body = {"status": status, "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(plan("task"))}]}]}
            with patch("tazkir.providers.request", return_value=json.dumps(body).encode()):
                with self.assertRaises(VendorError):
                    service.classify("synthetic", None, NOW, ZONE)

    def test_valid_ai_response_is_structured_and_not_stored_by_request(self):
        service = Planner("test", "test")
        body = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(plan("task"))}]}]}
        with patch("tazkir.providers.request", return_value=json.dumps(body).encode()) as call:
            self.assertEqual(service.classify("synthetic", None, NOW, ZONE), plan("task"))
        sent = call.call_args.kwargs["payload"]
        self.assertIs(sent["store"], False)
        self.assertNotIn("tools", sent)

    def test_calendar_confirmation_checks_details_not_only_the_event_id(self):
        expected = {"id": "event123", "summary": "A", "description": "B",
                    "start": {"dateTime": "2026-12-14T17:00:00+00:00"},
                    "end": {"dateTime": "2026-12-14T17:30:00+00:00"}}
        event = dict(expected, extendedProperties={"private": {"tazkirId": "event123"}},
                     start={"dateTime": "2026-12-14T19:00:00+02:00"})
        self.assertTrue(confirms_event(event, expected))
        for delta in ({"summary": "edited"}, {"status": "cancelled"}, {"end": {"date": "2026-12-14"}}):
            self.assertFalse(confirms_event(dict(event, **delta), expected))

    def test_token_validation(self):
        with self.assertRaises(ValueError):
            Telegram("12345:abc/../../")


if __name__ == "__main__":
    unittest.main()
