# Commercial interfaces and access

This Phase 0 design defines acceptance conditions for current and future work. See the [implemented phase 1 role matrix](foundation.md) for available actions. The proposed roles and operations below do not exist in Frigate. The source references describe commit `b0c13d07b`.

## Application boundaries

Keep the NVR usable without any commercial process, network request, database, login, or menu entry. Serve the staff application and its API together on a private commercial host. A local deployment must support named staff accounts and authentication without Internet access. Use a distinct hostname for each trust boundary. Ports alone do not isolate cookies. Each application owns its sessions, signing material, cookies, redirects, and browser storage.

A local customer portal can serve customers on a segregated network. A remote portal requires an explicitly enabled public service with only customer operations. For a hybrid deployment, publish a minimal customer projection through an authenticated outbound synchronization channel. Display the last confirmed update and route changes to the authoritative service. When that service is unavailable, withhold final confirmation. Never route public traffic to Frigate, the staff API, or a general-purpose private proxy.

Start with responsive web pages. Consider an installable PWA only after demonstrating a workflow that benefits from it and testing logout, revocation, and update behavior on shared devices. Do not cache customer records, balances, or authenticated API responses in a service worker.

## Source review and reuse decisions

| Existing implementation | Contract and decision |
| --- | --- |
| [App.tsx](../../web/src/App.tsx#L24), [useNavigation](../../web/src/hooks/use-navigation.ts#L23), [Sidebar](../../web/src/components/navigation/Sidebar.tsx#L17) | Match lazy routes and capability-filtered desktop and mobile navigation. Keep setup and safe mode independent. A future optional link may open a fixed commercial landing page without forwarding credentials or context. |
| [ProtectedRoute](../../web/src/components/auth/ProtectedRoute.tsx#L48), [ApiProvider](../../web/src/api/index.tsx#L12) | The route permits unauthenticated mode. The provider sets Axios defaults and wraps children in the NVR WebSocket provider. Use a dedicated HTTP client, authentication state, cache, and routing tree for each commercial application. |
| [Button](../../web/src/components/ui/button.tsx), [Form](../../web/src/components/ui/form.tsx), [Dialog](../../web/src/components/ui/dialog.tsx), [Table](../../web/src/components/ui/table.tsx), [Pagination](../../web/src/components/ui/pagination.tsx) | Favor existing presentation primitives where their dependency closure is portable. Preserve Radix focus behavior, Tailwind tokens, `cn()`, field errors, and accessible labels. Check imports before sharing a component across builds. |
| [CameraLineGraph](../../web/src/components/graph/LineGraph.tsx#L25), [useApiFilter](../../web/src/hooks/use-api-filter.ts#L5) | The chart reads NVR configuration. The filter writes URL parameters. Adapt chart presentation to server aggregates with explicit units and a table equivalent. Allow only nonsensitive filters in URLs. Review chart licensing before commercial distribution. |
| [Theme provider](../../web/src/context/theme-provider.tsx), [i18n](../../web/src/utils/i18n.ts) | Match light, dark, system, and high-contrast behavior. Use strict React TypeScript, react-i18next namespaces, English fallback, and Uruguayan Spanish. Format dates in the selected branch time zone and amounts in the transaction currency. |
| [FastAPI factory](../../frigate/api/fastapi_app.py#L96), [auth](../../frigate/api/auth.py#L54), [operator](../../frigate/api/security_alerts.py#L20) | NVR middleware opens the Frigate database. Internal requests can carry anonymous admin identity. Security alerts require named administrators. Keep these contracts unchanged. A camera grant or Frigate admin role conveys no commercial permission. |
| [Outbound classification](../../frigate/comms/ws.py#L297), [recipient filtering](../../frigate/comms/ws.py#L393) | The NVR resolves camera and zone prefixes and drops unrecognized topics. Keep commercial data off that channel. Start with bounded incremental requests. Add dedicated streaming only for measured latency needs, with authorization at subscription and delivery, bounded queues, and reconnect recovery. |

## Proposed permission matrix

Each row grants only the actions listed within its scope. All other actions are denied. Roles are independent. An owner who also works a register needs a cashier assignment. An employee record alone cannot authenticate. NVR access always requires a separate Frigate session and authorization.

| Persona | Scope | Permitted operations | Examples of denied operations |
| --- | --- | --- | --- |
| Owner | One organization | Manage branches and delegated grants, review consolidated aggregates and access audit | Read biometric data, bypass a redemption check, grant access to another organization |
| Commercial administrator | Assigned organization and programs | Configure loyalty rules, rewards, integrations and campaigns, manage scoped staff below own authority | Transfer ownership, grant own privileges, modify posted ledger entries |
| Branch manager | Assigned branches | Review branch reports, reconcile registers, approve another operator's documented reversal, manage team goals | Approve own reversal, access another branch's roster |
| Cashier | Assigned branch and open register | Enroll a consenting customer, look up a presented credential, record a purchase, confirm a permitted redemption, request reversal | Browse the customer directory, export records, approve reversals, view recordings |
| Security operator | Frigate camera grants only | Use existing NVR functions within Frigate permissions | Access customer profiles, sales, or staff incentives |
| Employee | Own employment record | View assigned goals, credited results, and personal incentive history | Edit credited results, view peers' private details |
| Customer | Own account and enrolled programs | Register, present QR, inspect benefits, coupons, points and approved history, manage preferences and consent, request closure | Enumerate other accounts, post points, access the staff console or NVR |

Treat bulk exports, privacy case handling, and biometric enrollment as separate permissions, disabled until their workflows are approved. Bind machine identities to one integration, organization, source, and allowed operations. A device credential cannot approve human decisions.

## Enforcement and interaction contract

1. Resolve the authenticated subject, session audience, current grants, and active organization on the server. Validate each requested branch, register, program, and resource against those grants. Reject missing scope, inconsistent parent relationships, and inactive memberships before returning data. Scope list counts, searches, cursors, files, jobs, and downloads as strictly as individual records.
2. Use secure host-only, HTTP-only session cookies over HTTPS, explicit same-site policy, request origin validation and CSRF protection for changes. Rate-limit login, recovery, and credential lookup. Revoke sessions on logout and invalidate stale privileges on grant changes. Never accept browser-supplied identity headers as proof.
3. Partition query keys by session generation, organization, branch, program, and normalized filters. On a scope change clear private views immediately, abort pending reads, close subscriptions, and ignore late responses from prior generations. Recheck authorization before committing sensitive writes and before releasing queued results. Audit actor, scope, operation, outcome, time, and correlation ID without secrets, QR contents, or unnecessary personal details.
4. At checkout, support keyboard entry and a scanner. Use an opaque revocable identifier for lookup. Require separate evidence for privileged redemption. Show the customer reference, amount, currency, reward, and resulting effect before confirmation. Keep the same idempotency key across retries of the same operation. After a timeout reconcile its status before displaying success or issuing another command.
5. Separate initial loading, empty results, incomplete coverage, stale results, denied access, validation errors, and unavailable services. Preserve focus and announce status changes. For Insights, show the reporting interval, source freshness, and coverage gaps. Never turn a missing interval into zero traffic.

## Verification required before release

- Exercise every matrix row through the API with an allowed operation and a denied operation. Repeat with missing identity, disabled membership, forged scope, colliding local IDs across organizations, and a valid account from a different branch. Assert no foreign data, counts, file access, or business side effects.
- Test direct URLs, hidden controls, cached results after user changes, late responses after branch switching, revocation during export, and portal credentials against staff routes. Verify that a cashier and a customer can complete their workflows with NVR access blocked.
- Simulate repeated scans, concurrent submissions, lost acknowledgments, offline branch operation, and recovery. Verify one durable effect per command and an auditable decision for each privileged action.
- Run desktop, tablet, and mobile Playwright flows in both languages and themes. Check keyboard-only operation, dialog focus restoration, screen reader labels, zoom, contrast, and a scanner that sends Enter. Run type checks, ESLint, Prettier, and translation extraction checks.
- Measure route bundle sizes, render time, interaction latency, request counts, and retained memory on target hardware with representative histories. Enforce bounded pages and selective invalidation. Profile before adding virtualization or memoization. Compare against phase budgets and record the dataset and device.
- Repeat NVR login, camera access, live view, recordings, and alert operations with commerce absent, stopped, and overloaded. Retain regression coverage from [camera access](../../frigate/test/http_api/test_http_camera_access.py), [internal auth](../../frigate/test/http_api/test_http_auth_internal_port.py), [outbound filtering](../../frigate/test/test_ws_outbound_filter.py), and [send queues](../../frigate/test/test_ws_send_queue.py).
