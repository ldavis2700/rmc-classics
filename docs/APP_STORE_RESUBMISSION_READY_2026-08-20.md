# RMC Classics — App Store Resubmission Readiness

Date: 2026-08-20

> Historical remediation checklist, not a current readiness attestation. For the
> 15-game candidate, use `memory/app_review_notes.md` and current signed-build /
> deployed-backend evidence. Build 14 is historical; query current store state.

## Code remediation completed

The current `main` codebase addresses the Apple review blockers identified in the latest review:

- **Guideline 1.2 — User Generated Content / social safety**
  - Registration and login require explicit acceptance of the current Terms of Use and Privacy Policy.
  - Acceptance is versioned and stored server-side; legacy sessions without current consent must re-authenticate and accept before using authenticated features.
  - Player/friend surfaces provide **Report** and **Block** actions.
  - Blocking immediately removes the blocked player from the user's friends/social surface.
  - Report and block events are recorded for developer moderation.
- **Battle invitation and reviewer flow**
  - Native iPhone sharing uses the installed iOS share sheet and a public `https://rmcclassics.com/battle/...` link.
  - Canceling the share sheet exits quietly; genuine share failures fall back to copying the invite instead of showing a false cancellation error.
  - Invite recipients return to the exact battle after login or account creation instead of being diverted to a profile/library page.
- **Guideline 5.1.1(v) — Account deletion**
  - Signed-in users have an in-app **Permanently delete account** flow under Account Settings.
  - The flow requires the current password, typing `DELETE`, and a final confirmation.
  - The authenticated backend permanently removes the user account and associated account-linked data.
- **Guideline 2.1(b) — In-App Purchase submission**
  - Existing consumable product ID remains `rmc.freeze.pack5`.
  - Server-side purchase fulfillment remains protected against duplicate crediting.
  - The release lane now automatically selects a build number newer than the latest TestFlight build for version 1.0.

## Required App Store Connect completion gate

These are App Store Connect / physical-device evidence steps and cannot be satisfied by source-code changes alone:

1. Open the existing consumable IAP **`rmc.freeze.pack5`** in App Store Connect.
2. Confirm its metadata is complete and add Apple's required **App Review screenshot** showing where the Streak Freeze purchase appears in the app (Profile → Store).
3. Attach/submit the IAP with the RMC Classics 1.0 app version as required by App Store Connect.
4. Upload a **new binary newer than build 14**. The Fastlane release lane now retrieves the latest TestFlight build number and increments it automatically.
5. Select that new processed build for version 1.0.
6. On a physical iPhone, capture a short reviewer recording showing, in this order:
   - Log In (or Create Account) → Terms of Use / Privacy Policy acceptance checkbox.
   - Create a Friend Battle → **Share** → verify the iOS share sheet contains a public `rmcclassics.com/battle/...` link.
   - Open the invite while signed out → log in → verify the exact battle opens and joins.
   - Friends/social surface → **Report** another test user.
   - Friends/social surface → **Block** that user and show their immediate removal.
   - Account Settings → Permanently delete account → enter current password → type `DELETE` → confirm deletion.
7. Attach the recording in **App Review Information** (or provide a reviewer-accessible link if App Store Connect requests a link).
8. Log in to the demo/reviewer account, accept the current Terms, and verify it works on the production backend before resubmission.
9. Save, add version 1.0 for review, and submit.

## Recommended App Review Notes

Paste/adapt this concise note into App Review Information:

