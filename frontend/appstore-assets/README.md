# RMC Classics asset provenance

Audited December 2, 2026 against candidate 834959b0d7f82d189c1d5c980938183bd82861f6.

## Existing repository media

The Git tree contains 28 screenshot PNGs: seven named views (hero, library,
leaderboard, chess, memory, connect4, profile) in each of iphone-6.7, iphone-6.5,
iphone-5.5 and ipad-pro-12.9. It also contains app-preview.mp4 (2,464,330 bytes).
No capture-receipt.json accompanies these legacy files in this directory.

This inventory is source-tree evidence only. Pixels, video frames, dimensions,
codec, recording date, test account, captured revision and deployment were not
independently established by this audit. Do not infer those from filenames or
the historical submission guide. Preserve the files as references; do not
automatically upload them or relabel them as current signed-device captures.

The current source catalog has 15 games. Historical 13-game promotional copy
does not describe it. Compare visible content against the exact candidate before
reusing artwork; this audit does not claim the old pixels contain a given count.

## New evidence and its limits

- scripts/generate_screenshots.py produces authenticated Chromium references
  using explicit SCREENSHOT_* inputs and a new directory.
- scripts/generate_video.py produces guest Chromium reference footage using
  explicit VIDEO_BASE_URL and VIDEO_OUT_DIR. No credentials or default host are
  embedded. Redirects, missing scene elements and failed interactions stop the
  run; no completion receipt is issued. Existing directories are rejected.
- The video helper trims, scales and pads footage; its checksum receipt does
  not prove all scenes survive the trim, actual duration or Apple format
  acceptance. Inspect the completed media before any use.
- CI captures are separate artifacts tied to candidate/run/manifest, with
  production and signed-device flags false. On 834959b, run46832394021 retained
  32 such PNGs; HAE-12 receipt e176dbc2-505c-4911-ab2b-39a3a8f6bf72 records
  independent hash/dimension checks, not signed-device acceptance.

## Current Apple screenshot requirements — checked December 26, 2026

Apple's current [App Store Connect screenshot specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications)
require at least one iPhone screenshot for the Dynamic Island medium display
(accepted portrait sizes include 1179 × 2556 and 1206 × 2622). If the app
supports iPadOS, at least one screenshot for the iPad 13-inch display is also
required. Follow Apple's live specification for the exact accepted sizes and
orientation; do not infer compatibility from legacy asset folder names.

Forward compatibility: Apple's current screenshot-specifications page says
that, starting in April 2027, iPhone Duo screenshots are required for apps
using the iOS 27.1 SDK or later. Apple's October 5, 2026 App Store Connect
release note states more broadly that any apps or games submitted from April
2027 need to include iPhone Duo screenshots. These two official Apple pages
describe different scopes; do not narrow the release gate based on the more
specific SDK wording alone. Conservatively prepare authentic iPhone Duo assets
for any April 2027-or-later submission, and confirm the applicable requirement
in the live App Store Connect upload flow before submission. Apple's current
specification lists separate outer- and inner-display dimensions. Capture those
from the actual supported device or simulator on the exact release candidate;
do not mock up, stretch or relabel existing phone/tablet images as iPhone Duo
captures.

For every required size, retain the original image, dimensions, capture
timestamp, device/simulator and OS, candidate commit, version/build, and
matching backend deployment. Review all captures for truthful gameplay,
current game count, complete visible controls, and private table codes or
personal information. These requirements are a release checklist, not proof
that any current RMC screenshot already meets them.

## Release evidence still required

Use the exact signed release candidate and verified compatible backend. Retain
IPA hash, version/build, processed TestFlight ID, device/OS, frontend/backend
deployment IDs, capture time and original media checksums. Review for private
data, truthful gameplay, current counts and visible native behavior.

Store listing screenshots, the rmc.freeze.pack5 IAP review screenshot, and the
physical-device Terms/Report/Block/deletion recording serve different purposes.
A browser preview cannot establish native sharing, purchase/restore or device
acceptance. Inspect the existing App Store record and current official media
requirements before preparing upload variants; store submission requires
separate authorization.

Follow [the TestFlight release gate](../../docs/TESTFLIGHT_RELEASE_GATE.md) and
[Apple remediation](../../docs/APPLE_REVIEW_2026-08-20.md). No asset inventory,
successful encoding or CI result makes this app resubmission-ready.

