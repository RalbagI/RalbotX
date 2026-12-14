# תזכיר · Tazkir

עוזר אישי קטן בעברית, בהתקנה עצמית. שולחים לבוט בטלגרם הודעה, תמונה או הקלטה; הוא מציע **תזכורת, משימה או אירוע**, ואתם בודקים ומאשרים בלחיצה. בלי Home Assistant, בלי Ralbot ובלי Dot.

> גרסת ניסיון (0.1). לא מיועד לתזכורות קריטיות. הבוט צריך מחשב דולק וזמין כדי לשלוח תזכורות.

## התקנה ראשונה (Linux, Python 3.11+)

1. פתחו בוט ייעודי ב־[@BotFather](https://t.me/BotFather). אל תשתפו את הטוקן.
2. צרו מפתח API בפרויקט שלכם ב־[OpenAI](https://platform.openai.com/api-keys). השימוש מחויב בנפרד ממנוי ChatGPT. מומלץ פרויקט ייעודי והתראות תקציב.
3. שכפלו את הריפו והריצו מתוך התיקייה:

```sh
git clone --recurse-submodules https://github.com/RalbagI/RalbotX.git
cd RalbotX
python3 -m tazkir setup
python3 -m tazkir
```

אשף ההתקנה מבקש אזור זמן, טוקן וקוד צימוד חד־פעמי ששולחים לבוט בשיחה פרטית. רק אותו חשבון יכול לתת לו משימות. סודות נכתבים לקובץ מקומי בהרשאה 0600. אל תריצו כ־root ואל תשתמשו בבוט קיים שמחובר לשירות אחר.

נסו: ״תזכיר לי בעוד 5 דקות להכניס את הכביסה״. בדקו את ההצעה ולחצו אישור. הפקודות `/tasks`, `/reminders`, `/events` מציגות עד 10 פריטים בכל קטגוריה. במקרה של תאריך לא ברור, שלחו שוב את ההודעה עם הפרט החסר.

## Optional bots: Hilan and Cibus

This repository includes two separate projects as pinned Git submodules:

- [Hilan](integrations/hilan): proposes hours for review and approval.
- [Cibus](integrations/cibus): sends month-end reminders; it does not purchase vouchers.

Clone with the command above, or run `git submodule update --init --recursive` in an existing checkout. Each bot has its own README, Apache-2.0 license, settings and credentials. They are not installed or started by Tazkir and do not share its Telegram bot token, database or calendar permissions. This repository's MIT license covers only its own code.

### יומן

ברירת המחדל: קובץ ICS שאפשר לייבא ליומן שבחרתם, בלי לתת לבוט הרשאה לקרוא את היומן. **אישור בבוט לבדו לא מייבא את הקובץ**.

אופציונלי: כתיבה ישירה ליומן Google נפרד בשם Tazkir, לא ליומן הראשי ולא לאירועים קיימים. [הוראות חיבור](docs/google-calendar.md). אין שליחת הזמנות לאורחים.

### מנוע ההצעות

ברירת המחדל היא OpenAI API לטקסט, תמונות ותמלול. לבקשות טקסט אפשר לבחור ב־[Claude Code CLI](https://code.claude.com/docs/en/cli-reference) בגרסה שתומכת ב־`--bare`: התקינו את הבינארי לפי הוראות הספק, ואז הוסיפו `anthropic_api_key` לקובץ התצורה הפרטי. תמלול ותמונות עדיין משתמשים ב־OpenAI; התמלול נשלח ל־Claude כשהוא מנוע ההצעות. Claude רץ ללא כלים, תיקייה זמנית, תצורה מבודדת וללא גישה שמעניק לו הבוט ליומן. אין גישה ל־shell מטלגרם. אין תמיכה ב־Codex CLI בגרסה הזאת.

### תזכורות והרצה קבועה

התזכורות נשמרות ב־SQLite. מומלץ להריץ כשירות משתמש; ראו [דוגמת systemd](contrib/tazkir.service), החליפו את `WorkingDirectory`, העתיקו ל־`~/.config/systemd/user/` והריצו `systemctl --user enable --now tazkir.service`. להרצה אחרי התנתקות נדרשת הגדרת lingering לפי מערכת ההפעלה. מחשב ישן/כבוי לא שולח; תזכורת באיחור עד שעה נשלחת עם החזרה, ואחרי שעה מסומנת כמוחמצת. כשלא ידוע אם טלגרם קיבל את ההודעה, היא מסומנת כלא מאומתת ולא נשלחת שוב על עיוור. כשהשרת מאשר שהשליחה נדחתה בגלל מגבלת קצב, הבוט ממתין לפני ניסיון חוזר. עיבוד הודעה באמצעות AI לא עוצר את המתזמן. הגרסה הראשונה לא כוללת תזכורות מחזוריות, ניתוח של תיבה/קבוצות, או זיכרון שיחה כללי.

### פרטיות, פיתוח ורישיון

- שולחים לספקים רק את התוכן שהעברתם לבוט לטיפול. טלגרם ושירותי AI חיצוניים מעבדים את התוכן; התקנה עצמית אינה עיבוד מקומי בלבד. אין לשתף סיסמאות, מסמכי זיהוי או מידע שאין לכם רשות לשלוח. הגדרת OpenAI `store: false` אינה הבטחת אפס שמירה אצל ספק.
- תוכן גולמי ותמונות לא נכתבים למסד. כותרות והערות של הצעות (גם כאלה שלא אושרו), משימות ואירועים נשמרים מקומית. עצרו את השירות וגבו או מחקו את `~/.config/tazkir/assistant.sqlite3*` לפי הצורך; המחיקה מסירה גם תזכורות שטרם נשלחו. מחיקה מקומית לא מוחקת תוכן מספק חיצוני.
- בדיקות: `python3 -m unittest discover -s tests -v`. הבדיקות משתמשות בספקים מדומים ואינן זקוקות לסודות. בסיס הריצה משתמש בספרייה הסטנדרטית של Python. תלויות Google האופציונליות הן נפרדות.
- [מדיניות אבטחה](SECURITY.md) · [רישיון MIT](LICENSE). הפרויקט אינו מוצר רשמי של Telegram, Google, OpenAI או Anthropic.

CI: contrib/github-actions-ci.yml is a ready-to-enable template. A maintainer with workflow permission can copy it to .github/workflows/ci.yml.
