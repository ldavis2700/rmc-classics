# RMC Classics Monetization Channel Register

Updated 2026-12-03. Core games remain playable without payment. Competitive outcomes, matchmaking priority, and scores are not for sale.

| Channel | Implementation state | Activation dependency |
| --- | --- | --- |
| Streak Freeze 5-Pack | Purchase UI implemented; signed-device and store acceptance unverified | Validate configured product, local price, purchase, restore and backend credit on the release candidate |
| Founding Membership | Approved interest pilot linked from Home and Support RMC | Validate demand, then approve price, benefits, entitlement, and store product |
| Direct sponsorships | Code-ready, disabled by default | Signed advertiser, approved creative/link, env configuration |
| Affiliate offers | Code-ready, disabled by default | Approved program/link and disclosure review |
| Cosmetic theme packs | Planned | Art, product IDs, entitlements, restore behavior |
| Tournament/event passes | Planned | Event rules, product IDs, eligibility and prize compliance |
| Physical merchandise | Planned | Supplier, fulfillment, returns, external checkout |
| Gift memberships | Planned | Membership launch plus gifting/refund design |
| Game/brand licensing | User-initiated email inquiry link | Contract, scope, pricing, rights review |

## Sponsor and affiliate configuration

A campaign card renders only when the selected enabled campaign has a name and URL. Otherwise the home placement offers inquiry details without claiming available inventory. Public sponsor/affiliate channel cards say “inquire”; these labels are not evidence of active campaigns, settled revenue or verified audience reach. No third-party ad SDK is installed.

- `REACT_APP_SPONSOR_ENABLED=true`
- `REACT_APP_SPONSOR_NAME`
- `REACT_APP_SPONSOR_COPY`
- `REACT_APP_SPONSOR_URL`
- `REACT_APP_AFFILIATE_ENABLED=true`
- `REACT_APP_AFFILIATE_NAME`
- `REACT_APP_AFFILIATE_COPY`
- `REACT_APP_AFFILIATE_URL`

Direct sponsorship takes precedence when both are enabled. All external links use `rel="sponsored"`. Personalized advertising remains off unless the player explicitly opts in. The initial implementation does not transmit the preference to a third party and does not enable cross-app tracking.


## Candidate purchase and inquiry destinations

- The Streak Freeze channel links authenticated players directly to the existing iOS purchase card on Profile.
- The Founding Membership experiment links to the approved pilot at `https://rmc-classics-founding-pilot-ashy.vercel.app/`.
- Override the pilot destination with `REACT_APP_FOUNDING_PILOT_URL` when promoting a new validated pilot version.
- These clicks emit first-party GA events when analytics is configured: `freeze_pack_store_clicked`, `founding_pilot_opened`, and the existing founding-offer events.
- The iOS Streak Freeze funnel also records privacy-minimal outcomes: `freeze_pack_checkout_started`, `freeze_pack_checkout_cancelled`, `freeze_pack_checkout_failed`, `freeze_pack_activation_pending`, `freeze_pack_purchase_completed`, and restore start/completion/failure.
- Funnel events contain only product ID, placement, platform, outcome stage, and a boolean indicating whether account credit changed. They exclude Apple transaction IDs, RevenueCat customer data, payment details, email addresses, and raw error messages.
- Measure unique players where possible: store-to-checkout rate, checkout completion rate, cancellation rate, failure rate, activation-pending rate, and restore success rate. Treat `freeze_pack_purchase_completed` as product telemetry—not settlement or payout evidence; App Store Connect financial reports remain authoritative.
- The Founding pilot remains interest-only and must not be described as a paid membership until pricing, benefits, billing, entitlement, refunds, and store requirements are approved and implemented.

## December 3 candidate copy audit

The founding pilot is interest-only. Sponsor and affiliate inquiries do not create purchases or activate campaigns. Their public channel labels no longer claim “ready”; the empty campaign card requests confirmation of scope and availability. Existing campaign enablement, purchase routes, pilot URL, disclosures and mailto destinations are unchanged. The existing inventory-details analytics event now records `inventory_status=inquiry_only`; historical `available` values were UI metadata, not verified capacity or sales. The legacy DOM test selector is retained for compatibility.

Prior candidate 321e8aa native artifacts were verified to target `https://rmcclassics.com/api`. Connected Vercel inventory still identifies only the founding pilot for RMC; actual main-game deployment, signed-device purchase/restore and Apple review evidence remain unverified. No revenue, active advertiser or functioning inquiry mailbox is established by this copy or by a click event.

## Campaign destination validation

Campaign links require an explicitly enabled campaign, a nonblank name, and an absolute HTTPS URL without embedded username/password, control characters or backslashes. Invalid or incomplete configuration shows the inquiry card and emits no campaign impression. Sponsor precedence is preserved: an enabled but invalid sponsor does not silently activate an affiliate. URL validation does not verify destination ownership, content, redirects, approval or conversions; those remain release checks. No campaign was enabled by this change.

Run `node --test tests/test_campaign_configuration.mjs` for the configuration regression suite; it is included in PR validation. Rendered browser/device acceptance remains separate.

## Founding pilot override safety

Home and Support RMC share the validated `MONETIZATION.foundingPilotUrl`. An absent, blank, malformed, non-HTTPS or credential-bearing override falls back to the existing `https://rmc-classics-founding-pilot-ashy.vercel.app/` interest pilot. Control characters and backslashes are rejected. Valid absolute HTTPS overrides are normalized while retaining path, query and fragment. This validates syntax only; operators must still verify destination ownership, content, redirects and approval before changing configuration. No automatic navigation, request or checkout is added. Campaign URL validation shares the same parser and retains its separate null/inquiry fallback.

## Rendered pilot-link regression checks

Run `cd frontend && CI=true npm test -- --watchAll=false --runInBand --testPathPattern=Pilot.links.test.jsx`. PR validation runs this suite alongside the existing campaign-rendering checks.

The suite renders the real Home and Support RMC pages with real configuration-module evaluation for missing, script, credential-bearing, insecure and valid HTTPS overrides. It verifies the rendered URL and new-tab protection, no automatic outbound click event or window opening, explicit-click attribution, and unchanged advertising preference. Home's existing offer-view impression, saved control cohort, saved dismissal, dismissal across remount and signed-in click attribution are preserved.

Decorative components, authentication, sound and analytics are mocked; link default navigation is prevented. These React/jsdom checks do not prove external destination reachability, real browser navigation, consented analytics delivery, purchase behavior, deployment or signed-device acceptance.
