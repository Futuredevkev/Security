# Local implementation sequence

## 01 Mobile orders

Parent 087b8671e356650924a895e11892dad20c4a80ef includes the sensor console.
No change to the security question -> authorized tools -> response or classifier
example -> evaluation -> rollback paths. No new model, process or dependency.

| Requirement | Existing authority and extension | Evidence to collect | Rollback |
| --- | --- | --- | --- |
| Branch seller | Staff session and CSRF, restrict a branch account before dispatch | denied overview and foreign branch | deactivate account |
| Independent switches | Owner, immutable organization > business > branch > register restrictions | denial and stale prices | publish off |
| Handoff | Seller draft -> sent -> leased by one open shift -> returned or released to queue -> sold only by lease holder | concurrent claims, stale revisions, timeout, QR | cancel before posting |
| Recovery | Purchase -> journal + payments + loyalty + order link + merit in one SQLite writer | lost reply, receipt lookup, forced rollback | independent return request and approval |
| Merit | Receipt -> versioned proposal -> participant response -> independent correction | split rounding, pending POS, dispute | append correction |
| Scale | Two simultaneous operators with 100, 1000 and 10000 profiles | target p95 under 250 ms and p99 under 1 s | disable orders |

Seller edits return to draft and revoke codes. Unsold orders expire after a day.
Transfer releases the lease to the branch queue. A five minute abandoned lease
can be reclaimed. Version conflicts require refresh. Restore invalidates open
orders and freezes sales pending independent reconciliation.
