# חיבור אופציונלי ל־Google Calendar

אם קובץ ICS מספיק לכם, דלגו על השלב הזה. החיבור מוסיף תלות והגדרות OAuth.

1. בקונסול Google Cloud פתחו פרויקט משלכם, הפעילו את Calendar API והגדירו מסך OAuth. לצורך ניסיון לא פומבי, הוסיפו את חשבון Google שלכם כמשתמש בדיקה לפי הגדרת הפרויקט.
2. צרו OAuth client מסוג Desktop app והורידו את ה־JSON מחוץ לריפו. אין להעלות את הקובץ ואת קובץ ההרשאה ל־GitHub.
3. בצעו את הצימוד לטלגרם קודם, ועצרו את הבוט לפני הגדרת Google Calendar. התקינו את התלות האופציונלית בסביבה וירטואלית:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-google.txt
.venv/bin/python -m tazkir google-setup --google-client-json /path/to/client.json
.venv/bin/python -m tazkir
```

ההתקנה מבקשת רק את `calendar.app.created` ויוצרת יומן נפרד בשם Tazkir. בהרצת systemd עברו ל־Python מאותה סביבה וירטואלית. אם לא אומתה כתיבה, אפשר ללחוץ שוב על סנכרון ב־`/events`; מזהה האירוע נשאר זהה. כדי לנתק, עצרו את הבוט, הסירו את ההרשאה בחשבון Google ואת `google-calendar.json` מתוך תיקיית התצורה. הפעולה לא מוחקת את היומן ואינה מחזירה אירועים שכבר נשמרו.

מקורות: [Google OAuth for desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app), [Calendar scopes](https://developers.google.com/workspace/calendar/api/auth), [Events: insert](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert).
