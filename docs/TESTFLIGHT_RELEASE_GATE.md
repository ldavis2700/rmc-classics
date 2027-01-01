# RMC Classics TestFlight release gate

Signed RMC Classics releases use Codemagic's manually started `ios-testflight`
workflow. Repository pushes and tags do not start that signed workflow. The
manually dispatched GitHub `iOS Build & Upload to TestFlight` workflow is a
fallback and enforces the same current-main and monetization preflight gates.

## Protected Codemagic configuration

The Codemagic app must retain:

- App Store Connect integration: `RMC ASC Key`
- protected variable group: `rmc_release`
- `APP_STORE_APPLE_ID`: the real numeric App Store Connect app ID
- `REACT_APP_REVENUECAT_IOS_KEY`: the iOS public SDK key
- App Store signing access for bundle ID `com.rmcclassics.app`

Do not commit signing keys, private RevenueCat keys, or App Store credentials.

If the GitHub fallback is used, configure the equivalent repository Actions
secrets, including `APP_STORE_APPLE_ID` and `REACT_APP_REVENUECAT_IOS_KEY`.
Repository pushes and tags do not start the GitHub fallback. A manual dispatch
must explicitly confirm the TestFlight upload. That workflow validates every
named secret before installing dependencies and
injects the public RevenueCat key into the web build. It also retains a
`RMC-Classics-release-source` receipt alongside the IPA artifact. The
signed-IPA verification receipt uses an `always()` upload guard so
certificate, profile, version, and checksum evidence survives a later
TestFlight upload failure.

Before treating that receipt as evidence, download
`release-ipa-metadata.txt` and `release-ipa-metadata.txt.sha256` from the same
workflow run and verify the receipt itself:

```sh
shasum -a 256 -c release-ipa-metadata.txt.sha256
```

Proceed only when the command prints `release-ipa-metadata.txt: OK`; then bind
every critical field to the exact candidate and App Store record: `repository`,
`commit`, `app_store_apple_id`, `bundle_id`, `version`,
`reviewed_marketing_version`, `build_number`, `reserved_build_number`,
`profile_application_identifier`, `profile_top_level_team_identifier`,
`signed_application_identifier`, `signed_team_identifier`, `signing_authority`,
`signing_certificate_not_after`, `certificate_minimum_validity_days`,
`profile_certificate_sha256`, `profile_uuid`, `profile_name`,
`signed_get_task_allow`, `profile_get_task_allow`,
`profile_beta_reports_active`, `profile_expiration`,
`profile_minimum_validity_days`, `artifact`, and the lane-specific `sha256` or
`ipa_sha256`. A missing, mismatched, expired, or unexpected value—or a missing
or mismatched sidecar—invalidates the candidate.

## Required release checks

Before a signed build can continue, the workflow verifies:

1. its checked-out commit exactly equals current `origin/main`
2. the App Store app ID is a valid non-placeholder number
3. the RevenueCat iOS public SDK key is present
4. signing files can be fetched from the configured App Store Connect integration
5. the deployed release endpoints pass `scripts/verify_release_endpoints.py --match-backend-source`
6. the web bundle, Capacitor sync, CocoaPods install, and signed IPA build succeed

The current-main comparison runs first, followed by release-configuration validation, before dependency installation or the scripted signing/upload steps. Missing configuration reports variable names and the `rmc_release` group without printing values. Codemagic may perform its own signing setup before custom scripts.

If configuration validation fails, open the RMC Classics app's Codemagic environment variables and configure both values in the imported `rmc_release` group. Obtain the numeric Apple ID from **App Store Connect → RMC Classics → App Information**; it is not the bundle ID, Apple login, or API key ID. The RevenueCat value must be the **public iOS SDK key**, never a private/server key. Do not restart builds until configuration has been corrected. Presence/format checks do not prove the ID belongs to this app or that purchases work; signed build and sandbox purchase evidence are still required.

## Release sequence

