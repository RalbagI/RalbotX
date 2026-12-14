"""Optional Google Calendar, restricted to calendars created by this OAuth app."""
import datetime as dt
import json
import os
import urllib.parse
from pathlib import Path

from .providers import VendorError, decode_object, request

SCOPE = "https://www.googleapis.com/auth/calendar.app.created"
BASE = "https://www.googleapis.com/calendar/v3"


def enroll(secrets_file, state):
    from google_auth_oauthlib.flow import InstalledAppFlow

    if state.exists():
        raise ValueError("a dedicated calendar is already configured")
    flow = InstalledAppFlow.from_client_secrets_file(secrets_file, [SCOPE], autogenerate_code_verifier=True)
    creds = flow.run_local_server(host="127.0.0.1", port=0, open_browser=True, timeout_seconds=180)
    if set(creds.granted_scopes or creds.scopes or []) != {SCOPE} or not creds.refresh_token:
        raise ValueError("Google did not grant exactly the dedicated-calendar scope and offline access")
    data = json.loads(request(BASE + "/calendars", payload={"summary": "Tazkir"}, key=creds.token))
    fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump({"calendar": data["id"], "credentials": json.loads(creds.to_json())}, out)


class Calendar:
    def __init__(self, file):
        from google.oauth2.credentials import Credentials

        file = Path(file)
        if file.is_symlink() or not file.is_file() or file.stat().st_mode & 0o077:
            raise ValueError("calendar authorization must be a private regular file")
        data = json.loads(file.read_text(encoding="utf-8"))
        payload = data["credentials"]
        if payload.get("token_uri") != "https://oauth2.googleapis.com/token" or set(payload.get("scopes") or []) != {SCOPE}:
            raise ValueError("invalid Google authorization scope or endpoint")
        self.creds = Credentials.from_authorized_user_info(payload, scopes=[SCOPE])
        calendar_id = data.get("calendar")
        if not isinstance(calendar_id, str) or not calendar_id.endswith("@group.calendar.google.com"):
            raise ValueError("expected a dedicated Google calendar")
        self.events = BASE + "/calendars/" + urllib.parse.quote(calendar_id, safe="") + "/events"

    def write(self, plan, pid):
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import Request
        import requests

        if not self.creds.valid:
            with requests.Session() as session:
                session.trust_env = False
                try:
                    base_request = Request(session=session)

                    def refresh_request(*args, **kwargs):
                        kwargs["timeout"] = 20
                        return base_request(*args, **kwargs)

                    self.creds.refresh(refresh_request)
                except (GoogleAuthError, requests.RequestException):
                    raise VendorError("Google authorization failed") from None
        start = dt.datetime.fromisoformat(plan["when"])
        payload = {"id": pid, "summary": plan["title"], "description": plan["notes"],
                   "start": {"dateTime": start.isoformat()},
                   "end": {"dateTime": (start + dt.timedelta(minutes=plan["minutes"])).isoformat()},
                   "extendedProperties": {"private": {"tazkirId": pid}}}
        try:
            raw = request(self.events + "?sendUpdates=none", key=self.creds.token, payload=payload)
        except VendorError as e:
            if e.status != 409:
                raise
            raw = request(self.events + "/" + pid, key=self.creds.token)
        if not confirms_event(decode_object(raw), payload):
            raise VendorError("event was not verified")


def confirms_event(event, expected):
    # A conflict/readback can refer to an event the owner edited or cancelled.
    # Never overwrite it, and only report success if the approved details match.
    try:
        return (
            event["id"] == expected["id"] and event.get("status") != "cancelled" and
            event["extendedProperties"]["private"]["tazkirId"] == expected["id"] and
            event["summary"] == expected["summary"] and
            (event.get("description") or "") == expected["description"] and
            all(dt.datetime.fromisoformat(event[part]["dateTime"]) ==
                dt.datetime.fromisoformat(expected[part]["dateTime"])
                for part in ("start", "end"))
        )
    except (KeyError, TypeError, ValueError):
        return False
