# Rehearsal and real use

Every feature starts in rehearsal. The **Rehearsal and real use** page of the
staff app shows, for each feature that is turned on, what it still needs before
you use it with real customers and staff. The owner and administrators see it.

A feature is ready when all its conditions are met. There are two kinds:

- **Checked by the app.** For example, whether a channel was declared as tested
  with its real provider, or whether automatic sending is on.
- **Reviews done by a person outside the app.** Legal, privacy, labor, fiscal and
  key custody. Only the owner records them, with a note that says who did the
  review and where the result is. The app keeps the user and the date.

The page does not turn anything on or off, and it cannot tell whether a review
is correct. It keeps the decision and who made it. Withdrawing a review returns
the feature to rehearsal on the page. The audit log keeps both entries.

| Feature | Reviews to record | Checked by the app |
| --- | --- | --- |
| Sales and register | Fiscal | None |
| Customer records, customer portal | Legal, privacy notice | None |
| Private customer profiles | Legal, privacy notice, key custody | None |
| Campaigns and prizes | Legal | None |
| Shift goals, staff incentives | Labor | None |
| Prize notices, each channel | Legal | Provider tested and live, sending on, rehearsal recipients off |
| Staff chat on Telegram | None | Provider tested and live |
| Point of sale imports | None | Never ready. Only the local simulation exists |
| Voluntary assistance exercise | None | Never ready. It only works with made-up data |

While the labor review is missing, the goals and incentives screens remind staff
to use made-up data only.

The API is `POST /api/v1/readiness` with the actions `list`, `approve` and
`withdraw`. Revision 023 adds the `readiness_review` table. The rules are in
`commercial/readiness_rules.py`.
