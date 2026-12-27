# Google Play Release Gate

This runbook is the minimum evidence gate for a public RMC CLASSICS Android release.

## Current boundary

- Application ID: `com.rmcclassics.app`.
- The pull-request Android workflow creates an **unsigned, non-publishing readiness AAB**.
- Never upload that readiness artifact to Google Play.
- No workflow in this branch signs, uploads, changes a Play listing, or starts a rollout.
- Google Play requires new apps and updates to target Android 16 / API level 36 from August 31, 2026: https://support.google.com/googleplay/android-developer/answer/11926878

## Owner-only prerequisites

Before a signed candidate is built, the owner must verify in Google Play Console:

1. The correct RMC FAMILY ENTERPRISES LLC developer account owns the app record.
2. The app record uses `com.rmcclassics.app`.
3. Play App Signing is configured and the upload-key certificate fingerprint is recorded.
4. The payments profile and merchant details are complete if monetization requires them.
5. The privacy-policy, support, Data safety, content-rating, target-audience, ads, and app-access declarations are accurate for the exact candidate.
6. Any required closed-testing or production-access requirement shown by Play Console is complete.
7. The signed Android build is configured with a RevenueCat **public Android SDK key** via `REACT_APP_REVENUECAT_ANDROID_KEY`; it must use the `goog_` key for this RMC CLASSICS app and must never reuse an iOS `appl_` key.

Do not paste keystores, passwords, service-account keys, or recovery material into GitHub issues, pull requests, logs, or this repository.

## Exact-source technical gate

All items below must pass on the same 40-character commit SHA:

1. PR validation succeeds with executable job steps.
2. Android readiness succeeds and retains:
   - `app-release.aab`
   - `app-release.aab.sha256`
   - `android-readiness-metadata.txt`
   - `android-readiness-metadata.txt.sha256`
3. Verify both sidecars:
   ```bash
   sha256sum --check --strict app-release.aab.sha256
   sha256sum --check --strict android-readiness-metadata.txt.sha256
   ```
4. Require the metadata to bind:
   - repository and exact commit
   - `bundle_id=com.rmcclassics.app`
   - positive `version_code`
   - nonblank `version_name`
   - `compile_sdk=36`
   - `target_sdk=36`
   - artifact path and SHA-256
   - `signing_state=unsigned-readiness-only`
5. Confirm `version_code` is greater than every build already uploaded to Play Console.

The readiness result proves source/build viability only. It is not the signed candidate.

## February 15, 2027 Google Play quality requirements

Google's December 9, 2026 product-requirements announcement sets February 15, 2027
enforcement for both memory usage and DEX optimization. Read the live
[Memory Usage Optimization requirements](https://support.google.com/googleplay/android-developer/answer/18852573)
before each release because the thresholds and reporting guidance may change.

- **Memory:** verify Android vitals daily P90 Anonymous RSS + Swap by physical-RAM
  tier and app state (foreground, user-perceived service, background and cached),
  plus bitmap P90 for user-perceived service, background and cached states. Google
  evaluates a rolling 7-day window. The official table distinguishes app and game
  thresholds; mobile and tablet devices are in scope. Local profiler/emulator
  results are useful diagnostics only and must never be described as Play vitals.
- **DEX:** use the category actually selected for this listing in Play Console.
  Apps with more than 10 MB DEX and games with more than 50 MB DEX must reach at
  least 25% in each applicable optimization, shrinking and obfuscation metric.
  Only metrics available for the bundle are evaluated. Do not alter category to
  evade a threshold; Google says category must accurately reflect core function.
- **RMC evidence:** the independently inspected unsigned readiness AAB for prior
  candidate `667559b36b25345750e90764d4452b749ee34ee1` contained 16,651,392
  uncompressed DEX bytes. If Play classifies RMC as an app, that measurement is
  above the 10 MB trigger; if it classifies RMC as a game, it is below the 50 MB
  trigger. The authenticated Play category, uploaded-bundle App Bundle Explorer
  metrics and Android vitals are not available in this repository pass, so
  applicability/compliance remains **unverified**. This prior unsigned artifact
  is not a Play upload and does not establish compliance for a later signed AAB.

Before public rollout, retain the Play category, uploaded bundle/version identity,
App Bundle Explorer DEX/optimization values, and Android vitals P90 evidence.
Do not infer them from the unsigned CI artifact or local device profiling.


## Signed candidate gate

Build the signed release AAB from the already-validated exact commit using the owner-controlled upload key. The build must fail closed if purchases/restores are enabled and `REACT_APP_REVENUECAT_ANDROID_KEY` is absent or does not begin with `goog_`. Never substitute `REACT_APP_REVENUECAT_IOS_KEY` or an `appl_` key. Run the repository gate in the same environment immediately before the frontend build:

```bash
python scripts/verify_android_revenuecat_key.py
cd frontend
npm ci
npm run build
```

The gate emits only `android_revenuecat_key_sha256=<sha256>` for the release receipt; it never prints the key. Then:

1. Record the signed AAB SHA-256 and the RevenueCat key identifier or fingerprint without recording the full key.
2. Verify the archive:
   ```bash
   unzip -t app-release.aab
   jarsigner -verify -verbose -certs app-release.aab
   ```
3. Verify the signing certificate SHA-256 fingerprint matches the owner-recorded upload certificate.
4. Reconfirm application ID, version code/name, target SDK 36, and exact source commit.
5. Run device smoke tests for sign-in, game launch, multiplayer/rematch, sharing, purchases/restores if enabled, privacy/support links, offline/retry behavior, and account deletion.
6. Retain a release receipt containing the commit SHA, AAB SHA-256, application ID, version code/name, SDK levels, signing fingerprint, test results, and reviewer identity.

## Upload and rollout gate

Uploading, accepting Play Console declarations, choosing countries, setting pricing, and starting any rollout are owner-approved consequential actions.

Before upload:

- compare the final store listing and Data safety answers to the candidate;
- confirm no unreleased feature is advertised;
- confirm reviewer credentials and instructions work, if required;
- confirm support and privacy URLs resolve publicly;
- confirm the signed candidate receipt is complete.

After upload, resolve every Play pre-launch or policy finding. Start with a staged rollout when Play Console permits it, monitor crashes/ANRs and authentication failures, and halt expansion if release health regresses.
