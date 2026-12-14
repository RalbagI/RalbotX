# Security policy

Reporting: use GitHub's private vulnerability report if available. If the option is unavailable, request a private contact without describing the flaw in a public issue. Never share bot tokens, API keys, personal messages or calendar data.

Supported: latest release on main, currently 0.1 preview. Run as an unprivileged user with a dedicated bot and API credentials. The bot only accepts a paired private chat. Model responses are untrusted proposals and are never evaluated as code. Claude support is optional and disables its tools; this is not a security sandbox for untrusted local executables. If credentials leak, rotate the Telegram/API keys, revoke Google access if affected, stop the bot and review recent activity.

No telemetry server operated by the project. Telegram and whichever external inference and calendar providers you enable process the data they receive under their own terms; see README for data flow and storage.
