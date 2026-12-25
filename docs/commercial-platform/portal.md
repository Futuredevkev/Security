# Customer portal

The optional portal is a responsive, bilingual web application. It runs on the commercial host with a separate HTTPS hostname, FastAPI app, cookie, session keys, routes and production bundle. Customers can join a program or use the counter without an NVR account. The portal requires connectivity to the local host. There is no cloud dependency, background sync, offline redemption or service worker.

## Local deployment boundary

1. Complete the [foundation](foundation.md), [customer](customers.md) and [privacy](privacy.md) checks. Use disposable synthetic records until the notices, consent process, communications, retention and security have been reviewed for the site.
2. Use the commercial staff release to migrate the database before serving either interface. The portal opens an existing database and refuses unexpected versions. The portal process can read the commercial database. Its isolation is at the application and network layers. Do not expose this process or database to the public Internet.
3. Build from `commercial/web` with the locked dependencies and `npm run build`. The portal alone can be rebuilt with `npx --no-install vite build --config portal.config.ts`. Serve only `portal/dist` from the portal origin. The staff build stays in `dist`.
4. Set `customers` and `sales` to true, with a dedicated `portal_origin` such as `https://club.example.test`. The staff hostname must differ even when the ports differ. Use a private portal configuration with the same database path, origins and feature flags, its own high-entropy secret, and no setup token or broker credentials. Restart staff with the matching origin to enable invitations.
5. Run `python -m commercial.portal /private/portal.json --port 8766` only on the commercial machine under a dedicated account with restricted file access. The CLI binds one loopback worker with at most 16 concurrent connections. Terminate HTTPS at a dedicated gateway that preserves Host and Origin. Permit access only from the segregated customer network. Block the staff and NVR interfaces, including by IP. Reject oversized bodies, chunked writes, slow clients and excessive requests at the gateway. Disable body, cookie, query, header and response capture. Use trusted certificates and monitor free disk space and clock accuracy.

There is no shared customer session between organizations, branches or browsers. One login at a time is valid for a registration. Sessions last at most 30 minutes and use Secure, HttpOnly, SameSite Strict cookies. A second strictly technical cookie, `__Host-customer-device`, lasts 180 days. It only keeps a browser that already signed in outside the anonymous sign-in limit. It opens no session and holds no name, number or account identifier. The server checks the current customer, session, origin and CSRF proof. The customer number is an identifier, not a password. Passwords use the staff Argon2id parameters with a separate rate budget and at most two concurrent hashes. The browser never persists balances or credentials in application storage. Use a private device and sign out after use.

## At the counter

- For a new customer, issue a private invitation. The customer selects new registration, enters the single-use code, saves the randomly generated portal number and chooses a password. The customer gives affirmative registration consent and independently chooses visit tracking. Invitations expire in ten minutes, with at most 100 unexpired invitations per branch.
- For an existing customer or lost access, a manager must first independently verify the correct registration. Avoid relying on an alias, card or screenshot alone. Activation disables previous portal credentials, sessions and outstanding proofs immediately. The customer chooses link or recover and sets a new portal number and password using the ten-minute code. Activation never merges profiles. An unused recovery code must be replaced if lost.
- Show the two-minute presentation QR to staff for lookup. This identifies a branch registration only. It cannot spend points or sign in. The printed membership card remains separate. Issuing a new digital QR replaces the previous digital presentation.
- Review the published program, then explicitly join if desired. Visits, purchase history, segmentation and birthday month are independent choices. The month is optional and can be removed by selecting the option to stop sharing it. There is no birth year, day, phone number or email requirement. For a shared program, the balance and tier may span linked branches. The movement and purchase lists show this branch only.
- For redemption, review the reward, point cost or pending coupon and the open register. Confirm with the portal password and show the authorization code only to the selected cashier. A digital proof expires after two minutes and is bound to the customer, register, open shift, program version and exact reward and cost, or coupon ID with zero additional cost. Replacing a digital authorization invalidates the earlier one. Revoking digital codes clears presentation and approval together.
- A customer without a phone can request an independently verified, one-time printed approval from a manager. This bearer code works for one eligible checkout action for that customer at this branch for 24 hours. It has no specific register or reward binding. Secure the handoff, review the exact action with the customer, and destroy the slip after use. Reissue to invalidate a lost slip. Neither a regular membership card nor a portal invitation is a printed approval.
- The cashier must still verify the customer and confirm the transaction. The portal does not reserve inventory, create a sale or spend points. The counter atomically consumes the authorization with the final transaction. An unsuccessful transaction rolls back consumption. After a timeout use the original staff operation key and check recorded status before requesting another approval. For a lost registration response try signing in with the saved number before seeking recovery. Refresh after any uncertain preference or enrollment response.

