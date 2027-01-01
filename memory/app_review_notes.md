# App Store Review Notes — RMC Classics candidate

Updated December 1, 2026. Preparation only: **not ready to paste or submit** until
all evidence gates below pass for the selected signed build and deployed backend.
This replaces the legacy 14-game draft and its unverified seeded-account claims.
Never put reviewer passwords in this repository; enter fresh, verified credentials
only in the private App Store Connect App Review Information fields.

## Candidate facts checked against source

- The catalog contains 15 games: Memory Match, Snakes & Ladders, Connect Four,
  Checkers, Rock Paper Scissors, Crazy Eights, Chess, Wild Cards, Ludo, Word Tiles,
  Dominoes, Spades, Go Fish, Old Maid and Tumble Tower.
- Dominoes supports computer play and two-player online tables. Spades supports
  computer play and four-player partnership tables. Public tables need real players;
  private invitations allow coordinated testing. Online XP/profile leaderboard
  awards are not included; online results remain at the table.
- Spades has no native Game Center leaderboard ID. Do not promise that every game
  submits a native score. Provisioning and device verification remain separate.
- Account Settings requires the current password, typing DELETE and a final
  confirmation before permanent deletion. Use disposable test accounts for this;
  preserve the standing Apple reviewer account. If the response is lost or times
  out, the app reports that deletion cannot be confirmed and advises reloading
  to check the account before retrying. This is not a confirmed deletion result.
- The existing consumable identifier is `rmc.freeze.pack5`. Confirm localized
  store price and availability on the selected build; do not hardcode an old price.

Source: `frontend/src/lib/games.js`, `frontend/src/lib/gameCenter.js`,
`frontend/src/pages/AccountSettings.jsx`, `frontend/src/lib/iap.js`,
`docs/DOMINOES_SPADES.md`.

## Release evidence required before completing review fields

| Requirement | Evidence to record privately or in the release receipt |
| --- | --- |
| Candidate identity | Commit, IPA hash, bundle `com.rmcclassics.app`, version/build and processed App Store Connect build ID |
| Compatible production rollout | Actual hosting project, database binding/backup, backend/frontend revisions and rollback IDs; founding-pilot preview is insufficient |
| Public legal routes | Successful HTTPS content checks for `/privacy` and `/terms`, including direct navigation and no home-page fallback |
| Reviewer access | Fresh production login on the selected signed build, current Terms acceptance and a restricted reviewer account; no assumed seeded credentials |
| Sharing and rematches | Native share sheet/public invite, signed-out invite → login → same battle, concurrent rematch requests create one successor |
| Social safety | Terms acceptance, Report, Block with immediate removal, and password-confirmed permanent deletion on a disposable account |
| Purchases | Sandbox purchase fulfillment exactly once, account-switch isolation and restore without duplicate credit; record observed consumable behavior without promising replenishment |
| IAP submission | `rmc.freeze.pack5` review metadata/screenshot and association with the selected version verified in App Store Connect |
| Visual evidence | Screenshots from the actual candidate/device sizes, correct 15-game catalog, reviewer recording covering safety, sharing and deletion |
| Disclosures | Privacy labels, public policy and actual collected/account-linked data reconciled; do not call account-linked gameplay anonymous |

Use the account-deletion device acceptance section in
`docs/TESTFLIGHT_RELEASE_GATE.md` for cancellation, success, navigation-exit and
uncertain-response recovery. Its CI evidence is not signed-device acceptance;
record backend confirmation rather than inferring deletion solely from HTTP401.

Retain the original review requirements in `docs/APPLE_REVIEW_2026-08-20.md`.
The historical build-14 reference is not a current build-number authority: query
App Store Connect and use the guarded release lane's monotonic build number.

## Reviewer note draft — complete only after the evidence above exists

> RMC CLASSICS contains 15 classic games, including Dominoes and Spades with
> computer play and online tables. Online Dominoes requires two players and
> partnership Spades requires four; private invitations support coordinated play.
>
> Sign in using the verified credentials in App Review Information. Registration
> and login require acceptance of our current Terms and Privacy Policy. In Friends,
> use Report or Block on a test player. Account Settings provides permanent account
> deletion with the current password, DELETE confirmation and a final prompt.
>
> For invitations, create a Friend Battle, use Share, and open the public invite
> while signed out. After authentication, the invite should return to that battle.
>
> The consumable Streak Freeze 5-Pack uses product ID rmc.freeze.pack5. The purchase
> control is in Profile → Store. Test purchase and restore in Apple's sandbox.
> Online table results do not award profile leaderboard XP, and Spades does not
> currently submit scores to a native Game Center board.

Before use, add the verified version/build, IAP review association and recording
location. Do not say attachments exist, store settings are complete or production
works until separately observed. Put contact details and reviewer credentials in
App Store Connect's private fields. Do not reuse the removed legacy passwords.

## Submission boundary

This document neither submits an app nor authorizes submission. Keep the draft
release gates until native compilation, signing, production acceptance and device
receipts support the candidate. Apple approval is a later, separate result.


## Apple forward-compatibility and age-rating gate — checked December 26, 2026

This section supplements the candidate-specific gates above; it is not an App Store Connect attestation.

### Required age-rating declarations

Apple requires every app to answer the **Shared Location** and **Dating and Relationships** content-descriptor questions by **January 12, 2027**, and requires the answers when submitting an app update or changing the age-rating questionnaire. Determine each answer from the actual RMC feature set and reviewer-visible behavior. Do not infer Shared Location from ordinary game invitations, nor Dating and Relationships from generic messaging or AI. Verify the answers in the authenticated RMC App Store Connect record before saving; do not guess or change the rating without evidence.

### April 2027 upload requirements

For any App Store Connect upload starting April 2027, the iOS candidate must be built with the **iOS 27 SDK or later** and target **iOS 15 or later**. The exact uploaded `.app` must also contain at least one launch-screen configuration key in `Info.plist`: `UILaunchStoryboardName`, `UILaunchStoryboards`, `UILaunchScreen`, or `UILaunchScreens`. An iOS 27 SDK upload without one is rejected with ITMS-90870.

Before an April-or-later submission, use an authorized, already-budgeted Xcode 27+ archive preflight with upload disabled. Inspect the actual archive's SDK, `MinimumOSVersion`, and launch-screen plist key/storyboard payload; then run signed-device acceptance on that same candidate. The December 8, 2026 unsigned archive receipt (iOS 15.0, iOS SDK 26.5, `UILaunchStoryboardName`, storyboard resource present) is historical evidence only and does not satisfy the future SDK requirement or prove the current candidate. Do not change the toolchain, launch a paid build, upload, or alter App Store Connect settings without the applicable authorization.

Official Apple references checked December 26, 2026:
- https://developer.apple.com/help/app-store-connect/release-notes/ (November 19 age-rating update; January 12, 2027 deadline)
- https://developer.apple.com/app-store/submitting/ (April 2027 SDK and deployment-target requirements)
- https://developer.apple.com/documentation/technotes/tn3208-preparing-your-apps-launch-screen-to-meet-app-store-requirements (iOS 27 launch-screen validation)
