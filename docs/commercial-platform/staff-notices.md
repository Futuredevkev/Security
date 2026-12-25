# Notices for staff

The bell at the top of the staff app lists what needs attention. It checks for
news every 30 seconds while the page is visible, and so do the counters on the
Orders and Approvals tabs.

| Notice | Who sees it |
| --- | --- |
| An order was returned | The seller who prepared it |
| A seller disputes an assigned sale | Owner and branch manager |
| A reward notice was rejected, ran out of retries or has an uncertain result | Owner |

Reading a notice does not resolve its cause. Each worker has their own read
marks. Notices are deleted after 30 days.

## Summary for the owner

Each morning the owner finds one notice for every branch with activity: sales
and refunds of the previous day, money missing or left over when registers were
closed, registers still open and what waits for review. Shortages and surpluses
are listed apart, so one does not hide the other. New installations have it at
8:00 in the time zone of the organization. To add or move it:

```json
"owner_summary": {"hour": 8}
```

Managers and cashiers do not see it. To also receive it on Telegram, add the
private chat of the owner as `owner_chat` in the settings below. It has to
differ from the store chats, because the summary has amounts. Everything else
in this document about messages applies to it too.

The figures are those of the moment the notice was made. Later corrections show
in Reports. Security incidents have their own summary in the recorder.

## Store chat on Telegram

Optional. One chat for each branch, for staff only. A message says what happened
and which screen to open. It never names a customer, a worker, an amount or an
order.

1. Create a bot with BotFather and add it to the chat of the store.
2. Save the bot token, and nothing else, in a file that only the service account
   can read.
3. Add this to the private settings file and restart:

```json
"telegram": {
  "token_file": "/private/telegram-token",
  "chats": {"<branch id>": "-1001234567890"},
  "owner_chat": "123456789",
  "language": "es",
  "maturity": "locally_tested"
}
```

With `locally_tested` the app only sends to a local test server. Change the
value only after the owner approves a supervised test with the real bot. See
`ChannelMaturity` in `commercial/models.py`.

A message is repeated only when it certainly did not leave: no connection, or
Telegram asked to wait. An uncertain result is not repeated. A message older
than one hour is not sent. The inbox keeps every notice either way, and the
owner sees how many chat messages were not confirmed in the last day.

## Limits

- Customers cannot choose Telegram as a channel for their rewards. A bot can
  write only to people who started a conversation with it, so that needs its own
  linking step and consent.
- Security incidents keep their own queue in the recorder. This module works
  without it.
- No real bot has been connected.

## Upgrade

Schema 22 adds these tables and the missing indexes for customer deletion. It
changes no existing data. An older version does not open an upgraded database,
so take a backup first.
