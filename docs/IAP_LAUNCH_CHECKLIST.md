# Streak Freeze Revenue Launch Checklist

This checklist defines evidence required before activating the **Streak Freeze 5-Pack**. It does not authorize purchases, refunds, provider configuration, paid plans, build/upload, financial changes or submission. Never commit live credentials to GitHub.

## Current evidence — December 7, 2026

Source reviewed: `95c75e3023f0f14a620f0f9bc8753ab5d7a20dd8` on draft PR #59. `/api/iap/webhook` grants credits only for `INITIAL_PURCHASE` and `NON_RENEWING_PURCHASE` of `rmc.freeze.pack5`; other events are recorded without a balance adjustment. Its event record does not preserve transaction ID, environment or cancellation reason. This is a source-level refund/reconciliation gap, not evidence of a live refund failure. Paid activation remains blocked until an approved balance policy is implemented and verified, including replay and out-of-order events.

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

## Launch gate

The channel is ready for customers only when every item above passes. Existing purchase verification does not establish refund handling, provider event delivery, signed-device readiness or proceeds. Every missing item remains unverified; this document does not activate or submit the product.

## Official references

Checked December 7, 2026:

- [Apple: submit an In-App Purchase](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-in-app-purchase/)
- [Apple: internal testers and internal-only build restrictions](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers)
- [RevenueCat: refund detection and app-specific configuration](https://www.revenuecat.com/docs/subscription-guidance/refunds)
- [RevenueCat: event types and cancellation reasons](https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields)