> Hi App Review,
>
> Thank you for the prior feedback. This new RMC Classics build specifically addresses the cited issues:
>
> **Guideline 1.2:** Registration and login now require acceptance of the current Terms of Use and Privacy Policy. Acceptance is versioned and recorded server-side, and legacy sessions without current consent must re-authenticate. Social player surfaces include Report and Block actions. Blocking immediately removes the blocked account from the user's social/friends surface, and report/block events are recorded for developer moderation.
>
> **Guideline 5.1.1(v):** Signed-in users can permanently delete their account in Account Settings → Permanently delete account. The app requires typing DELETE plus a final confirmation; deletion permanently removes the account and associated account-linked data from the server.
>
> **Guideline 2.1(b):** Consumable IAP `rmc.freeze.pack5` is included with its App Review metadata/screenshot and attached to this new binary.
>
> A physical-device reviewer recording is attached demonstrating Terms acceptance, Report, Block, and permanent account deletion. The demo-account credentials are entered in the App Review Information fields.
>
> Thank you for reviewing the remediation.

## Final validation before pressing Submit for Review

- New binary is processed and selectable.
- Reviewer login succeeds against production.
- Current Terms acceptance is visible on registration and login, and the reviewer account has accepted the current version.
- Native battle sharing produces a public HTTPS invite and the recipient returns to that battle after authentication.
- Report succeeds.
- Block succeeds and immediately hides/removes the blocked user from the relevant social surface.
- Permanent account deletion succeeds end-to-end.
- `rmc.freeze.pack5` appears with completed review metadata and screenshot.
- IAP is associated with the submitted app version where required.
- Privacy Policy and Terms URLs open publicly.
- Physical-device evidence is attached.

Do not describe RMC Classics as App Store accepted until Apple returns an approval decision. Completing this checklist makes the build **resubmission-ready**, not pre-approved.


## December 28, 2026 addendum — Apple age-rating declarations

This file remains a historical remediation checklist, not a live App Store Connect attestation. Before any RMC app-version submission, verify the current App Store Connect age-rating questionnaire against the exact candidate's reviewer-visible behavior:

- **Shared Location:** declare whether the app shares a person's real-world location with another person or group. Do not treat ordinary table/game invitations or generic profile data as location sharing without evidence of actual location-sharing behavior.
- **Dating and Relationships:** declare whether the app enables dating/relationship connections between real people, or a virtual companion engaging in sexual or romantic content. Do not infer this from ordinary multiplayer or friend features.
- Apple states these declarations are required with an app update or age-rating questionnaire change, and all apps must complete them by **January 12, 2027**. Apps that include Dating and Relationships receive a minimum 18+ rating.
- Do not preselect answers from this document. Inspect the actual current app, enabled/paid features and App Store Connect version record, then save only evidence-supported answers in the authenticated provider UI. Record the resulting rating and date in the canonical release receipt.

Official source: https://developer.apple.com/news/?id=yxkh08us

## December 28, 2026 addendum — Apple social-media capability declaration

Apple's July 9, 2026 guidance defines a social-media capability as redistributing, amplifying, or interacting with user-generated content through a social feed or similar discovery method that visibly spreads content to many users. The questionnaire response is required for App Store updates beginning September 2026. See https://developer.apple.com/news/?id=tlur8uvi and Apple's definitions at https://developer.apple.com/help/app-store-connect/reference/app-information/age-ratings-values-and-definitions.

The current source review of `frontend/src/pages/Friends.jsx` shows a private friends-list surface (friend names and game statistics, online status, add/remove, Report/Block, and a link to 1:1 battles); `frontend/src/pages/Battles.jsx` describes invite-based 1:1 play; and `frontend/src/pages/Home.jsx` links to a global game leaderboard. These observations alone do not establish whether the full candidate has a social feed or similar discovery surface that spreads user-generated content. Do not infer a yes/no answer from friend lists, multiplayer, invites, a leaderboard, or safety controls in isolation.

Before answering the social-media question in App Store Connect, inspect every reviewer-visible and enabled candidate route and any remote-configurable feature for user-created posts, comments, reactions, reshares, public profiles, or discovery surfaces; determine whether they redistribute, amplify, or enable interaction with user-generated content visible to many users. Record the inspected build/commit and evidence, then save only the answer supported by the actual candidate behavior. Do not select the under-13-disabled option unless the candidate actually enforces age gating (including Apple's required age-range check) before enabling the social-media capability. No questionnaire response is attested by this source review.
