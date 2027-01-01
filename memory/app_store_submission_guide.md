# RMC Classics — App Store submission preparation

Updated December 2, 2026. **Preparation only; resubmission readiness is not established.**
Use the existing RMC Classics app record and existing release providers. Do not
create another app, developer membership, RevenueCat project or hosting service
from these instructions. Do not change pricing, purchase plans or submit to Apple.

## Candidate identity and authoritative records

- Bundle ID expected by source: `com.rmcclassics.app`. Verify the numeric Apple
  app ID, team, version and build against the actual App Store Connect record.
- Canonical integration: [PR59](https://github.com/ldavis2700/rmc-classics/pull/59),
  incorporating Dominoes/Spades PR58 and native hardening PR57.
- Follow [TestFlight release gates](../docs/TESTFLIGHT_RELEASE_GATE.md),
  [current reviewer notes](app_review_notes.md) and the
  [original Apple review requirements](../docs/APPLE_REVIEW_2026-08-20.md).
  The August build-14 record is historical, not the next build number.
- Record new evidence and next action in PR59/HAE-12. Distinguish implemented
  source, passing CI, merged code, deployed services and signed-device acceptance.

Expected public URLs are `https://rmcclassics.com`, `/support`, `/privacy`
and `/terms`. Source configuration does not establish that these routes are live
or that they belong to the main game. Verify provider/domain binding, successful
direct navigation and correct content; a200 home-page fallback is insufficient.
Check `/privacy.html` too if exposed. Verify the support inbox without promising
a response time from source copy alone. The founding-pilot Vercel project is not
main-game deployment evidence.

## Release sequence

1. Reconcile current PR59 candidate, hosted checks and applicable review gates.
   Use the existing branch; preserve synchronized frontend/backend changes.
2. Identify the actual main-game frontend/backend projects and database binding.
   Retain compatible revisions, frontend manifest, data continuity/backup and
   rollback identifiers before an authorized rollout.
3. Verify deployed source/content using the commands and scope in the release
   gate. Endpoint fingerprints alone do not prove provider provenance or database
   safety. Reconcile login, invitation return, concurrent rematch, sharing and
   legal routes against the compatible deployed pair.
4. Only with the required signed-build/upload authorization and configuration,
   follow the existing manually started Codemagic lane or approved GitHub
   fallback. Current-main/configuration/endpoint checks must pass. Inspect both
   providers for overlapping or unresolved uploads before starting. Do not bypass
   these checks with an ad hoc Xcode upload or add another Capacitor iOS project.
5. Verify the signed IPA receipt and checksum, identity/profile/certificate fields,
   version/build and independently processed TestFlight record. An unsigned iOS
   archive is not an installable distribution candidate or proof of TestFlight.
6. Run the release gate's physical-device matrix against that exact signed build
   and compatible backend. Include purchases/restore, reminders, rotation/safe
   areas, Game Center where supported, sharing, rematch and safety/deletion.
7. Complete the candidate-specific review packet and reconcile store fields below.
   Assess readiness from evidence. Apple submission remains a separately authorized
   action; this guide does not perform or authorize it.

## Catalog and metadata preparation

The source catalog in [games.js](../frontend/src/lib/games.js) contains15 games:

Memory Match; Snakes & Ladders; Connect Four; Checkers; Rock Paper Scissors;
Crazy Eights; Chess; Wild Cards; Ludo; Word Tiles; Dominoes; Spades; Go Fish;
Old Maid; Tumble Tower.

This is a source count, not proof all modes work on the signed release. Verify
the catalog again when the candidate changes. Do not reuse13-game or14-game copy.

Candidate marketing draft, to review after device acceptance:

> RMC Classics brings15 classic games together, including Chess, Memory Match,
> Ludo, Dominoes, Spades and Tumble Tower. Play computer opponents in supported
> games or coordinate online Dominoes and Spades tables with friends.

Online Dominoes needs two players; partnership Spades needs four. Do not promise
instant matchmaking, a populated community, offline online-multiplayer, automatic
online XP/profile leaderboard awards or a native Spades Game Center board.
Do not claim every game works offline without a mode-by-mode device test.
Use the actual store version when writing release notes, not a fixed “v1.0 launch.”
Review names, subtitle, keywords, categories and all claims before publishing.

## Privacy, rating and compliance fields

Do not copy predetermined questionnaire answers from old notes. Use the current
App Store record and current official guidance when completing fields.

| Field | Evidence needed before choosing an answer |
| --- | --- |
| App Privacy | Inventory actual enabled SDKs, server collection, account linkage, purposes, retention and provider settings. Reconcile with routed and static policies and observed authorized runtime traffic. |
| Purchases and identifiers | RevenueCat receives a stable RMC account ID; purchase/transaction information is account-linked in source. Do not describe it as unlinked from a vendor manifest alone. |
| Gameplay and social data | Account/profile data, scores, friend relationships, online-table state and safety reports need appropriate disclosure review. A UI label is not a data-flow audit. |
| Analytics and advertising | Policy describes PostHog, optional Google Analytics and contextual/opt-in personalized offers. Verify which are enabled, consent and outbound data before asserting “no analytics,” “no advertising” or “no tracking.” Follow the GA transport checks in the release gate. |
| Age rating | Complete the current questionnaire for actual content/social features. Do not prefill all “None” or assume4+. The source Terms require13+ for account creation; that differs from a content rating. Reconcile any public rating claim with verified store state. |
| Encryption/export | Review the actual binary, dependencies and applicable questionnaire/documentation. HTTPS alone does not establish a complete answer or exemption. Escalate only declarations requiring the authorized legal/account owner. |

The policy describes permanent in-app deletion with limited non-identifying
transaction/safety evidence retained for stated purposes, plus support/export
contact. Do not promise deletion of every record or validated production retention
merely because those words appear in source. Provider identity, retention execution
and the exact served policy remain separate evidence checks.

## Purchases and review evidence

Reuse the existing consumable `rmc.freeze.pack5`. Inspect its current metadata,
availability, localized price, App Review screenshot and version association.
Do not create a duplicate product, set an old fixed price or assume propagation
will resolve a configuration error. Keep private keys and reviewer credentials
out of repository files and receipts; use existing protected provider settings.

On the authorized signed candidate, verify purchase fulfillment exactly once,
account-switch isolation and restore without duplicate credit. Record observed
consumable behavior; do not promise restoration of consumed items or assume a
source idempotency guard proves runtime safety. Reconcile provider transaction
evidence with the authorized backend result using redacted receipts.

The original Apple feedback requires Terms/EULA acceptance, Report, Block with
immediate social removal, permanent account deletion and IAP review material.
Use [current reviewer notes](app_review_notes.md) for the candidate packet.
Keep the standing reviewer account intact. Test deletion only on a disposable
account: current password, DELETE and final confirmation. If the response is
lost, record uncertainty and check the account/backend before retrying; never
claim success from a401 alone or automatically repeat deletion. Controlled faults
belong only on an authorized isolated backend, not production.

## Screenshots, video and assets

See [asset provenance](../frontend/appstore-assets/README.md). The28 legacy PNGs
and app-preview.mp4 lack receipts tying them to this candidate and signed device.
They are references, not upload-ready evidence. Inspect dimensions, visible
content and capture provenance before reuse; folder names do not prove a device.

For new authorized browser references, screenshot capture requires
SCREENSHOT_BASE_URL, SCREENSHOT_LOGIN_EMAIL, SCREENSHOT_LOGIN_PASSWORD and a new
SCREENSHOT_OUT_DIR. Guest video capture requires VIDEO_BASE_URL and a new
VIDEO_OUT_DIR: `python3 scripts/generate_video.py`. No default origin/account is
selected. A failed capture produces no completion receipt; do not promote partial
output. Successful browser video is trimmed/scaled/padded reference footage.

The accepted synthetic pipeline fixture proves recording/encoding mechanics.
It is visibly labeled “NOT RMC RELEASE FOOTAGE” and must not enter the store packet.
Browser references, marketing artwork, signed-device screenshots, the IAP review
screenshot and the physical-device remediation recording serve different purposes.
Resolve required display groups/media specifications from the actual App Store
record and current official guidance, then inspect all scenes of the selected
candidate media. A checksum alone does not establish visual correctness.

## Readiness decision

Leave readiness unverified until the canonical receipt links the exact signed
candidate to all of: compatible deployed pair and rollback/DB evidence; working
reviewer access; device safety/deletion/sharing/rematch/purchase checks; correct
public legal routes; reconciled store disclosures; candidate screenshots and
reviewer recording; verified IAP metadata and version association.

Only state that attachments exist after observing them in the intended record.
Do not infer Apple approval, users, revenue or release availability from passing
CI. Review timing and acceptance depend on the provider; no “days to live” promise
is made here. Respond to actual review findings with verified evidence through
the separately authorized submission process.
