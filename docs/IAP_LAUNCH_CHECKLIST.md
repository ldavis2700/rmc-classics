# Streak Freeze Revenue Launch Checklist

This checklist defines evidence required before activating the **Streak Freeze 5-Pack**. It does not authorize purchases, refunds, provider configuration, paid plans, build/upload, financial changes or submission. Never commit live credentials to GitHub.

## Historical integrated evidence — December 16, 2026

Source reviewed: `43d4eaf741ae8c7f98349fb9aa055f46e91bfbc0` on draft PR #59. [Application validation](https://github.com/ldavis2700/rmc-classics/actions/runs/49785200799), [iOS readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/49785200811) and [Android readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/49785200767) passed. These checks do not establish a deployed backend, signed-device purchase, provider delivery or revenue.

The retained [diagnostics artifact](https://github.com/ldavis2700/rmc-classics/actions/runs/49785200799/artifacts/16993599025) was independently downloaded and its ZIP SHA-256 verified as `62312d6d7eba079bc7c3f3ec9794dda30015c393fc5a7de778299a890eae84bb`. Its persistence JUnit records 1,467 tests with zero failures, errors or skips. Of these, 92 cases have names beginning `test_iap_`: 75 in the synthetic HTTP suite and 17 in the disposable-Mongo HTTP suite. They cover purchase identity, malformed input/history, provider-unavailability handling, deletion boundaries and audit recovery. Provider responses are fixtures; these are not Apple/RevenueCat sandbox acceptance. The separate two-case recovery browser report also passed, but it is not an IAP purchase test. Retained artifacts expire; preserve this redacted receipt rather than infer future accessibility.

### Implemented versus outstanding

| Area | Exact-source / test evidence | Remaining paid-activation gate |
| --- | --- | --- |
| Purchase grant identity | Sync and purchase webhooks both fetch authoritative RevenueCat non-subscription history and use its purchase IDs. Webhooks require a store transaction ID but do not substitute it or the event ID for the purchase claim. | Verify the app-specific provider association and sandbox transaction on the intended signed candidate. |
| Verification failure | Missing/malformed provider history is rejected before credit; retry/replay and deletion-boundary cases pass in isolated tests. | Prove provider delivery and same-account remaining balance after reinstall without production purchases or failure injection. |
| Refunds | The webhook grants only for `INITIAL_PURCHASE` and `NON_RENEWING_PURCHASE` of `rmc.freeze.pack5`. Other events are recorded without balance adjustment. The event record still omits transaction ID, environment and cancellation reason. | Explicitly approve unspent/partially spent/fully spent balance policy, then implement and verify refund, replay and out-of-order handling. No policy is selected by this checklist. |
| Settlement | The [existing payout ledger](REVENUE_OWNERSHIP.md) separates sales, pending balances, settled payouts and matching bank deposits. None is established by these tests. | Authenticated legal-payee, agreement, tax/banking, fee/cadence and actual receipt reconciliation evidence. Never attribute another app's processor balance to RMC. |

The refund finding is a source-level release/reconciliation gap, not evidence of a live customer incident. Paid activation remains blocked pending the approved policy and the provider, deployment, signing and payout gates below. No provider configuration or financial action was performed in this review.

Use the existing private `/agent_notes/rmc-streak-freeze-acceptance.md` handoff if accessible; it was not found at the same relative path in this candidate repository. Do not assume its tests were performed or copy private records into this repository.

## 1. App Store Connect

- Create or verify a **Consumable** in-app purchase for the RMC Classics app.
- Product ID must be exactly `rmc.freeze.pack5`.
- Customer benefit: five streak freezes.
- Confirm the United States storefront price is **$0.99** and review Apple's localized prices.
- Add the required review screenshot and description.
- Read Paid Apps agreement, Tax/Banking status and Small Business Program enrollment/effective date together. Record verified status only; do not accept terms, apply, edit billing or assume eligibility.
- Verify app-specific submission history: Apple requires a new app version when submitting an IAP/subscription type for the first time. Confirm whether this is RMC's first consumable and record the intended version association; submission remains separately authorized.
- Distinguish sandbox availability from approval for sale. Do not advertise availability or revenue based on a sandbox transaction.

## 2. RevenueCat

Inspect existing app-specific configuration read-only first. Changes below describe required setup, not permission to alter it. Verify Apple's server-notification configuration and the RevenueCat In-App Purchase Key association without opening, exporting or logging keys. Record app/environment matching and configuration presence, not secret values.

- Connect the exact RMC Classics App Store app and bundle identifier.
- Import `rmc.freeze.pack5` as a consumable product.
- Use the stable authenticated RMC user ID as RevenueCat's App User ID.
- Copy the **public iOS SDK key** into the iOS frontend build environment:
  - `REACT_APP_REVENUECAT_IOS_KEY`
- Copy the **secret RevenueCat API key** into the backend runtime only:
  - `REVENUECAT_SECRET_KEY`
- Create a long random webhook authorization token in the backend runtime:
  - `REVENUECAT_WEBHOOK_TOKEN`
- Configure the RevenueCat webhook URL:
  - `https://<BACKEND_ORIGIN>/api/iap/webhook`
- Configure the webhook authorization header to be:
  - `Authorization: Bearer <REVENUECAT_WEBHOOK_TOKEN>`

The public iOS SDK key is intended for the app build. The RevenueCat secret key and webhook token are server-only and must never use a `REACT_APP_` name.

## 3. Build and deployment

Follow [the signed release gate](TESTFLIGHT_RELEASE_GATE.md); production binding, database preservation, compatible frontend/backend and rollback evidence come first. The founding-pilot preview is not main-game evidence.

- Privately compare RMC's numeric Apple ID in App Store Connect with the effective `APP_STORE_APPLE_ID` in the exact Codemagic workflow/environment. A valid number, matching variable name or signing profile is insufficient. Record match/mismatch without credentials; resolve mismatches before any authorized build.
- If the approved signed candidate is intended for later App Review, use normal App Store Connect distribution and its internal tester group. Do not use the Xcode **TestFlight Internal Only** upload type, which cannot later be submitted for App Review. Do not launch a build/upload merely to check settings.

- Confirm `REACT_APP_BACKEND_URL` points to the production backend origin.
- Rebuild the Capacitor iOS app after adding the public RevenueCat key.
- Deploy the backend after adding both server-only values.
- Confirm the backend can reach `https://api.revenuecat.com/v1`.
- Confirm the production database permits creation of the unique `iap_events.event_id` index.

## 4. Sandbox acceptance test

Use an Apple sandbox tester and a fresh RMC account on the authorized exact signed candidate and verified isolated compatible backend. Never buy/refund in production or inject failures into production. Do not change provider configuration to run this checklist without its action-specific authorization.

1. Open Profile in the iOS app and confirm the Buy button is enabled.
2. Buy one pack and confirm Apple's sheet shows the configured localized price.
3. Confirm the freeze balance increases by exactly five.
4. Tap Restore Purchases and confirm the same transaction is not credited again.
5. Trigger sync twice quickly and confirm the balance still increases only once.
6. Temporarily make RevenueCat verification unavailable after an Apple-confirmed purchase; confirm the app says payment was received and fulfillment is pending.
7. Restore connectivity, tap Restore Purchases, and confirm the paid pack is credited exactly once.
8. Replay the same webhook and confirm it creates no additional credit.
9. Confirm an invalid webhook bearer token receives HTTP 401.
10. Confirm `/api/iap/sync` rejects an unknown product ID with HTTP 400. Separately verify `/api/iap/webhook` records an unknown product with zero credits and no balance change; its current contract is HTTP 200, not HTTP 400.
11. Spend a known number of sandbox freezes, reinstall, sign into the same RMC account and verify the exact remaining server balance. Restore/sync must not reset the spent balance or grant the original five again; another account must not receive these credits.
12. After the balance policy is explicitly approved, exercise a supported sandbox refund and confirm provider refund evidence reaches the app-specific webhook. If the provider cannot supply this safely, mark the provider test blocked; synthetic events alone are not provider acceptance.
13. Verify the approved balance adjustment exactly once. Replay the refund, then replay/sync the original purchase: neither may reverse the refund or grant credits again. Test refund-before-purchase delivery and retry after an interrupted adjustment in an isolated synthetic fixture. Preserve unrelated purchases and users.

Before implementing refund behavior, record the decision for unspent, partially spent and fully spent packs; whether balance may become negative; and treatment of out-of-order delivery. Do not silently choose a financial/balance policy. Provider event delivery and approved policy execution are separate acceptance checks.

### Pending-credit and restore lifecycle acceptance

Source and local regression baseline: `0644114ab7da3c8a20bd90d4d08dc3e1e38cce80`. The existing `tests/test_freeze_pending_view.cjs` has eight passing rendered synthetic cases; the complete six-file rendered stage passed 53 cases locally on December 16 using Node 24.24.0. Hosted Node 20 application run [49895757022](https://github.com/ldavis2700/rmc-classics/actions/runs/49895757022) stopped during MongoDB container initialization before tests ran. Its native readiness passes do not replace application or device acceptance.

Run these cases only within the authorized isolated sandbox scope above. Delayed or rejected responses must use isolated fixtures; never interfere with production or another player's account. Each row remains **device/provider unverified** until recorded against the intended signed candidate and compatible backend.

| Case | Required observation |
| --- | --- |
| Store-confirmed purchase, credit synchronization pending | Show payment-received guidance and Restore Purchases instructions. Record the authoritative balance; do not infer five credits from the message. No automatic second purchase. |
| Restore rejected or balance refresh fails | Pending guidance stays visible in the mounted purchasing-account view. Restore can be retried; recovery must not require buying another pack. |
| Restore and balance refresh both succeed | Clear the mounted pending notice. Verify the actual remaining server balance and no second credit for the original transaction, including a successful response with zero newly credited freezes. |
| Switch A → B while restore is pending | Account B must not display A's pending notice or receive A's stale success message. A's late provider result must not initiate a balance refresh for B. |
| Switch A → B → A before the old restore/refresh finishes | Returning to the same account ID does not revive the old operation. Its completion cannot clear A's retained notice or show success; a fresh current-account restore can recover. |
| Leave Profile and reopen while a restore/refresh is pending | The old component's completion must not alter the newly mounted shop or show stale success. Do not create another paid transaction merely to set up this case; use synthetic pending-state fixtures for that assertion. |
| Relaunch or reinstall after pending credit | The notice is currently component memory, not a persistent transaction journal: it may disappear on unmount/relaunch. Its absence is not proof of delivery. Sign into the purchasing account, use Restore Purchases and compare the exact remaining server balance without repurchasing. |
| Duplicate taps and retry | During an active request, prevent duplicate purchase/restore dispatch. After failure or stale completion, current-account recovery remains available. Verify duplicate/replay credit separately through the backend tests above. |

The rendered suite covers the first six rows with mocked purchase, restore and refresh responses; its remount case creates a synthetic pending state in the new component. It does not establish SDK transaction recovery, persistent notices, provider delivery, real receipts or reinstall behavior. Existing store lifecycle tests separately cover duplicate dispatch. Keep the reinstall/server-balance and provider gates open.

Record each authorized device case with candidate SHA, signed build identifier, backend release/environment, device/OS, case name, timestamp, pass/fail/blocked, expected versus observed balance delta, and a redacted evidence reference. Keep full transaction IDs, customer identifiers and receipts in the approved private provider context. A blocked or unperformed row stays unverified; analytics and a success toast are not financial evidence.

### Uncertain store responses and cross-screen requests — December 19, 2026

Code baseline: `4740ec8f3e869464cc1956a2a51c35c47ef77f57`; [application acceptance](https://github.com/ldavis2700/rmc-classics/actions/runs/50580764903/job/156073191029), [iOS readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/50580764905) and [Android readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/50580764913) passed. This supersedes the older pending hosted-validation note above for the current code, not its unperformed device/provider requirements. The actual-module IAP suite has 30 passing checks (23 top-level tests plus seven subtests) locally; store/network boundaries are synthetic. Documentation-only descendants must cite this code baseline without relabeling its results.

Use the already-authorized isolated signed-device/sandbox scope. Android cases additionally require the existing Play test-track, tester and app-specific provider gates; this checklist does not authorize a purchase or new distribution.

| Case | Required observation; device/provider status remains unverified |
| --- | --- |
| Store request rejects without an explicit cancellation flag | Treat payment status as unknown. Show balance/Restore Purchases guidance, never claim either a confirmed charge or a definite non-charge, and dispatch no automatic second purchase. Check private provider transaction evidence before any further purchase. |
| Switch accounts or log out while that store request is pending, then receive an error | Do not synchronize through the replacement account. Recovery guidance must identify the purchasing account and reconciliation before retry. The mounted UI may discard a stale result; it must not display that result in the replacement account or imply non-charge. |
| One store request is unresolved; another screen, remount or account switch attempts purchase/restore | Reject the overlapping operation instead of queuing it or opening a second store sheet. Test purchase→purchase, purchase→restore, restore→purchase and restore→restore with isolated delayed-response fixtures. Do not create real duplicate purchases to test dispatch. |
| Request settles or fails | Release the in-process operation lock. A later explicit recovery remains possible; recovery must not automatically initiate a new purchase. An indefinitely unresolved SDK call keeps store operations blocked; normal gameplay remains available. |
| Process restart after an uncertain request | The module lock is not durable transaction storage and does not survive restart. Do not infer failure from an unlocked button or missing notice. Reconcile the purchasing account against provider evidence and the authoritative remaining balance before another purchase. |
| Android consumable configuration | Verify the Android app association/key, exact SKU and non-subscription category, and store-formatted price. Missing/wrong-platform keys must not fall back to iOS. Source mocks prove client selection only; they do not establish a published Play product or successful provider configuration. |

Keep the existing per-case redacted evidence fields above. Mark unsupported failure injection as blocked and retain synthetic coverage separately; never induce failures in production. Neither these checks nor a success toast establishes sales, settlement or a bank deposit.

## 5. Go-live evidence

Before marking this channel live, retain:

- App Store Connect product status screenshot
- successful sandbox receipt timestamp
- RevenueCat customer event showing `rmc.freeze.pack5`
- backend webhook HTTP 200 event
- before/after balance proving exactly five credits
- duplicate webhook/sync test proving no second credit
- same-account remaining balance after reinstall and cross-account isolation
- approved refund policy, sandbox refund delivery, adjustment and replay/out-of-order results
- exact candidate/build/backend identities and redacted app-specific provider configuration evidence
- separate reconciliation of actual production sales, refunds, fees and proceeds when legitimately available; sandbox grants, webhook HTTP 200 and gross dashboard amounts are not settled revenue

Keep full receipts, transaction/customer identifiers and provider payloads private. Public PR/HAE-12 evidence should contain redacted references, environment, timestamps and pass/fail results only.

## 6. Webhook failure recovery and deletion privacy — December 10, 2026

### Verified application evidence

Candidate `16db80fd64749fe0da6e41ed0bfd244320161592` passed [application validation](https://github.com/ldavis2700/rmc-classics/actions/runs/48592505180), [iOS readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/48592505490) and [Android readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/48592505297). These are CI results, not a signed-device or provider acceptance receipt.

The isolated HTTP suite covers pending/deleted accounts during purchase synchronization and event persistence. Eight failure-injection cases cover a failure after the event is persisted, during the account-state read, and during the pseudonym write. The failed request returns 500. Two identical replays repair pending/deleted account references without a second credit, preserve event metadata and unrelated records, and do not recreate a deleted account. The active-account fixture retains exactly five credits. See `test_iap_webhook_replay_repairs_interrupted_audit` in `backend/tests/test_password_boundary_http.py`.

Reproduce locally only with synthetic data and the existing isolated fixture:

```sh
python -m pytest -q backend/tests/test_password_boundary_http.py -k 'iap_' --disable-warnings --tb=short
python -m pytest -q backend/tests/test_iap_idempotency_unit.py
```

The December 10 focused result was 16 HTTP cases plus 2 credit-unit cases passing. This does not prove restart recovery, real MongoDB failure behavior, provider delivery or recovery without another request.

### Read-only provider verification before any replay

[RevenueCat's webhook documentation](https://www.revenuecat.com/docs/integrations/webhooks), checked December 10, says non-200 responses trigger up to five retries, roughly 2.5/5/10/20/40 minutes apart with jitter, then stop. Requests time out after 60 seconds. Dashboard Retry immediately sends the event again. Sandbox status belongs to the transaction; one customer can have both sandbox and production transactions. These documented behaviors are not evidence of RMC's configured service or deliveries.

1. Match the RMC project, app, bundle/product, endpoint and environment filter to the authorized candidate/backend. Confirm existing webhook access/plan eligibility read-only; do not buy or change a plan.
2. Inspect delivery status, attempt timestamps, HTTP status and response duration privately. Verify authorization/configuration presence without exposing headers, keys, customer identifiers or payloads.
3. Confirm the affected event is SANDBOX and its target is the verified isolated backend before considering the separately authorized sandbox replay. A test customer name alone is insufficient. Do not replay a production event or change its payload/environment.
4. Record redacted pass/fail evidence in HAE-12: candidate/backend, environment, attempt times/statuses, balance delta, event uniqueness, pseudonymization result and unrelated-record checks. Keep identifiers and receipts in the approved private provider context.

### Recovery acceptance and stop conditions

In the authorized isolated test only, inject one storage failure and confirm a non-200 response is visible in provider delivery history. Remove the failure, observe an automatic retry or use the existing dashboard Retry only within approved sandbox scope, then verify exactly one credit for an active account and no new credits for pending/deleted accounts. Confirm retained audit references are pseudonymous after deletion, metadata is preserved and replay does not recreate the account. A dashboard TEST event alone does not establish consumable purchase fulfillment.

Do not acknowledge 200 before durable processing unless a separately reviewed durable queue provides equivalent recovery. The current handler performs work before acknowledgment. Do not add a new queue, service or schedule merely to complete this checklist.

**Open paid-activation gate:** retries may exhaust while an original identifier remains between persistence and reconciliation. No durable sweeper, bounded erasure deadline or provider failure-alert coverage has been verified. If delivery stops, retain the redacted blocker and keep paid activation gated; do not silently mark cleanup complete, manually edit balances/database records, or issue a production replay. Resolve the recovery design and prove it in isolation before any authorized rollout. This guide authorizes no production mutation.

## 7. Environment isolation — observed December 10, 2026

**Paid activation remains gated.** Six isolated probes of candidate `3e83a464542ab31932e550a8aab7afa7fea5118f` produced the following results. Each used a fresh synthetic account and transaction; no provider network calls, real purchases or production databases were used.

| Route | Supplied marker | First status / balance | Replay status / balance |
| --- | --- | --- | --- |
| webhook | `environment: SANDBOX` | 200 / 5 | 200 / 5 |
| webhook | `environment: PRODUCTION` | 200 / 5 | 200 / 5 |
| webhook | absent | 200 / 5 | 200 / 5 |
| sync | `is_sandbox: true` | 200 / 5 | 200 / 5 |
| sync | `is_sandbox: false` | 200 / 5 | 200 / 5 |
| sync | absent | 200 / 5 | 200 / 5 |

These results demonstrate lack of application-level filtering, not a live cross-environment incident. The source does not inspect these markers. Duplicate transaction protection works for the tested requests; it does not establish environment isolation. No deployment environment was inferred from a domain, account name or test customer.

The reusable manual diagnostic is `scripts/probe_iap_environment.py`. From the repository root, using the installed backend test dependencies, run:

```sh
python -m pytest -q -s scripts/probe_iap_environment.py
```

It imports the existing isolated fixture, disables local dotenv loading through that fixture, replaces the MongoDB client with synthetic in-memory storage and mocks the subscriber response. Output includes only route, supplied marker, HTTP status and balance. A pytest pass means the probe completed, not that a release gate passed. It is not added to default CI collection; do not convert observed unsafe behavior into an acceptance invariant.

RevenueCat documents transaction-level environments and mixed sandbox/production history for a customer in [webhooks](https://www.revenuecat.com/docs/integrations/webhooks); the [REST v1 customer model](https://www.revenuecat.com/docs/api-v1/customer-info-model) includes `is_sandbox` on non-subscription entries. Documentation is not authenticated evidence of RMC's configuration.

Before implementing or deploying environment enforcement, resolve the exact mapping of approved backend, database, webhook filter, app/bundle and signed candidate. Stage one policy across webhook AND subscriber sync; filtering just webhook leaves sync able to grant the other environment. Missing/invalid markers and missing runtime configuration must not silently select production. Test mixed histories, disallowed transactions not being claimed, correct matching grants, cross-route replay, pending/deleted accounts and rollback compatibility in isolation. Any runtime/provider configuration or migration remains separately gated. Do not switch a database from sandbox to production or relabel existing balances to complete this check.

### Prepared component; not active in routes

`backend/iap_environment.py` now provides strict webhook/runtime enum normalization, boolean-only subscriber normalization, a fail-closed environment comparison and an ordered, deduplicated transaction selector for mixed subscriber histories. It reads no configuration, makes no provider calls and claims no transactions. Missing/invalid runtime or markers cannot authorize a transaction. This component is **not imported by the API routes**; the observed route gap above remains open.

Run `python -m pytest -q backend/tests/test_iap_environment_unit.py backend/tests/test_iap_idempotency_unit.py`. The component's 36 cases cover both environments, cross-environment rejection, invalid/missing inputs, boolean lookalikes, malformed/mixed histories, nonmutation, repeat selection and rejected entries not reserving IDs. The existing two credit tests cover atomic duplicate/concurrent fulfillment. The focused suite passed 38 cases locally on December 10; provider and signed-device acceptance remain unverified. New component tests are included in the existing PR-validation workflow.

Next integration requires the verified runtime mapping described above and both routes in one reviewed change, including grant/no-claim behavior, mixed histories, cross-route replay, pending/deleted accounts and rollback tests. No runtime/provider configuration is enabled by adding this module. Existing refund, recovery, signing and data-preservation gates remain in force.

## 8. Subscriber history validation — December 10, 2026

The sync route validates the full consumed non-subscription history before claiming any transaction. The history map must be an object, the freeze-pack history must be a list, and every consumed entry must be an object with a nonblank string ID. IDs remain opaque; numbers, booleans and containers are never converted into transaction IDs. Absent/null maps or product histories remain compatible empty histories. Unknown product data and extra entry fields are not consumed.

Malformed history returns the existing generic HTTP 503 verification-unavailable response, with no transaction claims or balance changes. A later corrected provider response may fulfill the purchase; retries still rely on the atomic credit helper. This prevents malformed data from being reported as successful fulfillment or converted into creditable IDs. It does not add a provider retry loop, change refund policy or activate the staged environment filter.

Seventeen isolated malformed-history cases failed before this fix. After it, all 17 verify database nonmutation, recovery to one five-credit grant and duplicate replay with zero additional credit. Six compatibility cases cover empty/missing/null histories and unrelated product data. The focused HTTP suite passes 56 cases; environment-policy and atomic-credit unit suites pass 38 more (94 total). These synthetic tests do not prove RevenueCat's live configuration, provider acceptance or signed-device behavior.

Reproduce with the existing isolated fixture:

```sh
python -m pytest -q backend/tests/test_password_boundary_http.py -k iap_ --disable-warnings --tb=short
python -m pytest -q backend/tests/test_iap_environment_unit.py backend/tests/test_iap_idempotency_unit.py
```

## 9. Purchase log minimization — December 10, 2026

Successful grants log only credited quantities and transaction counts, without the account ID. HTTPX logging is set to WARNING at application initialization because its INFO request lines contain the subscriber ID in the provider URL. Application warnings retain sanitized lookup failure categories and HTTP status without request URLs, response bodies, credentials or exception text. This changes process-wide HTTPX verbosity; operators must not re-enable request/debug logging with real subscriber data without reviewing redaction.

Six isolated runtime checks exercise sync/webhook grants and replay, plus real HTTPX request construction through MockTransport for provider success, non-200 status, invalid JSON and transport failure. Five failed before the fix; all six pass afterward. The full focused HTTP set passes 62 cases, with another 38 policy/credit unit cases passing. No network calls or real records were used.

Run `python -m pytest -q backend/tests/test_password_boundary_http.py -k 'iap_ or revenuecat_lookup_logs' --disable-warnings --tb=short`.

This minimizes future logs from the tested application paths only. It does not establish historical log erasure, proxy/provider logging policy, deployed configuration, retention deadlines or closure of issue #60. Verify those through the existing authorized provider pass; do not delete operational records or change provider retention without applicable authorization.

## 10. Weekly freeze refill retention — December 10, 2026

Game submission previously assigned a balance of one when the refill timestamp was missing, invalid or at least seven days old. Three isolated regressions demonstrated an existing five-credit balance dropping to one. The refill now uses a minimum of one while preserving larger unused balances; it does not stack an extra free credit onto an existing balance.

Twelve route tests cover zero/five balances with missing, expired, invalid and recent refill dates, repeat submissions, preserved purchase-deduplication IDs, and consuming exactly one credit when protecting a missed-day streak. The focused purchase/score suite passes 74 cases locally. No purchase or production account was used. These checks establish sequential refill retention, not concurrent purchase/score safety or provider settlement.

The subsequent guarded-write change below addresses tested interleaved purchase/score writes. Sequential refill retention alone does not close concurrency, refund, provider or signed-device gates.

## 11. Guarded score writes preserve concurrent credits — December 10, 2026

Score submission now compares its scoring inputs in the same atomic account update that saves progress. The guard includes stats, totals, XP, daily state, streak, freeze balance and refill dates, with an explicit missing-field condition for legacy accounts. Values are copied before calculation mutates local stats. A purchase or another score that changes these fields causes the stale write to fail without altering progress.

The route rereads the account and recalculates, allowing at most three write attempts. Missing/pending-deletion accounts return401. Continued contention returns409 with a retry message, without this request's score event or progress mutation. No background worker, new database field or migration is introduced. Purchase deduplication and atomic credit grants remain unchanged.

Six deterministic isolated interleaving cases failed against the previous source and pass with this change: purchase arrivals with/without refill and streak consumption (four cases), overlapping scores with one daily reward/one freeze consumption, and exhausted conflict retries preserving all injected purchase credits without score side effects. The focused score/purchase/deletion suite passes80 cases and policy/credit unit suites pass38 (118 total). Existing deletion races and sequential refill cases remain covered.

The initial tests used the isolated in-memory database fixture. The six cases now also run in the existing disposable MongoDB 7 suite. On code candidate `4078f33635e8af6521f6d55c207efc8027133657`, [application validation 48705848900](https://github.com/ldavis2700/rmc-classics/actions/runs/48705848900) passed all 324 backend cases, including the 70-case real-Mongo module, with no skips reported. This closes the isolated real-database validation gap; it does not establish production load capacity.

The same run passed 15 rendered account-recovery tests and the compiled Go Fish HTTP 503/network/409 acceptance scenario. A score conflict refreshes the account once after outstanding score requests settle, without automatically resending the score. The compiled test verifies one POST per completed round, no XP/challenge/badge award from rejected responses, unchanged stored XP/plays/wins/freeze balance, and safe reset/navigation. At that candidate, HTTP 503/network failures did not trigger that conflict refresh; section 13 records the subsequent client change. These requests use disposable accounts and intercepted failures, not real purchases or production traffic.

The request is not globally idempotent: a network/storage failure after an accepted score write remains a separate recovery concern. Neither database nor browser acceptance establishes signed-device or provider acceptance. Deploy compatible backend writers together; an older writer that lacks the guard can still overwrite a newer balance. Preserve existing synchronized release and rollback gates.

## 12. Accepted score with failed response — isolated diagnostic

Run `python -m pytest -q -s scripts/probe_score_commit_recovery.py` manually with the existing isolated test dependencies. This probe is not part of release acceptance and a passing probe means it completed, not that replay is safe. It never uses live accounts, credentials, provider requests or a real database.

On code candidate `c8a610bf1a5195e5d7548d9ca9d5d282eaca549b`, an injected event-insert failure before storage returned HTTP 500 after one play and five XP were saved, with zero events. An injected failure after event storage returned HTTP 500 with one play, five XP and one event. In both cases, a deliberate identical synthetic replay returned 200 and increased totals to two plays and ten XP. The no-failure control also counted two explicit submissions as two games. These are synthetic observations, not a confirmed production incident.

Repeated authenticated profile reads preserved stored state and revealed committed progress. They cannot prove which logical round committed or repair a missing event. Recovery must not automatically resend the mutation, reverse XP, backfill guessed events or report an uncertain save as definitely rejected. A future request-ID/replay design must bind an identifier to the account and payload, reject mismatched reuse, survive process interruption, preserve deletion/privacy rules and make score/event recovery compatible with the verified production database capabilities. Do not assume transaction support or introduce a production migration before that verification.

The client reconciliation improvement is implemented in section 13. HTTP409 still represents rejected contention; transport/5xx responses remain uncertain even after profile reconciliation. None of this establishes exactly-once scoring or closes the provider, signed-device and rollback gates.

## Launch gate

The channel is ready for customers only when every item above passes. Existing purchase verification does not establish refund handling, provider event delivery, signed-device readiness or proceeds. Every missing item remains unverified; this document does not activate or submit the product.

## Official references

Checked December 7, 2026:

- [Apple: submit an In-App Purchase](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-in-app-purchase/)
- [Apple: internal testers and internal-only build restrictions](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers)
- [RevenueCat: refund detection and app-specific configuration](https://www.revenuecat.com/docs/subscription-guidance/refunds)
- [RevenueCat: event types and cancellation reasons](https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields)


## 13. Uncertain score response recovery (December 10, 2026 Pacific)

`AuthProvider.submitScore` now reconciles `/auth/me` after transport failures or HTTP 5xx responses as well as HTTP 409. Outstanding overlapping scores share one refresh after their batch settles. A refreshed profile reports current totals; it cannot establish whether this specific round committed. Ambiguous failures return `ok: false`, `uncertain: true` and an instruction to check the profile before trying again. They never generate an automatic second score POST, leaderboard submission or success award. Explicit 400/422/429 rejections retain their existing behavior.

Local validation: 27 rendered account-recovery tests and 57 runtime auth/account-action tests passed. Five new rendered assertions failed before the implementation, proving the missing reconciliation/uncertainty behavior. Coverage includes a server-committed-looking profile after a lost response, failed refresh preserving credentials, overlapping failures, account switching, and delayed reconciliation after a newer score batch. Hosted acceptance is now verified for code candidate `c7fd793807599b5b6ccecbe37cd04ac6db3177f5`: [application run 48727764870, job 149789380714](https://github.com/ldavis2700/rmc-classics/actions/runs/48727764870/job/149789380714) passed. At 2026-12-11 06:40:24 UTC, the compiled Go Fish scenario confirmed one score POST and one profile reconciliation per intercepted HTTP503/network/409 failure, retained the legal win/books, emitted no success rewards, preserved stored totals, and reset/navigated safely. All eight required browser stages completed and the acceptance receipt matched the candidate, attempt, scripts and web manifest. The run also passed 324 backend tests and the 27 rendered recovery cases. Disposable browser data was removed; this is isolated CI evidence, not production traffic.

This mitigates stale displayed totals and unsafe automatic retry. It does not fix the server's non-atomic profile/event writes or make repeated submissions idempotent. Next executable action: design a bounded, durable score-attempt idempotency contract with explicit recovery for profile/event partial commits, using isolated fault injection and existing release gates. Verify production database capabilities before selecting a transaction or migration strategy; no automatic replay is authorized by these tests. Do not treat local tests, preview builds or an updated profile as a production release, signed-device validation, provider acceptance, revenue or a confirmed deposit.


Candidate evidence, checked December 10, 2026 at 23:20 Pacific:

| Evidence | Verified scope | Remaining limit |
| --- | --- | --- |
| [Application validation](https://github.com/ldavis2700/rmc-classics/actions/runs/48727764870) | Exact code candidate above; compiled error recovery, real API online Dominoes/Spades, auth/deletion, responsive views and preservation fixtures passed | Browser/isolated database evidence; no signed-device or live-user claim |
| [iOS readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/48727764895) | Completed successfully for the exact candidate | Does not establish a signed build, TestFlight availability or App Review acceptance |
| [Android readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/48727764830) | Completed successfully for the exact candidate | Does not establish Play classification, vitals percentiles or store release |
| Protected founding-pilot preview | Deployment `dpl_pEaMsnhejJb2E13eX8T2S6hVKu9B` READY, target null, SSO enabled | Main-game host, API mapping, production database and rollback remain unverified |

No additional build or artifact audit is needed to re-establish these same candidate facts. Documentation-only descendants must cite this validated code candidate explicitly; do not relabel these run results as a later commit's validation. Resubmission remains blocked on actual synchronized deployment, signed-device/reviewer evidence and the existing provider/security gates. Financial receipts, refunds, costs, net contribution and bank deposits remain unknown.


## 14. Score attempt identity — staged, not active (December 11, 2026)

`backend/score_attempt_identity.py` supplies a pure account/request/payload binding primitive. It is intentionally not imported by `server.py` and does not change the request schema, submit route, database, frontend or retry behavior. Its 37 isolated tests pass without importing the server or reading provider configuration.

A canonical lowercase UUIDv4 identifies a proposed logical round. The storage identity must include the server-authenticated account ID, never a body-supplied account. A versioned SHA-256 digest binds the account, validated game, boolean outcome and normalized finite float metric. Integers/floats with the same route-model value and signed zero normalize consistently; absent score remains distinct from zero. Same account/key with a different payload is a conflict; different accounts or keys remain distinct. Matching identity alone is **not** proof that a score committed and does not authorize a mutation or response replay. These hashes are neither authentication nor anonymization; never expose/log account bindings.

Integration acceptance requirements:

- Verify actual production database capabilities and choose an atomic progress-plus-receipt strategy. A separately inserted request row followed by the existing profile write leaves the same crash window and is insufficient.
- Persist the original award result and immutable event payload with the accepted progress. Current profile totals cannot reconstruct which round earned XP, challenge completion, freeze consumption or badges. An event repair must use committed evidence, never recompute or award progress.
- Test interruption before/after each durable boundary, concurrent identical requests, mismatched reuse and response loss. One committed logical round must yield one progress award and one event; a replay must not regress the current profile with a cached user snapshot.
- Fence recovery against missing/pending-deletion accounts. Deletion must remove any added account-linked attempt/outbox records and prevent in-flight repair from recreating them. Existing score/event deletion fencing alone does not cover a new collection.
- Define bounded retention and old-key behavior before enabling replay. Silently expiring a key and treating its retry as new permits duplicate awards; fail closed outside the supported window. UUID bounds do not provide storage retention.
- Preserve legacy-client behavior until a synchronized frontend/backend rollout and rollback is approved. The client creates one ID per logical round and retains it across an explicitly supported recovery; it must not regenerate an ID to bypass conflict or automatically resend uncertain failures.

The isolated crash/restart design model is now recorded in section 15; a production persistence integration is still unimplemented. This staged helper does not close the duplicate-score defect, enable purchases, establish signed-device/provider acceptance or authorize a migration.


## 15. Executable recovery design model (December 11, 2026)

`scripts/model_score_recovery.py` and `backend/tests/test_score_recovery_model.py` exercise a proposed recovery contract without a database, network, credentials or server import. This is an executable design model, not an implementation of the current submit endpoint and not a production recovery command.

Local validation: 12 model tests plus the 37 identity tests pass (49 total). Exhaustive enumeration covers all 20 orderings of two three-step workers and all 560 orderings with an additional two-step deletion actor. Replays award once and materialize one event; deletion clears account-linked evidence and prevents a worker retaining an old receipt from recreating an event. Simulated restart tests discard worker state at commit/event/response boundaries. Further cases reject changed-payload reuse, preserve the original award without returning a cached profile, and reject new attempts at capacity without forgetting old keys. Deliberately unsafe duplicate-award and unfenced-event variants violate the tested invariants, demonstrating useful negative controls.

**Required assumptions:** progress plus immutable receipt commit atomically with an active-account check; event materialization is atomic with respect to deletion fencing; an event key is deterministic and unique within the account. These are abstract model transitions, not verified MongoDB capabilities. A check-then-insert sequence across collections is not equivalent. Deep-copying the simulated durable state tests restart semantics, not disk durability or real process crashes. The model is scoped to one account; account separation is covered by the independent identity tests. It does not calculate real XP/challenge/freeze/badge rewards.

The bounded-capacity model deliberately refuses new work rather than silently evicting old receipts. It is not a product-ready retention policy. No replay window, production cap, migration or automatic retry has been selected or activated.

Next executable action: compare these atomicity requirements against a disposable database adapter test that includes actual process interruption and deletion/event races, while keeping the production route disconnected. Retain a failing test for a naïve separate receipt/profile write to expose the crash window. Production integration still requires verified host/database capabilities, retention policy, privacy cleanup and synchronized frontend/backend rollback evidence.


## 16. Disposable MongoDB subprocess probe and CI coverage

The PR workflow now explicitly selects the 37 identity and 12 model tests. Earlier green workflow results did not run these files because the workflow uses explicit test lists; their earlier pass counts were local evidence only.

`scripts/probe_score_mongo_recovery.py` and `backend/tests/test_score_mongo_recovery.py` stage a disposable MongoDB test for a bounded single-document progress/receipt write. The helper refuses all targets except the exact loopback CI URI and a generated `rmc_score_probe_<32 hex>` database name. It never imports the server, reads .env or upserts an account. Fixture cleanup drops only its generated database.

Six real-database cases are selected in the existing MongoDB 7 CI step: fresh child-interpreter retry after exits before/after the atomic write and after completion; a negative control where separate writes produce duplicate XP after interruption; 16 concurrent identical requests plus changed-payload conflict; and restarted workers after deletion fencing/removal. The child uses abrupt `os._exit(77)`, so normal cleanup does not run at the injected boundary. This tests application-process loss after an acknowledged write, not MongoDB process failure, power-loss durability or replica failover. The fixture checks actual persisted documents and creates no real users, purchases or provider traffic.

Local validation: 53 tests passed (49 existing identity/model plus 4 target guards); 6 database cases skipped because no local mongod/service is installed. Those skips are **not acceptance**. Exact-head hosted execution with the configured disposable service must show all six cases passing before reporting database validation. Neither this probe nor the identity helper is connected to the live submit route.

The probe covers only atomic progress/receipt, using a fixed synthetic five-XP award and a four-receipt capacity. It does not implement the real game's rewards, event collection, deletion/event serialization, retention or production configuration. No production strategy or migration is approved by these tests. Next action: inspect exact-head CI to confirm all 49 previously omitted tests and all six database cases execute without skips; then add actual event-materialization/deletion race tests before any API integration.


## 17. Hosted process-loss evidence and event/deletion diagnostic

Code candidate `3418bb6f5c01f1bb889d03e7480c2fa918ea0cb9` passed [application validation 48763082497, job 149907745618](https://github.com/ldavis2700/rmc-classics/actions/runs/48763082497/job/149907745618). The explicit focused list ran the 49 identity/model cases as part of 158 passes. The real-Mongo step ran the six subprocess/database cases and four target guards as part of 334 passes, with no pytest skips reported. Browser acceptance matched candidate/attempt/scripts/web manifest. iOS readiness 48763082572 and Android readiness 48763082638 also passed. These results validate the isolated probe for that candidate, not production integration or signed devices.

Two further Mongo cases now extend the same disposable fixture. A child reads the account/receipt, signals a test barrier, then inserts an event under a deterministic account/round ID. One case checks event replay after abrupt worker exit does not duplicate the event or re-award XP. The other deliberately deletes the account and its events between the child's read and insert, then exits the child before any post-insert compensating cleanup. Its expected orphan event is a **negative-control diagnostic**, not a release acceptance condition or a confirmed live incident. This demonstrates why deterministic event IDs alone and check-then-insert cleanup are insufficient; the new case still requires actual hosted execution.

The new helper mode is explicitly named `unsafe_event`, lives only in the guarded disposable probe, and is never imported by the API. Child processes have bounded waits and are killed/reaped on failure. Local validation: 53 tests passed and all eight Mongo cases skipped because the local service is unavailable; syntax passed. The earlier six-case hosted result must not be extended to the two new cases.

Next action: inspect the new exact-head hosted result, then use its observed deletion race to evaluate a serialization strategy that survives worker loss without recreating personal event data. Do not integrate a check-then-insert event repair or rely only on eventual cleanup. Actual production database capabilities, privacy cleanup, retention, signed-device/provider and synchronized rollback gates remain open.


## 18. Verified deletion-race diagnostic and embedded comparison

On candidate `f87cb56fdded24a5591443bfaec84114c35c04c1`, [run 48772475726, job 149939863104](https://github.com/ldavis2700/rmc-classics/actions/runs/48772475726/job/149939863104) passed 158 focused cases and 336 backend cases without pytest skips, including all eight Mongo subprocess cases. The deterministic event ID prevented duplicate events; the deliberately unsafe read/delete/insert ordering produced the expected orphan after worker exit. This confirms the isolated negative control, not a production incident or a safe repair. Browser acceptance matched the exact candidate; iOS48772476008 and Android48772475659 readiness passed.

The guarded probe now compares an `embedded_event` alternative: conditionally mark the matching receipt materialized inside the existing account document, with active-account/deletion predicates and no upsert. It writes no secondary event collection. Four new database cases cover replay after worker loss, a deletion fence before the update, full account removal before the update, and deletion after materialization. The initial receipt snapshot is deliberately held across the same process barrier used by the unsafe control.

Local check: 53 tests passed and 12 Mongo cases skipped for missing local service; syntax passed before the final comment-only edit. The four new cases require exact-head hosted execution. They must not inherit acceptance from the older eight-case run.

This comparison tests one way to avoid the demonstrated cross-document race; it does not select a production architecture. An embedded boolean is not a complete game event, and the four-receipt synthetic capacity is not viable production retention. Real scoring, bounded replay windows, event queries/leaderboards, archival, indexes, privacy cleanup and migration/rollback must be designed and tested before integration. Never dual-write into the existing event collection and assume the single-document guarantee carries over.

Next action: inspect the four new hosted cases; if they pass, assess an adapter contract for immutable receipt/event payloads and current leaderboard readers, with explicit bounded retention and deletion behavior. Keep the live route and schema unchanged until compatibility and actual host/database evidence support integration.


## 19. Score recovery retention and reader contract — December 11, 2026

This section supersedes the pending execution notes in sections 16–18. It is a release integration contract, not permission to change production storage or enable retries.

### Verified baseline

Candidate `3f3dbb94a1781a5dc9bb889cea4e96b1a7ebff1d` passed [application run 48811973808, job 150077450820](https://github.com/ldavis2700/rmc-classics/actions/runs/48811973808/job/150077450820): 158 focused and 373 backend cases, including all 15 disposable Mongo cases. iOS readiness 48811973524 and Android readiness 48811973783 passed. The three new cases verify capacity under concurrent distinct requests, replay/conflict preservation at capacity, and the unsafe eviction negative control. They test application-level writes on disposable MongoDB, not database failover or production durability.

### Decisions required by the observed failures

- Reject silent receipt eviction, TTL-only removal and rolling-array truncation as a replay policy. The negative control removes the oldest receipt, retries its request ID, and raises XP from 20 to 25 despite only four logical rounds.
- The staged identity helper accepts a client UUIDv4 and binds account/payload, but has no server-verified issuance or expiry. A missing receipt therefore cannot distinguish an expired retry from a new round. A client timestamp or replacement UUID cannot establish this distinction.
- Keep the current synthetic capacity behavior fail-closed: existing matching identities remain replayable; conflicting payloads remain conflicts; new identities at capacity receive no award and evict nothing. The fixture cap of four is not a production setting or acceptable launch experience.
- Do not connect the probe to the submit route while these requirements remain unmet. The candidate's current submit implementation still lacks atomic receipt/progress/event integration; passing the probe is not a duplicate-score fix.

### Adapter acceptance contract

| Boundary | Required behavior before integration |
| --- | --- |
| Identity and admission | Account identity comes from authentication. Bind the logical round ID to the validated game/outcome/score. If retention expires requests, establish a server-verifiable admission epoch or equivalent fence and reject expired requests **before** treating a missing receipt as new. No production window or mechanism is selected here. |
| Atomic commit | Commit the immutable award/result and progress together under active-account/deletion and concurrency predicates. Account creation/upsert is forbidden. Derive real XP, daily, streak, freeze and badge changes from the accepted state; the fixed five-XP probe does not cover these calculations. |
| Replay | Return the original immutable award/result, with a freshly authorized current profile. Never return a cached profile that can resurrect stale balances or deletion state. Payload mismatch cannot mutate progress. An uncertain response must not cause a new request ID or an automatic second score submission. |
| Event representation | Preserve the currently consumed fields: event identity, account ID, game ID, outcome, score and original commit time. Replay must not move the event into a new week. The embedded boolean probe is insufficient event data. |
| Readers | Overall/per-game rankings use user totals/stats; weekly rankings use game_events and then resolve visible accounts. Any replacement must retain those semantics, pending-deletion exclusion and bidirectional blocking. Do not sum legacy and replacement events for the same logical round. |
| Deletion | Serialize materialization with the deletion fence. After account removal, an old worker must not recreate personal event data. A compensating cleanup after a separate insert is insufficient under abrupt worker loss. Expiry/admission state must not become a hidden permanent account identifier. |
| Capacity and expiry | Prove boundary behavior immediately before/at/after expiry, delayed requests, clock assumptions, overlapping workers, full capacity and a retry after physical receipt removal. Garbage collection must not advance admission or re-enable an expired identity. Retention of replay evidence and retention of weekly-ranking data are separate requirements. |
| Rollback | Reverting to a writer that ignores existing receipts can re-award an already committed round. Require a compatible rollback writer or pause score writes during rollback; preserve confirmed progress and privacy deletion. Never discard receipts merely to make the old writer work. |

### Next executable acceptance work

The admission/expiry model and guarded database cases described here now exist. See section 20 for the source-verified inventory and remaining integration work; do not recreate these probes from this historical next-action paragraph. A production replay window, storage cap, migration and deployment remain unselected and gated.


## 20. Score recovery implementation inventory — December 12, 2026

This inventory supersedes earlier pending-work descriptions in sections 14–19. Source checked at `81c2b42fa037af8f4463c246e18ee47aed075fc2`; passing probe tests do not establish a production duplicate-score fix.

| Boundary | Present in this candidate | Still required |
| --- | --- | --- |
| Attempt identity and admission | `backend/score_attempt_identity.py` binds account/UUID/payload and issues/verifies account/round/game/epoch admission MACs | Integration with authenticated server round admission, managed keys and actual game authorization; never trust a client-supplied epoch |
| Durable round issuance/recovery | `persist_authorized_round` and `recover_round_admission` in the guarded Mongo probe preserve a server-generated round across retries, reject changed game/expired authorization, and do not mint on recovery | Production issuance policy, limits, retention and lifecycle; probe capacity four is not a launch setting |
| Expiry and replay | `EpochRecoveryModel`, `commit_epoch` and `advance_epoch` reject old admission after receipt removal; commit predicate and award share one document write | Full production reward calculation, immutable result and event payloads; model/probe transitions remain disconnected from the API |
| Concurrency and process interruption | Existing tests cover delayed workers, deletion, fresh-process retry, capacity, forged admission and authorization replay; new cases race16 old retries with fence/cleanup and new receipt creation | Real host capabilities and operational durability; disposable MongoDB tests do not establish database failover or a safe production cleanup policy |
| Events and readers | Negative control proves separate event insertion can recreate data after deletion; embedded-materialization comparison avoids that particular cross-document write | Complete event representation, weekly reader compatibility, deletion serialization and event retention; an embedded boolean is not a game event |
| Live submit route | `backend/server.py::submit_score` guards progress against stale account snapshots, then separately inserts a game event and updates badges | It does not import staged admission/receipt helpers or atomically persist progress/result/event as one recovery operation; do not enable automatic retry on the strength of probe success |

### Latest verified acceptance

At this source revision, [application run49075954729](https://github.com/ldavis2700/rmc-classics/actions/runs/49075954729) (job150959917692), [iOS readiness49075954702](https://github.com/ldavis2700/rmc-classics/actions/runs/49075954702) and [Android readiness49075954670](https://github.com/ldavis2700/rmc-classics/actions/runs/49075954670) succeeded. The application workflow explicitly selects the identity/model tests and the database probe tests with its disposable MongoDB7 service. The database step and real-API/browser step succeeded. This is job/step and source-selection evidence; it is not a separately retrieved per-test log or a signed-device receipt.

The model suite locally passed33 tests, including560 actor orderings at9 restart boundaries (5,040 combinations). The two new database scenarios require old retry outcomes to remain replay/expired, preserve the new-epoch receipt and an unrelated account, and reject a fresh-process old replay after cleanup. They deliberately remove receipts only in their generated fixture database. They do not select production garbage collection or validate event retention.

### Next integration boundary

The reward contract now has fixed-date HTTP coverage at `93a8ec8f`: streak6→7, freeze use and gaps without protection, XP multipliers, daily completion, stats/best score, purchase-claim preservation and a distinct second round. These are not idempotent replay tests. `7ea56348` adds atomic score badge union and deletion rechecks with nine regression cases. Do not recreate those cases or infer that every reward writer is safe. Resolve the cross-writer boundary in section21 before integrating recovery or enabling automatic retries.

Then assess the complete atomic persistence/event/reader adapter against the verified RMC host. Preserve admission fencing, deletion privacy and compatible rollback writers. Do not enable retry, clear histories, change a production schema or select retention merely because these components pass. Actual main-game host/data/restore/rollback, synchronized deployment, signed-device and provider evidence remain separate release gates.

## Purchase identity admission — December 12, 2026

The purchase webhook requires a nonblank string `transaction_id` before crediting the configured freeze pack. Missing, null, empty or whitespace-only identity returns HTTP400 before any user/event write; it no longer substitutes the webhook event ID. Event IDs identify deliveries, while RevenueCat documents `transaction_id` as the store transaction identifier ([official field reference](https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields), checked December12). A present field can still be null; this handler fails closed rather than inventing a purchase identity. Unknown products/non-crediting future event types retain their existing compatibility path.

Synthetic acceptance covers both recognized purchase types across all four incomplete identities, zero writes on rejection, authoritative sync recovery, corrected webhook delivery with original and alternate event IDs without extra credits, and a distinct transaction granting one additional pack. These tests do not prove app-specific provider configuration, store delivery, refund handling, historical reconciliation or settlement. They do not authorize production replay. Existing historical fallback claims are not rewritten or assumed absent; reconcile any real affected records privately against provider evidence before paid activation. Refund/balance policy and signed-device/provider gates remain open.


## Shared purchase identity — December 12, 2026

Two isolated HTTP regressions on `9d75bc7` reproduced ten credits for a single synthetic purchase in both sync/webhook arrival orders. The prior fixture incorrectly made RevenueCat's non-subscription `id` equal to the webhook store `transaction_id`. Green CI for that head did not cover distinct identities.

Both routes now obtain the same validated RevenueCat non-subscription IDs through `_verified_freeze_transaction_ids`. A purchase webhook reconciles authoritative freeze-pack history instead of claiming a store transaction ID. Missing/invalid webhook identity still returns 400. Provider failure, malformed history or an empty purchase history returns 503 before account/event writes, allowing a later verified retry. Deleted or pending accounts are not queried at the provider and cannot receive credits; deletion during lookup remains protected by the atomic account guard and audit pseudonymization. Event delivery IDs remain audit identities only.

This follows [RevenueCat's recommendation to read subscriber state after a webhook](https://www.revenuecat.com/docs/integrations/webhooks), the [v1 customer model](https://www.revenuecat.com/docs/api-v1/customer-info-model), and [RevenueCat staff's explanation of the distinct IDs](https://community.revenuecat.com/general-questions-7/inconsistent-identifiers-for-non-subscription-transaction-between-purchaser-info-and-webhooks-579), checked December 12. The existing bounded provider request is reused; no internal retry loop or provider configuration is added.

Acceptance includes distinct IDs in both arrival orders, 16 concurrent sync/webhook requests granting one pack, retry after four provider-history failures, deletion during provider lookup, corrected delivery IDs, and another verified purchase. Tests use synthetic accounts and provider responses; real delivery/signed-device acceptance remains required.

**Rollout gate:** this changes the identity consumed by webhooks. Before deployment, privately inventory historical `processed_iap` claims against authoritative provider records and establish a reversible reconciliation for any store/event-ID claims. Do not clear, relabel or replay existing histories automatically. Rolling back only the webhook code can restore mixed-ID crediting; use a compatible backend/frontend release and verified data rollback. No production claims were read or changed by this patch. This does not activate environment filtering, choose refund balance policy, prove provider eligibility, or establish paid activation, settlement or App Store readiness.


## 21. Battle reward cross-writer gate — December 13, 2026

Source audited at `7ea56348de8122176ac25d59f72cf03d9e087e0d`. The actual helper is `backend/server.py::_award_battle_result` (not the previously named `_apply_battle_results`). The HTTP `battle_move` handler marks the room ended before awaiting this helper.

### Source finding and subsequent runtime verification

The helper reads an account, computes Connect Four progress and XP, unions badges with that snapshot, then writes **stats, total_wins, total_plays, xp and badges together using an id-only filter**. It neither excludes pending-deletion accounts nor checks the write result. This writer can bypass `submit_score`'s compare-and-set protection: the guarded score can commit first, followed by the battle helper's stale replacement. The score badge fix alone does not protect against that later writer.

Concrete interleaving to reproduce with a synthetic account:

1. Pause the battle helper immediately before its account update, after it has calculated the reward from snapshot A.
2. Complete a winning chess submission through `POST /api/games/submit`; record its XP delta, chess stats, daily/freeze changes and badges.
3. Resume the battle write. Its current replacement fields were computed from A, not the newer account. Assert both awards and the union of achievements survive.

Do not limit a repair to `$addToSet` for badges: the same write can replace XP and all game stats. Conversely, adding a bounded conflict exception alone is insufficient: the room is already ended, so a rejected award could become permanently unavailable. Preserve completion/recovery semantics for both participants.

| Controlled interleaving | Required result |
| --- | --- |
| Score commits before delayed battle award | Chess and Connect Four plays/wins both retained; XP equals independently expected awards; unrelated best scores, daily state, freezes and purchase claims preserved; badge union retained |
| Battle award commits before delayed score | Existing score conflict recomputation preserves battle progress and achievements |
| Pending deletion before battle lookup or before write | No reward mutation to the pending account; no recreation after completed deletion |
| Two participants; one write interrupted/conflicted | No duplicate first-player award and no permanently lost second-player award on permitted recovery |
| Battle loss/draw, legacy absent/null badge list | Plays and base XP preserved, no winner-only badge, legacy compatibility retained |

Use the existing in-process HTTP fixtures and database update hooks; finish a real battle through its move route rather than relying only on a reimplemented calculation. Establish exact expected rewards with daily challenges controlled. The initial audit could not execute these cases because its temporary checkout no longer existed. On December13, rebuilding an isolated checkout restored execution. Synthetic real-HTTP battle completion with a score injected before the award write reproduced loss of the chess win. A pending-deletion interleaving also reproduced reward mutation for either participant. Completed deletion already prevented recreation. The entire matrix above is not yet satisfied.

### Evidence and release limits

For the audited head, [application validation49093106664](https://github.com/ldavis2700/rmc-classics/actions/runs/49093106664), [iOS readiness49093106666](https://github.com/ldavis2700/rmc-classics/actions/runs/49093106666) and [Android readiness49093106610](https://github.com/ldavis2700/rmc-classics/actions/runs/49093106610) succeeded. Application job151013860690 reports successful backend regressions, real-API/disposable-MongoDB/browser acceptance and Apple Review remediation. Those checks do not establish the cross-writer cases above.

Do not roll out the pending battle reward repair or claim release readiness until its regression/recovery evidence exists. Main-game host/database/restore/rollback, compatible deployment, signed-device and provider gates remain separate. No production records, provider configuration, retained artifacts or payment settings were changed by this audit.


### Narrow deletion-boundary repair — December 13, 2026

`_award_battle_result` now skips accounts already pending deletion and conditions its final write on `account_deletion_pending != true`. There is no upsert. Four real-HTTP regressions complete the winning move while either host or guest begins or completes deletion immediately before reward persistence. They require the target account to remain exactly unchanged or absent, while the surviving participant receives one normal award. Before the patch, both pending-deletion cases failed; both completed-deletion cases passed.

This patch does **not** repair battle-versus-score lost updates, introduce reward idempotency, change room completion, or prove two-player interruption recovery. Those release gates remain open. The temporary source checkout issue is resolved; do not keep reporting the execution service as unavailable merely because the previous directory was removed. The repository-pinned bcrypt4.1.3 also passes the existing legacy-long-password case locally.

The reproducible diagnostic is retained at `agent_notes/rmc_battle_reward_probe.py`. Run explicitly with `python -m pytest agent_notes/rmc_battle_reward_probe.py -q`; it is outside default test discovery and intentionally fails until the score-overwrite gate is repaired. After this narrow patch its deletion case passes and its score case still fails (stored chess wins0 instead of1). The hook requires the audited write to be reached; update it alongside any persistence redesign rather than treating an untriggered hook as acceptance. Promote repaired scenarios into normal CI before claiming the cross-writer gate closed.

Local validation after the deletion repair: all410 tests in `backend/tests/test_password_boundary_http.py` passed; the separate known-failure probe reported one failed (score overwrite) and one passed (pending deletion). These use mocked MongoDB and in-process HTTP, not a production database or signed device.


### Battle reward and interruption acceptance — December 13, 2026

Six normal-path HTTP cases now cover either participant winning at streak0,3 or7. Expected winner XP is30,45 or60 and loser XP5,7 or10 (integer truncation at1.5x). Both accounts gain one Connect Four play; only the winner gains a win. Existing best scores, other-game stats, daily state, streak dates, freeze balances/refill dates, purchase claims and historical badges remain unchanged. Repeating the final move returns400 and changes neither account. This captures existing behavior: battles do not advance the solo daily challenge or emit solo-score leaderboard events. It does not select a new product policy.

The existing manual probe now also injects a failure before the second participant's write. The actual move route returns500 with the room already ended, first-player XP30 and second-player XP0. A normal move retry returns400. As a negative control, directly repeating the helper gives the second player5XP but doubles the first player's XP to60. Therefore a general helper retry or a conflict exception after room completion is not a safe repair. This is an in-process injected failure, not evidence of a production incident or cross-process durability.

Validation on the unchanged runtime from `6204956b`:23 focused HTTP cases passed (six new plus existing reward/deletion/badge cases). The explicit manual diagnostic reports **two failed, one passed**: score-overwrite and duplicate first-player recovery fail; pending-deletion protection passes. Syntax checks passed. All three hosted workflows for6204956b succeeded: application49103658813, iOS49103658896, Android49103658800. No claim of a complete battle reward repair follows from these results.

Next repair must couple each participant's progress change with a stable, server-authorized completion identity and provide a safe way to finish a partially awarded room. Validate both score/battle orders, duplicate or uncertain acknowledgments, host/guest interruption and deletion before integrating. Do not invent a receipt-retention window, discard historical data, introduce automatic production replay or claim process-restart recovery from an in-memory room marker.


### Pure battle reward calculation — December 13, 2026

`calculate_battle_reward(user, won)` now calculates the five existing replacement fields without database access or mutating the input snapshot. `_award_battle_result` calls it and retains the same pending-deletion write guard. The calculator deep-copies nested stats: modifying its output cannot corrupt the original snapshot needed by a future compare-and-set predicate.

Eighteen direct cases check winning/losing XP at streak0,2,3,6,7,29,30,99 and100, including integer truncation, total counts, historical/threshold badges, other-game best scores and input/output isolation. Three more cover missing/null/empty legacy progress. Existing six real-HTTP battle contract cases and four deletion races remain acceptance controls. This extraction does not make the persistence write atomic, supply completion identity, choose receipt retention or repair partial two-player recovery. Use this calculator in the pending persistence adapter; do not duplicate its formula.

Validation after extraction: all437 tests in the HTTP suite passed;31 focused calculator/HTTP reward/deletion cases passed. Existing WebSocket unit checks passed (five tests with28 subtests). The manual diagnostic remains two failed/one passed for the previously documented persistence defects. No concurrency or replay repair is claimed.


### Staged atomic participant reward writer — December 13, 2026

`backend/battle_reward_persistence.py` now couples the five existing calculated reward fields with a per-account completion receipt in one guarded MongoDB document update. It uses `calculate_battle_reward`, guards all calculation inputs and receipt state (including absent versus null fields), recomputes after confirmed conflicts at most three times, and never upserts. Pending/deleted accounts fail closed. A duplicate completion returns its original receipt without recalculation; changing its outcome conflicts. Unknown write acknowledgments propagate without hidden retries, allowing a caller retaining the same authorized identity to recover the stored receipt.

This is a **disconnected integration component**, not a repaired battle route. Its caller must durably authorize/bind a UUIDv4 completion to the account and outcome; UUID syntax alone grants no authority. Capacity must be explicitly supplied. Tests use capacities1,2,4; no production capacity/retention policy was selected. A full receipt map rejects new awards without pruning old receipts; automatic cleanup would require a separate replay fence. There is no room persistence, automatic replay, migration or provider change.

Twenty-four new cases cover original immutable receipt replay, changed outcomes, capacity and capacity races, absent/pending/deleted accounts, malformed stored receipts, same/different concurrent completions, unknown acknowledgments, bounded contention, changing badge/streak snapshots, and invalid inputs before I/O. Both score/battle write orderings use the actual HTTP score route and preserve independently expected60XP, both game wins and both game badges. A synthetic host-then-guest interruption recovers with the same completion UUID without repaying the host; this proves the writer primitive only, not durable room recovery or an HTTP retry path.

The existing route-level manual diagnostic still reports **two failed, one passed** (score overwrite and duplicate first-player recovery remain open; pending deletion passes). Promote those scenarios into normal CI when integrating the writer; do not interpret component tests or green packaging as complete release acceptance. Next executable work: verify the component on disposable real MongoDB, then supply durable server completion identity and partial-room recovery before wiring the live route. Main-game destination/database/isolated restore/rollback, synchronized deployment, signed-device and Apple/provider acceptance remain required.

Validation: all461 canonical HTTP tests passed locally in190.33s, including24 new component cases; Python syntax passed. This suite uses in-process HTTP and mocked MongoDB. No local mongod or Docker executable was available, so disposable real-MongoDB acceptance is not claimed. Prior head ea48d87f has successful application49114934021, iOS49114934024 and Android49114934032 checks. New-head hosted results must be checked separately.


### Disposable MongoDB reward acceptance — December 13, 2026

The existing `test_account_deletion_mongo_http.py` suite now imports all11 staged battle reward test functions (24 parametrized cases). They execute the same assertions and real calculator with its real Motor fixture, not the in-memory client. The fixture requires the exact disposable loopback URI, blocks dotenv/credentials, generates a unique test database and drops only that database afterward. The existing PR-validation command already selects this file and supplies its MongoDB7 service; no new service, workflow, dependency, runtime integration or production access was added.

Local collection selects24 cases; without the disposable service all24 skip as expected. Collection/skips are not a real-MongoDB pass. Prior f734a147 application49122136617, iOS49122136671 and Android49122136623 succeeded; they predate this expanded Mongo coverage. Check the new exact-head application job before accepting the real-database gate. Durable server completion identity/partial-room recovery and actual battle-route negative controls remain separate integration gates.


### Durable completion recovery component — December 13, 2026

`backend/battle_completion_recovery.py` stages immutable completion records keyed by a caller-retained server UUID, then recovers each participant using the existing atomic reward writer. Duplicate insertion reconciles the stored participants/outcome; changed participants or outcome conflict. Recovery reads outcomes from storage, never from a retry payload. A participant receipt prevents the host being paid again after guest interruption; missing/deleted accounts are never upserted. Capacity/contention/corruption return incomplete status; unknown acknowledgments propagate. No automatic retry worker or live-route import was added.

Caller game validation and a stable durable game-to-completion identity remain required: this component does not authenticate games merely by validating UUID syntax. Before route integration, completion records must join account-deletion cleanup and bounded admission/retention; no TTL, production limit or historical replay is selected here. The live in-memory room routes are unchanged and their two known diagnostic failures remain open.

Eight new cases cover host/guest/draw outcomes, immutable identity reconciliation, fresh collection-handle recovery without a room object, interrupted guest recovery without repaying host, missing/corrupt records, deleted participants and capacity exhaustion. All32 focused staged-battle cases passed locally with mocked MongoDB. Fresh handles do not prove actual process restart; real database/process-loss validation remains required. New functions are also selected by the existing real-Mongo HTTP suite. Prior39a4b3d application49127417507, iOS49127417550 and Android49127417501 succeeded, but GitHub job-log transport closed twice, so the24 prior Mongo cases' individual execution/no-skip details were not independently verified. Do not substitute overall green status for that evidence.


### Completion privacy/deletion boundary — December 13, 2026

Account deletion now redacts matching host/guest references in battle completion records after setting the pending-deletion fence and before removing the user. It preserves the other participant and original winner role so an unfinished opponent award remains recoverable. Recovery treats null participant references as inactive and never recreates users. Repeated completion recording requires the user collection, checks both participants before insertion, and checks/redacts again afterward, including on unknown insert acknowledgment. A retry cannot restore a deleted participant reference.

Nine new real-HTTP cases cover either participant deleting before/after insertion, lost insert acknowledgment, late cleanup failure followed by same-ID retry, and failed endpoint cleanup followed by password-confirmed deletion retry. A cleanup failure in the deletion endpoint leaves the account pending; a failure after a late insert can occur after account deletion has already completed. That latter error propagates and requires reliable same-completion cleanup retry: without it, the inserted reference can remain. The tests explicitly demonstrate this intermediate failure and successful retry, not guaranteed unattended cleanup. Durable retry/admission/retention and game-to-completion identity remain required before gameplay integration. No TTL or production retention policy was chosen.

Validation: full HTTP suite476 passed in193.93s before the final two late-cleanup cases; final focused suite41 passed (437 deselected) in10.94s. Syntax passed; existing real-Mongo suite imports both new functions, with all final41 recovery/deletion parametrizations selected through the existing CI file. Local tests use mocked MongoDB, not production. Prior796a1bd passed application49133459747, iOS49133459763, Android49133459803; detailed job151141726397 log access again failed with Transport closed, leaving per-case real-Mongo evidence unverified. Actual live battle award routes remain unchanged and known concurrency/replay diagnostics remain open.


### Package-mode deletion import repair — December 13, 2026

On d44df551, application49140408553 failed in the production-bundle/real-API/disposable-MongoDB browser stage (job151163762654); earlier focused backend/Mongo stage passed, while Apple remediation and packaging stages were skipped. iOS49140408542 and Android49140408527 passed. Detailed job-log access still returns Transport closed, so the exact hosted exception remains unverified.

A fresh interpreter loading `backend.server`, exactly as the browser runner does, reproduced DELETE /api/auth/account failing with `ModuleNotFoundError: No module named 'battle_completion_recovery'`. The old HTTP fixture prepended backend/ and masked this package-mode defect. Standalone `server` mode passed the negative control. The deletion helper now joins server.py's existing package/standalone import block; its reward-writer dependency also uses the appropriate relative import in package mode.

Two new tests launch fresh interpreters from isolated temporary directories with no inherited app credentials or PYTHONPATH. Both perform actual registration and password-confirmed HTTP deletion against mocked MongoDB, checking user removal and completion-reference redaction. Before repair: package failed, standalone passed. After repair: both passed, and all43 focused import/recovery/deletion cases passed in12.85s. These tests are not browser or real-Mongo evidence. The fix addresses a reproduced defect consistent with the failed hosted stage; exact-head hosted acceptance must still confirm the full stage. Durable late-cleanup retry, stable gameplay completion identity and bounded admission/retention remain separate integration gates.

Final local validation: all480 HTTP cases passed in190.51s; Python syntax passed. No real-Mongo or hosted-browser success is inferred from the local run.


### Bounded completion privacy reconciliation — December 13, 2026

`reconcile_completion_cleanup` discovers cleanup work from persisted completion records instead of requiring the lost request's participants. It processes an explicitly sized batch (1–100 records, one look-ahead), checks current account activity, and redacts missing/pending participants. The initial implementation's shared helper had an unbounded-write defect, corrected in the follow-up below. It never awards XP, deletes games or removes survivor identity. A failed batch raises without returning an advanced cursor; the caller must retry from its prior checkpoint. Each completed pass must restart from the beginning to catch random-UUID inserts behind the previous cursor. Corrupt payloads are counted without using their participant values; corrupt cursor IDs fail closed for repair.

Eight new tests cover missing/pending/active accounts, survivor preservation, bounded pagination through fresh handles, lost cleanup acknowledgment and batch retry, late insertion behind a cursor followed by a new pass, invalid bounds before I/O, empty scans and explicit corruption counts. All51 focused cleanup/recovery/import tests passed locally in12.58s. Existing real-Mongo suite imports the new functions; targeted collection selected9 cleanup cases (eight new plus one existing) out of195. Syntax passed. No full-suite rerun was needed for this disconnected helper; the unchanged prior runtime had full480 passing tests.

Prior2ab9cbb application49146437201 succeeded. Job151183096352 specifically reports successful real-API/disposable-MongoDB browser and Apple remediation stages, confirming recovery from the previously failed stage. iOS49146437194 and Android49146437243 passed. This does not prove deployed main-game or signed-device acceptance.

This component provides discoverable, bounded reconciliation, not an operating worker or process-restart proof. Durable cursor ownership/retry, full-pass restart, corruption alerting, indexing/admission and retention must be integrated and validated before activating live battle recovery. No cleanup worker, service, scheduler, production scan, TTL, data migration or automatic reward replay was started.


### Enforce completion cleanup write bounds — December 13, 2026

The initial reconciler limited its scan but called participant-wide `update_many`, allowing a one-record batch to modify every completion sharing that inactive participant. Reconciliation now checks each selected role and uses conditional `update_one` keyed by completion ID plus observed participant ID. It performs at most two participant lookups and two single-record writes per selected record. Look-ahead and later records remain untouched. Concurrent replacement/redaction is preserved; no upsert or account write occurs. Full account-deletion cleanup remains participant-wide as required.

The existing pagination test now asserts exact untouched records immediately after a one-record batch, before advancing the cursor. Two new cases exercise concurrent null/replacement values. These three regression cases failed before the fix; all63 focused completion/reward/import cases passed afterward in18.73s (427 deselected). The lost-acknowledgment test now interrupts the scoped write and verifies retry from the previous cursor. Syntax passed. Existing real-Mongo suite imports the new cases:11 cleanup cases collected out of197; local execution used mocked MongoDB, not a live database. No new runtime worker or active battle-route integration was added, so no repeated unchanged full-suite or archive audit was run.

Prior candidate40ad6b1b passed application49152566097, iOS49152566300 and Android49152566064. Those checks precede this change; new exact-head hosted results must be read separately. Worker ownership/checkpoint/process-loss acceptance, stable game completion identity, bounded admission/retention and the existing actual-route acceptance failures remain open. Main-game production host/database/rollback and signed-device/provider evidence are still unverified. This change does not establish App Store resubmission readiness.


### Durable cleanup checkpoint coordination — December 13, 2026

Added staged `checkpoint_completion_cleanup`, one bounded batch per explicit call using the caller-supplied private Mongo checkpoint collection. The fixed primary key arbitrates initial creation; state contains schema version, monotonic revision and cursor, never participant identities. After successful cleanup, a conditional update against the exact prior state advances the cursor and revision. Competing callers may repeat idempotent cleanup; only one can save a given revision. The revision fences stale writers even when a completed pass resets the cursor to None. This is optimistic checkpoint ownership, not a lease or exclusive worker execution.

Exceptions propagate without automatic retry. Each subsequent invocation reads the durable checkpoint: interruption before saving repeats safe cleanup; a committed checkpoint with lost acknowledgment resumes from the persisted next cursor. Invalid completion records return blocked_corrupt_records without advancing; malformed checkpoint state fails closed. Callers must handle checkpoint_conflict and blocked_corrupt_records explicitly, and must not treat their returned batch cursor as committed progress.

Five new acceptance cases exercise cleanup-write acknowledgment loss, interruption before checkpoint commit, lost checkpoint acknowledgment, a competing full-pass writer (cursor ABA), late insert on a new pass and corruption blocking. All68 focused completion/reward/import cases passed locally in18.82s (427 deselected); syntax passed. Existing real-Mongo suite imports these functions:5 new checkpoint cases collected out of202. Local execution used mocked MongoDB and fresh invocations, not an OS-process restart or live Mongo service.

Prior c57f2eea passed application49159791370, iOS49159791342 and Android49159791373. New exact-head checks must be assessed separately. No worker loop, startup hook, cadence, lease, production collection migration or cleanup activation was introduced. Next gates: real-Mongo process-loss acceptance, bounded worker invocation/error reporting in existing backend infrastructure, stable game identity and admission/retention before live gameplay recovery. Main-game host/database/rollback and signed-device/provider evidence remain unverified; App Store resubmission is not supported.


### Cleanup process-exit acceptance and iOS resolution failure — December 13, 2026

Added three real-Mongo acceptance cases to the existing account-deletion Mongo suite. Each launches a separate interpreter against the fixture's exact disposable loopback URI and random test database, abruptly exits with os._exit(73) after a committed cleanup write, before checkpoint write, or after committed checkpoint write, then starts a new interpreter to resume. Assertions cover persisted revision, reference redaction, successful new checkpoint, unchanged surviving participant and XP, and no recreated account. Child environment excludes inherited app credentials; the child validates both URI and test database naming. Existing fixture owns test-database cleanup; each subprocess has a 30-second timeout. No process or production worker is activated outside tests.

Parent and embedded-child Python syntax passed. Local pytest collected three cases and skipped all three because RMC_TEST_MONGO_URL is absent; this is not process-restart success evidence. Existing PR validation runs this suite with its disposable Mongo7 service and the exact accepted URI; no new workflow or service was added. Exact-head hosted execution must verify these cases.

Prior0fe367a0 application49165707413 and Android49165707525 passed. iOS49165707399 failed in Build and sync locked frontend. Job151244617719 logs show frontend build and asset copy succeeded, then cap sync's pod install could not find RevenueCat (=5.50.0) required by PurchasesHybridCommon. Native archive/package/upload steps were skipped. This is dependency resolution, not a signing failure. Package purchases-capacitor is pinned11.3.0, but the tree has no Podfile.lock. The workflow's pod install --repo-update occurs in the later archive step, which was never reached. No root-cause assertion about CDN availability or version validity is made; no blind rerun, SDK downgrade, source override or lockfile fabrication was attempted. Next investigate the official required podspec and source refresh ordering before a targeted repair.

Main-game deployment/database/rollback and signed-device/provider release evidence remain unverified; no resubmission readiness. Cleanup invocation/error reporting, gameplay identity/admission/retention and actual-route concurrency acceptance remain integration gates.


### Explicit bounded cleanup command — December 13, 2026

Added `python -m backend.completion_cleanup_command --execute --limit N` as an operator entry point for one authorized batch. It requires explicit execution and limit1–100; uses MONGO_URL/DB_NAME without loading .env; rejects missing/invalid application database names and admin/local/config before access. An operator must independently verify app database identity and authorization before invocation. No production command was run.

The command uses the durable checkpoint helper with a30-second coroutine deadline and bounded connection/socket timeouts, always closes the created client, and returns only status/counts/pass-complete. Cursor, participant identifiers and connection details are excluded. Exit codes:0 checkpointed,2 checkpoint conflict,3 corrupt records blocking progress,1 unverified failure. On unknown acknowledgment/timeout, it does not claim rollback or automatically retry; the next explicit invocation must read durable state. No startup hook, worker loop, cadence, service, deployment or award replay is added.

Eleven command cases cover result/exit-code mapping, redacted exception and timeout handling, closing clients, invalid invocation before I/O, and actual one-record helper execution with an untouched next record and persisted cursor. All79 focused completion/reward/import cases passed locally in18.32s; syntax passed. The actual-helper command case is imported into existing real-Mongo acceptance; hosted execution remains required. Local execution uses mocked MongoDB.

Prior32bd46c6 application49172165834, Android49172165821 and iOS49172165830 all passed. Application job151265248391 reports successful backend Mongo acceptance and real-API/browser/Apple remediation stages. Its detailed log fetch failed with Transport closed; individual subprocess case output/no-skip evidence was not separately retrieved. The iOS missing RevenueCat specification failure did not recur with unchanged dependency configuration; this does not establish its original root cause. SDK versions and pod sources remain unchanged.

Next validate the command on disposable real Mongo, then integrate controlled invocation/error reporting with existing backend lifecycle once database identity/rollback is verified. Stable gameplay completion identity/admission/retention and actual-route recovery/concurrency defects remain open. No main-game deployment, signed-device acceptance or App Store resubmission readiness is established.


### Cleanup command test event-loop repair — December 13, 2026

Candidate49c1861f application49178371683 failed at step26 (rules/privacy/concurrency/persistence); step27 real-API/Mongo browser acceptance was skipped. iOS49178371748 and Android49178371775 passed. Job151285098115 log retrieval again returned Transport closed, so its exact failing assertion remains unavailable. No unchanged rerun was dispatched.

Inspection of the exact step's pytest inputs identified a concrete defect in its new imported command test: setup, command.main and verification each used separate asyncio.run loops while sharing the fixture's Motor client. A synthetic loopback-port1 probe with real Motor reproduced ServerSelectionTimeoutError on first access followed by RuntimeError: Event loop is closed on the second loop, without accessing production. Adding explicit loop ownership to the mock-backed command test reproduced its failure (CLI result1 instead of0). This demonstrates the test defect, not independent proof that it was the only hosted failure.

The acceptance test now seeds, awaits command.run_batch, and verifies persisted state in one asyncio.run. It retains a loop-ownership guard so mocked Mongo no longer hides this mistake. It still verifies exact redacted result, client closure, one-record write scope and durable cursor/revision. CLI parsing and exit-code tests remain separate. No application runtime or cleanup command implementation changed.

All79 focused completion/reward/import cases passed locally in18.63s (427 deselected), syntax passed. Existing real-Mongo suite still collects the command test (1/206). Local verification uses mocked Mongo plus the isolated real-driver loop probe, not a live Mongo acceptance run. Exact-head hosted step26 and skipped step27 must now pass before closing this failure. Main-game deployment/database/rollback, signed-device/provider evidence and live gameplay recovery remain unresolved.


### Collision-safe battle identity — December 13, 2026

Both create and rematch previously assigned a truncated six-character UUID directly into _battle_rooms, allowing a code collision to overwrite an existing game. A shared allocator now checks occupied codes and tries at most eight UUIDs, returning503 without changing rooms if all collide. Allocation and insertion contain no intervening await, preserving process-local atomicity. New rooms retain the full server-issued UUID as private completion_id; public room responses omit it. Rematches get a new identity, while repeated requests return the same rematch and preserve its identity. Existing live rooms are not assigned invented historical completion identities.

Five new handler cases force collisions for create/rematch, exhaustion without mutation/broadcast, stable retry, and distinct private identity. Existing rematch AST acceptance now loads the allocator and uses a real UUID fixture. All15 targeted collision/rematch cases passed in2.34s; the full backend HTTP suite passed511 cases in182.11s. Syntax passed. New cases imported into the existing real-Mongo suite (5/211 collected); local execution uses mocked Mongo. No production player/data access.

Prior1f7d6f8e application49184812066, iOS49184812171 and Android49184812092 passed. Application job151305864888 specifically shows step26 and step27 successful, confirming recovery of the previously failing stage after the test lifecycle repair. New exact-head validation is separate.

This removes an actual room-overwrite path and establishes process-local game identity only. Rooms and UUIDs are still in memory; durable game/outcome persistence, admission/retention, and live reward recovery integration remain open. No production deployment, worker activation, DB migration or signing/store submission occurred. Main-game host/database/rollback and signed-device/provider release evidence remain unverified.