## API and data lifecycle

Only the following routes are served under `/api/v1`. POST requests require matching Origin and a bounded JSON body of at most 4096 bytes. Account and logout also require the customer cookie and `X-CSRF-Token`. The portal accepts no customer, organization or branch selector.

| Route | Contract |
| --- | --- |
| POST register | Exchange an invitation plus profile and visits decision, or an activation code without profile. Both require number, password and affirmative consent. |
| POST login | Verify the 16-character hexadecimal portal number and password. Issue a new browser session and CSRF proof. |
| GET session | Return the current session proof for a same-origin browser. |
| POST account | Use `view`, `join`, `preferences`, `present`, `authorize`, `cancel`, `close` or `logout`. Spending approval and closure require a fresh password and confirmation. |
| POST logout | Invalidate the current session and digital proofs. This path remains available under the configured free-space threshold if storage still accepts writes. |

Views include the active program only. History uses seek pagination, up to 50 member-local movements, 25 purchases by opaque ID and 25 open registers per page. The portal shows the nearest 50 pending coupon expirations. Reads may settle due point expirations in a short write transaction. The API omits internal errors, staff IDs, branch inventory counts and unrelated profiles. Authentication failures use 401, forbidden operations 403, conflicts 409, invalid inputs 422, rate limits 429 and storage failures 503.

A closure request immediately revokes credentials, disables visit tracking, removes the optional birthday month and suspends commercial activity for that registration. Managers review outstanding obligations in the branch queue before final closure. A closure request does not erase financial evidence. The owner should include the branch-scoped portal rights timeline alongside the registry and membership export. Erasure cascades to portal credentials, requests and the consent timeline. Existing copies, exports and residual storage require separate controls.

Stop the portal worker and disable its gateway to suspend access. Remove `portal_origin` from staff settings and restart staff. Already issued short-lived proofs may survive a process shutdown until expiry. For an incident, suspend redemption and reconcile outstanding authorizations before reopening. A restore invalidates portal accounts, sessions, invitations and proofs. Follow the staff recovery procedure, reconcile any later closures or withdrawals against an independent protected record and verify identities again. Preserve the updated database separately during rollback and use only a matching pre-upgrade snapshot with the previous release.

## Verification

From the repository root run `python -m unittest commercial.tests.test_portal`. From `commercial/web` build both interfaces, set `COMMERCIAL_PYTHON` to the absolute commercial interpreter path and run `npm run e2e -- e2e/portal.spec.ts`. The tests use isolated ASGI clients, intercepted requests and synthetic records. They do not validate real gateway configuration, physical code handoff, scanner behavior or customer comprehension.

## Home screen and push notices

The portal has a web app manifest, so a customer can add it to the home screen.
On iPhone and iPad, push notices only work from that icon, and the notice
settings explain how to add it. The customer signs in again there, because the
icon does not share the session of the browser. This was not tested on a
physical iPhone.

The notice settings only offer channels that can reach the customer, and list
what the others still need. A permission given before stays visible, so the
customer can always withdraw it. The screen asks for the password once and
forgets it after 5 minutes, or when the customer leaves the screen.
