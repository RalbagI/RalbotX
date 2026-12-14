# Review notes · December 2026

This pass covered the assistant, the pinned Hilan and Cibus projects, setup, sensitive data boundaries, provider contracts, restart behavior and their tests.

- **Assistant:** moved reminder delivery out of the AI polling loop, made Telegram rate limits persistent and shared across reminders, bound local state to the paired owner and bot, handled idle Telegram cursor reseeding, validated provider replies before approving proposals, and require matching Google event details before reporting that a prior write succeeded.
- **Hilan:** switching daily review off invalidates its outstanding approvals even after switching on again. Actual-hours replies are bound to their exact prompts. Bot setup suspends existing write approvals before credential changes; incomplete preview deliveries cannot authorize writes. The installer verifies tracked backend files against the pinned revision plus the shipped patch.
- **Cibus:** manual and scheduled reads now share the provider's rate limit across restarts; the integration is still read-only. Both standalone bots reject non-regular SQLite state files.

Verification: Python unit and workflow tests, both Node test suites, Bash syntax checks, Git whitespace checks and a dependency advisory check for Hilan's application lockfile. No real Telegram chat, Cibus account, employer attendance system or Google Calendar was connected or changed. An unverified Telegram send is not automatically retried. A readback failure on a Hilan save continues to lock that date; it is not permission to resend.
