# Adaptive analysis work log

## Design and acceptance plan

Existing staff question -> sales/ask -> staff_chat._access -> Counter
-> sales_reports and insights.report -> StaffChat. Keep that path and
add bounded calculations over the same indexed branch buckets. Insights
access revisions, intake deduplication, flow transitions, occupancy anchors
and retention remain authoritative. Monitoring does not certify a queue.
Orders and sales can represent the same transaction. Campaign reserves
are not exposure. Team incentives do not establish service capacity.

Existing security question -> admin security_chat -> Event, Recordings,
security_alerts and sensors -> SecurityChat. Preserve the camera filter.
StatsEmitter and watchdog report operational signals. A frame timestamp
does not certify a recording. Zone polygons and masks are view specific.
Planned review -> incident repository settings plus journal -> isolated
training -> shadow score -> explicit approval -> atomic pointer -> rollback.
Keep classifier examples separate from operational confirmations.

|ID|Owner and extension|Reference and test|Withdrawal|
|---|---|---|---|
|A, A01|sales_day by branch and currency|previous week MAE, 4 weeks plus 2 cuts|remove branch setting|
|A02|Insights and measured service|static capacity, queue error|ignore simulation|
|A03|camera sample|unchanged calibrated view, false alarms|discard reference|
|A04|StatsEmitter|current pressure, time error|ignore trend|
|A05|Insights flow|covered hour rate, missing cells|hide layer|
|A06|campaigns and net ledger|control rate, exact reconciliation|drop comparison|
|A07|team and queue|current stations, capacity deficit|ignore scenario|
|A08|zone editor|current coverage, known geometry|discard proposal|
|A09|recordings and sensors|verified capabilities, missed outages|withdraw matrix|
|A10|resolved incidents|prior covered period, duplicate count|remove grouping|
|B|incident repository|video versus corroboration, false positives|revoke|
|C, D|classification and Health|held out confusion versus incumbent|restore pointer|

Before measurement require exact synthetic arithmetic and isolation,
zero extra false positives for promotion and no worse held out error.
Target under 100 ms per small in-memory calculation, 1 MiB per model,
one training operation per installation. No provider downloads, customer
access, automatic changes to alerts, roster or ledger. Pending rows are
design targets until linked to executable evidence.

## A01 daily staff integration

In commercial Settings set forecasts[branch_id] to an object with
minimum (4 to 10), horizon (1 to 6 local days) and excluded (local ISO
dates for holidays, promotions, stockouts or exceptional hours). Remove
the key and reload to pause. Owner, manager and admin can ask Net sales
forecast or Pronóstico de ventas netas. Evidence rechecks access and
reads the current sales_day primary key. No new retention. Inspect
closures before relying on the sample. A closed shift cannot certify
all hours. An absent day with no shifts is unknown. The backtest
uses current corrected totals, without historical correction timestamps.

Run python -m unittest commercial.tests.test_forecast. Two tests passed
including six synthetic shifts, median MAE 0 versus 400 minor units
over two cuts, a losing rising series, zero demand and denial. Strict
commercial mypy initially rejected inferred evidence row types, then
passed after explicit typing. Ruff, commercial build, lint and locale
check passed. No field accuracy claim. Hourly orders and entries pending.