1. Confirm the candidate incorporates all intended corrections and passes hosted
   PR, Android and unsigned iOS checks; then merge under the applicable review gates.
2. Identify the actual main-game hosting projects and database binding. Record
   compatible frontend/backend revisions, data-preservation/backup evidence and
   rollback identifiers; deploy the compatible pair using the verified provider.
   A founding-pilot Vercel preview or deployment check is insufficient.
3. Verify the deployed API/game metadata and direct privacy/terms/support routes.
   Run `python3 scripts/verify_release_endpoints.py --origin https://rmcclassics.com --match-backend-source`.
   This verifies availability and matching backend source, not provider provenance
   or signed-device functionality.
   Do not proceed through signing while the deployed endpoint gate fails.
4. With signed-build/upload authorization and verified App Store configuration,
   manually select current `main` in Codemagic and start `ios-testflight`;
   repository pushes and tags are intentionally ignored for this workflow.
5. Confirm **Verify release source is current main** and every remaining step
   succeeds, and independently confirm the processed build appears in TestFlight.
6. Retain `release-source.txt`, `release-ipa-metadata.txt`, and
   `release-ipa-metadata.txt.sha256` from the same run. Verify the receipt sidecar
   and bind every recorded identity field to the candidate and App Store record.
7. Test that exact signed build against the recorded deployed backend: login,
   invitations, concurrent rematch, native sharing, privacy routing, Game Center,
   safety/account deletion, sandbox purchase and restore. Record actual device
   results, candidate screenshots/recording and IAP/version association.
8. Assess resubmission readiness from those receipts. Submission to Apple remains
   a separate authorized action; preparing this checklist does not submit the app.

## Account-deletion device acceptance — December 1, 2026

The CI baseline [b504d57](https://github.com/ldavis2700/rmc-classics/commit/b504d57dbd1d8b1c1e77f49b2f0733fb1e08a4cb)
passed compiled-browser deletion consent, failure/retry, navigation-exit and
lost-response recovery in [run46809597412](https://github.com/ldavis2700/rmc-classics/actions/runs/46809597412).
The retained iOS archive is unsigned. These results do not complete the device
checks below or establish deletion against the production database.

Use a newly created disposable test account on the exact authorized signed
candidate and verified compatible backend. Never delete the standing Apple
reviewer account, an owner account, or an existing customer's account. Record the
IPA checksum, version/build, processed TestFlight build ID, device/OS, frontend
and backend deployment IDs, timestamp, and redacted evidence in PR59/HAE-12.
Do not put passwords, tokens or account email addresses in public receipts.

| Scenario | Acceptance and evidence |
| --- | --- |
| Consent and cancellation | Empty/incorrect DELETE confirmation or missing current password prevents submission. Dismissing the final prompt sends no deletion request and leaves the account usable. |
| Confirmed success | Current password, DELETE and final confirmation lead to one successful deletion, a success message and sign-out. Relaunch must not restore the deleted account. Verify authorized backend deletion evidence and the documented retention rules; lack of a visible profile alone is insufficient. |
| Navigate away while pending | If the user leaves Account Settings, a late response must not redirect the new screen or display a stale deletion toast. Confirmed success still invalidates that account's session. |
| Lost response or timeout | The app says "Unable to confirm account deletion. Reload to check your account before trying again." It must not claim success or automatically repeat deletion. Reopen/reload to check current account state before any new explicitly confirmed attempt. |
| Recovery and isolation | Revoked credentials clear when the backend rejects the refreshed session; later relaunch does not restore them. A different signed-in account and unrelated account/game/purchase records remain unaffected. |
| Switch accounts with a filled deletion form | On isolated disposable accounts A and B, fill A's password and DELETE confirmation, then switch to B. Both inputs must be empty, deletion disabled, and B's identity visible. A same-account profile refresh must not clear newly entered current-account values. Never reuse a real user's password or reviewer account. |
| Switch accounts while deletion is pending | Use an authorized isolated delayed-response fixture. Switch A → B while A's explicitly confirmed deletion is pending, then settle A's request as success, failure and rejection in separate cases. B must receive no stale toast/navigation, credential fields or duplicate deletion dispatch. Independently reconcile A's backend outcome; a suppressed UI callback does not undo an accepted deletion. |


Do not induce outages, delay provider traffic or inject failures into production.
Exercise controlled response loss, server errors and delayed navigation only on
an authorized isolated backend with disposable data. Record that environment
separately; isolated fault-injection results do not substitute for ordinary
signed-device acceptance against the verified deployed release.

An HTTP401 establishes invalid credentials, not by itself proof of permanent
deletion: expired credentials can also return401. The CI lost-response scenario
independently observes the real deletion's successful backend response before
dropping the browser acknowledgement. For device evidence, reconcile the
authorized backend result and retained-data policy before recording deletion as
complete. If the operation's outcome is unresolved, retain that status and do not
blindly retry or interpret an error as proof that nothing was deleted.

## Native integration evidence — November 18, 2026

PR #57 head `70e48dc78e687c27373ec62d205a9094a5472201` is an ancestor of PR #58
candidate `4ca9a4b28774ff3028f4cc69c6dc5e56858b48fa`. Verify with:

```sh
git merge-base --is-ancestor 70e48dc78e687c27373ec62d205a9094a5472201 4ca9a4b28774ff3028f4cc69c6dc5e56858b48fa
```

The candidate retains the current-main/configuration checks, RevenueCat key
injection, lockfile, Android setup and native signing verification. Later changes
add deployed-endpoint gating and pinned Xcode/CocoaPods/Fastlane startup checks.
Do not reapply an older native branch over these later safeguards.

Exact-candidate hosted results:

- [PR validation](https://github.com/ldavis2700/rmc-classics/actions/runs/44357078561): passed, including production-bundle/API/MongoDB browser checks.
- [Android readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/44357078357): passed.
- [iOS readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/44357078505): passed, including locked frontend sync, tool startup and unsigned native archive.

The unsigned readiness receipt records the compiled app's version/build number,
source tree, workflow run/attempt, bundle identifier, toolchain versions and
native API origin. Versions come from the archived app's Info.plist, not a
planned App Store version. This historical run retained only the executable checksum. Later candidate
`29de5ea8bf86eadd9463d3375d47e265fb730fce` retains the unsigned archive for
inspection (see the privacy evidence below), not signed distribution. Production, signed-device
and TestFlight flags remain false; a configured API origin is not a live check.

The iOS workflow explicitly sets `CODE_SIGNING_ALLOWED=NO` and rejects signed
output. Its readiness receipt is not a signed IPA, TestFlight upload, device test
or App Store approval. These results apply to the named commit; rerun applicable
checks after candidate changes. Production rollout and signed-device evidence
remain separate gates.

A stale manual selection must be replaced with current `main`; it must not be forced past the gate.

## Backend source identity

### Frontend artifact verification

`npm run build` also writes `frontend/build/rmc-release.json`, recording SHA-256
hashes of the completed HTML, JavaScript and CSS assets. Retain this manifest
with the exact web deployment artifact and its provider deployment/commit record.
Successful PR validation retains `rmc-web-evidence-<candidate>` for 14 days:
the tested `frontend-build.tar.gz`, `rmc-release.json`, source receipt and
`SHA256SUMS`. Verify `sha256sum -c SHA256SUMS` before using the downloaded files.
The receipt records both candidate and actual checkout/tree because pull-request
CI can test a synthetic merge commit. This artifact uses same-origin API routing
and is isolated CI evidence, not a signed native build or approved production
deployment. Check the recorded source tree, runtime configuration and full
deployment/rollback gates before any use beyond validation. Preserve the artifact
through the actual deployment provider when releasing; CI retention is finite.
After deploying that artifact, run:

```sh
python3 scripts/verify_frontend_release.py --origin https://rmcclassics.com --manifest frontend/build/rmc-release.json
```

The verifier compares the deployed manifest and independently downloads/hashes
every listed asset. Missing/stale assets, pilot HTML fallbacks, unsafe paths,
redirects and unavailable responses cannot pass. Use the retained deployed-web
artifact manifest, not a rebuild with different native/web configuration.
This complements the backend source check; it does not prove provider provenance,
database health, runtime configuration correctness, or signed-device acceptance.
Images/media are outside this manifest's scope and still require visual checks.

Both signed-build lanes require `/api/release` to return the same SHA-256
fingerprint as the candidate checkout. The API captures its fingerprint at process
startup from runtime Python files and `requirements.txt`; it excludes tests,
bytecode, `.env`, database contents and credentials. Missing identity, an older
backend, HTML fallback or a mismatched digest blocks signing. A documentation-only
commit does not require redeploying identical backend source.

The digest is a diagnostic source match, not a signed attestation. Independently
record provider deployment IDs/commits, frontend artifact identity, installed
dependencies, database binding, backup and rollback before release. The endpoint
does not establish database health, frontend compatibility, signing, purchases or
device acceptance. Keep `resubmission_ready` and `provider_provenance_verified`
false until those separate evidence gates are satisfied.

## Overlapping release jobs and retries

The GitHub concurrency group serializes only this repository's GitHub signed
workflow. It does not lock Codemagic, local uploads or App Store Connect.
Both release paths read a latest build number and select the next number.
The existing `reserved_build_number` receipt field and
`reserved-build-number.txt` are records of that local selection, **not an atomic
provider reservation**. Two jobs that read N before either upload becomes visible
can both select N+1. No collision was observed in production; this is a verified
gap in the source-level coordination.

Before any authorized signed release, the connected operator must:

1. Inspect both providers' current queued/running signed jobs and unresolved
   upload attempts for this app. Use one release provider for the attempt and
   record its run ID, source commit and chosen number in the canonical receipt.
   If either provider's state is inaccessible, do not infer that it is idle.
2. Do not start the fallback while Codemagic is queued/running, uploading or
   awaiting reconciliation, or vice versa. The same applies to overlapping
   Codemagic starts. Do not cancel an upload merely to switch providers.
3. After a timeout, cancellation or ambiguous upload result, inspect App Store
   Connect for the app/version/build and processing state before retrying.
   A successful transport response alone does not prove processed TestFlight
   availability. A failed client response does not prove Apple received nothing.
4. If that exact build is already present, reconcile its candidate/receipt and
   processing state. Do not upload it again or label it successful without that
   evidence. If a new authorized build is necessary, reread the latest provider
   state and rebuild with the newly selected number; never edit an existing IPA
   or its receipt to relabel it.

These are release-operation checks, not new owner-only work. They reduce
operational overlap but do not create a distributed lock. Automated concurrent
signed releases remain unsupported until a shared atomic allocator/lock is
implemented and tested across both providers. A late pre-upload read alone would
still have a race and must not be described as a fix.


## Privacy disclosure reconciliation — November 19, 2026

Source audited: `29de5ea8bf86eadd9463d3375d47e265fb730fce`.
This is a source and retained-artifact audit, not a live data-flow measurement
or a completed App Store privacy questionnaire.

The three hosted checks for that candidate passed:
[PR validation](https://github.com/ldavis2700/rmc-classics/actions/runs/44687479958),
[iOS readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/44687480157),
and [Android readiness](https://github.com/ldavis2700/rmc-classics/actions/runs/44687480063).
The [independent archive receipt](https://github.com/ldavis2700/rmc-classics/pull/59#issuecomment-7032376901)
confirms the app and CapacitorPreferences framework both contain the
UserDefaults/CA92.1 declaration. Artifact `14607397177` expires December 4,
2026 at 06:29:14 UTC. Provider ZIP SHA-256:
`4c33f2cc87e6d4cd466a7869c0ce404fc038395f3f845447cf913f9a9933c557`.
Preserve this distinction: required-reason declarations explain API use;
they do not establish complete app data-collection disclosures.

| Source evidence | Remaining release acceptance |
| --- | --- |
| `frontend/src/lib/iap.js` configures RevenueCat and calls logIn with the signed-in user's stable appUserID. `backend/server.py` queries the subscriber by that ID and records transaction IDs in the user's processed_iap field. | Reconcile account-linked identifiers and purchase history in the app-level privacy disclosures and actual App Store Connect answers. Do not copy a vendor manifest's unlinked-data flag as proof that this app's purchase data is unlinked. Verify provider configuration and runtime behavior before finalizing answers. |
| `frontend/src/pages/Legal.jsx` names RevenueCat but does not explicitly list the account-linked purchase/transaction data in What we collect. | Add an accurate, source-supported explanation of purchase verification and account linkage to the canonical policy, then verify the deployed and native views show that policy. No store answer has been changed by this audit. |
| `frontend/public/privacy.html` is a separate static policy mentioning possible Firebase analytics; `frontend/src/App.js` renders Legal.jsx at /privacy. The static file lacks the detailed account deletion, online-table and purchase-provider content in Legal.jsx. | Determine which URLs are used by the actual hosting provider and App Store record. Reconcile the static and routed policies, retaining a usable direct public route. Do not infer the deployed response from source files alone. |
| Legal.jsx asserts MongoDB encryption at rest and names MongoDB Atlas and Cloudflare. Current main-game provider/database provenance is unverified. | Verify those infrastructure claims against the actual main-game configuration before publication. Repository assertions and the founding-pilot preview are not evidence of production encryption or provider identity. |

Next independent work is policy-content/routing reconciliation and verification
of the actual provider/store configuration. Complete privacy questionnaire and
signed-device acceptance remain separate release gates. Do not infer no data
collection, no tracking, or Apple approval from successful compilation or the
absence of an API name in a binary-string search.

### Source reconciliation follow-up — December 1, 2026

The November19 table above is historical evidence, not a current list of all
unfixed source issues. On candidate f91384b, Legal.jsx and privacy.html both
already describe account-linked RevenueCat transactions and PostHog/optional
Google Analytics. Legal.jsx no longer asserts MongoDB Atlas, Cloudflare or
encryption-at-rest provider configuration. Those source corrections do not
verify infrastructure, deployed content or App Store privacy answers.

The remaining static-page omission found in this review was concrete:
privacy.html lacked the routed policy's online-table data/retention description,
permanent in-app account-deletion path, limited retained-record explanation and
support/export contact. These sections are now aligned with Legal.jsx. The
standalone file remains a separately maintained page; this is not full policy
deduplication or proof that the hosting provider serves it.

Before release, identify the exact privacy URL in App Store Connect and the
verified hosting routes. Check both /privacy and /privacy.html if exposed,
including fresh direct navigation, native presentation and support links.
Reconcile the complete served policy and actual data flows with store disclosures.
Source alignment does not establish no tracking, a particular age rating,
production retention execution, support response times or Apple acceptance.

### Google Analytics navigation acceptance — November 20, 2026

The optional GA helper now supplies category-only reporting URLs, an empty
referrer and a fixed title on initialization, explicit events and manual pageviews.
It queues configuration before loading the SDK and disables config-triggered
pageviews. These are source safeguards, not proof of actual provider traffic.

Before enabling GA on a release candidate, inspect the exact web data stream and
verify Enhanced Measurement history-based pageviews are disabled. Google's
[pageview documentation](https://developers.google.com/analytics/devguides/collection/ga4/views)
explicitly says `send_page_view: false` does not disable those history events.
In an authorized isolated environment, inspect actual outbound requests after
initial navigation, history changes, purchase/restore events and sharing using
synthetic room IDs, query strings, fragments and referrers. Confirm private values
are absent and each intended pageview is counted once. Record stream settings,
candidate SHA, SDK version and sanitized request evidence; do not send real user
information or treat local SDK stubs as transport verification. Browser identifiers,
consent behavior and other provider-added metadata need their own review.

## Forward compatibility and age-rating evidence — December 7, 2026

Keep this work on PR #59 and HAE-12; it is not a separate release. The existing
Podfile requires iOS 15.0. Candidate `25f93f1` still had four project/target Debug
and Release settings at 14.0; its unsigned build 47943984450 actually invoked
App's Swift compiler and LaunchScreen storyboard compilation with a 14.0 target.
The project settings are now aligned to 15.0. This raises the app's declared
minimum deployment target and must be checked on the resulting archive; source
alignment alone is not proof of its effective MinimumOSVersion or device support.

For the next authorized archive, inspect the app Info.plist MinimumOSVersion,
DTSDKName/DTSDKBuild, compiled binary platform/minimum-OS metadata, and the
UILaunchStoryboardName value and corresponding bundled storyboard. Bind those
observations to the exact candidate and archive checksum. The prior build log
shows a compiled LaunchScreen.storyboardc, not validation of a new signed build.
Do not infer an SDK version from the runner's Xcode inventory or a YAML pin.

[Apple's submission requirements](https://developer.apple.com/app-store/submitting/)
state that April 2027 uploads require iOS/iPadOS SDK 27 or later and target iOS 15
or later. This future SDK requirement is not an extra gate on uploads under
current requirements. Xcode 26.5 remains pinned; no provider toolchain setting
has been changed. For an April-or-later submission, prepare the preflight on this same release path and run it only with an authorized,
already-budgeted Xcode 27 environment and upload off, then validate the intended
signed candidate. Do not launch a paid build, change toolchains or publish just
to gather this evidence. Preserve every normal signing, backend and upload gate.

[Apple's age-rating update](https://developer.apple.com/news/?id=yxkh08us)
requires Shared Location and Dating and Relationships declarations with an update
submission or questionnaire change, and for all apps by January 12, 2027.
During the existing authenticated RMC App Information pass, inspect the saved
answers and reviewer-visible release behavior. Record the app/version, feature
evidence, current answers and any proposed correction in HAE-12 before saving.
Do not infer either answer from generic messaging, AI usage or a game category.
No questionnaire answer has been verified or changed by this source update.

## First consumable and refund acceptance — December 25, 2026

Before activating paid Streak Freeze credits or treating a sandbox result as release
evidence, verify the app-specific Apple server-notification destination and
RevenueCat In-App Purchase Key configuration through their authenticated
provider views. Record only configuration presence, destination identity, and
redacted evidence; never copy or export private keys. Confirm whether
`rmc.freeze.pack5` is the first consumable of its IAP type. If it is, include
that IAP with a new app version for App Review, following
[Apple's first-IAP submission requirement](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-in-app-purchase/).

Run the existing sandbox-only acceptance procedure on an isolated test account
and exact candidate/backend pair. It must demonstrate:

1. One valid five-credit purchase grants exactly five credits.
2. Duplicate notifications, retries and replay do not grant duplicate credits.
3. Remaining credits stay associated with the same account after reinstall and
   sign-in on another device.
4. An approved sandbox refund/revocation is reconciled according to the
   documented balance policy; replaying that event is idempotent.
5. Gross purchases, refunds, processor/platform fees, pending proceeds, settled
   payouts and confirmed bank receipts are recorded separately.

Before paid activation, document the refund/revocation behavior for already-spent
credits, including whether the balance may become negative and how subsequent
purchases or play are handled. This is a product/accounting policy decision;
do not invent it from provider defaults. If the behavior cannot be established
without an owner decision, keep paid activation disabled and surface that one
decision with the verified alternatives.

Do not make production purchases/refunds, change provider notification or key
settings, or treat sandbox events as revenue. A green CI job or successful
unsigned archive does not satisfy any item above.
