# Revenue ownership and payout control

## Owner of record

All RMC Classics monetization must be operated for **RMC FAMILY ENTERPRISES LLC** through financial and platform accounts controlled by its authorized owner. No developer, contractor, sponsor, affiliate network, customer, or software vendor may be configured as the payout recipient without a separate written agreement explicitly approved by the owner.

Gross sales are not the same as profit or cash received. Deposits may be reduced by Apple/platform fees, refunds, disputes, reserves, taxes, fulfillment costs, commissions, and other lawful deductions.

## Existing code audit (provider state not verified)

- The Streak Freeze purchase uses Apple's in-app purchase system with RevenueCat for purchase verification and entitlement synchronization.
- RevenueCat is not the payout destination; Apple remits proceeds according to App Store Connect Agreements, Tax, and Banking.
- The Founding Member destination remains an interest pilot and does not charge customers.
- Sponsor and affiliate placements remain disabled unless complete campaign configuration exists.
- The current monetization implementation contains no Stripe Connect transfer, destination charge, wallet address, or hard-coded third-party payout recipient.
- Planned merchandise, licensing, events, gifting, themes, and membership channels are not authorized to collect money until their owner-controlled merchant and payout accounts pass this gate.

## Mandatory payout gate

| Channel | Account that must be owner-controlled | Required evidence |
|---|---|---|
| Apple Streak Freeze purchases | RMC FAMILY ENTERPRISES LLC App Store Connect agreement/banking profile | Paid Applications agreement active, tax forms accepted, banking verified, and Financial Reports access |
| Future memberships/IAP | Owner-controlled Apple/Google merchant profiles | Product approval, payee identity, tax profile, bank destination, and sandbox-to-payout reconciliation |
| Direct sponsorships | Owner-approved invoicing/merchant account | Signed insertion order or contract, invoice, payment terms, and cleared deposit |
| Affiliate offers | Owner-controlled affiliate publisher account | Publisher ID, legal payee, tax form, bank/PayPal destination, and test payout where available |
| Merchandise | Owner-controlled commerce and settlement accounts | Merchant ownership, supplier agreement, refund reserve, bank destination, and reconciliation |
| Events/tournaments | Owner-controlled ticketing/IAP account | Rules and legal review, merchant identity, refund terms, and payout evidence |
| Licensing | RMC FAMILY ENTERPRISES LLC contracting/invoicing account | Signed license, rights scope, invoice, and cleared payment |

## Verification procedure

1. Sign in directly to each provider using an owner-controlled administrator account with MFA.
2. Confirm the legal payee/business name is RMC FAMILY ENTERPRISES LLC, where supported and appropriate.
3. Confirm the payout bank or approved settlement account is controlled by the owner/business.
4. Record unfamiliar administrators, payout destinations, forwarding rules, integrations and API keys privately. Do not remove access or change payout settings without applicable action-specific authorization.
5. Confirm rotation/revocation through provider evidence for exposed secrets; source redaction alone is insufficient. Preserve the existing issue #60 security gate and never retrieve the old reviewer password.
6. Inspect existing sale, payout, refund, dispute, banking-change and administrator-change notification configuration read-only. Changes require applicable authorization.
7. Reconcile existing authorized transactions from provider receipt → RMC record → bank deposit. Do not initiate a real purchase, refund, transfer or test payout merely to populate this ledger.
8. Save evidence privately. Never commit bank numbers, tax IDs, identity documents, recovery codes, or live secrets to GitHub.
9. Re-verify ownership after any banking, administrator, deployment, or provider change.

## Evidence-backed payout ledger — December 10, 2026

This is a verification ledger, not confirmation that a merchant or bank is connected. The owner-designated entity is RMC FAMILY ENTERPRISES LLC; each provider's effective legal payee still needs authenticated verification. The existing [channel register](MONETIZATION_CHANNELS.md), [sponsor inventory](SPONSOR_AFFILIATE_INVENTORY.md), source audit and HAE-12 release receipts establish implementation and outstanding gates only. No provider settlement report or bank transaction has been verified in this pass. Unknown amounts are not zero.

| Channel | Available evidence / status | Effective payee and payout destination | Eligibility, cadence and fees | Next evidence needed |
| --- | --- | --- | --- | --- |
| Apple Streak Freeze consumable via RevenueCat | Purchase code and synthetic grant/replay tests; paid activation gated | Unknown; intended LLC, no bank verification | Actual Paid Apps, tax/banking acceptance, product approval, payment schedule and fee rate unknown | Existing App Store Connect Business/financial pass: verify legal entity and banking status privately, first-IAP status, fiscal period and proceeds report; reconcile an actual settled payout to an authorized bank receipt |
| Founding Member interest pilot | Existing audit records a non-charging interest pilot; no paid conversion proved | No collection established | Commercial hosting eligibility and any future merchant terms unverified | Verify main-game vs pilot destination and hosting eligibility before considering paid activation |
| Direct sponsors | Reply-only campaign; no signed deal or cleared receipt verified here | Unknown; intended owner-approved LLC merchant/invoice account | Contract, payment terms, fees, refunds and settlement unknown | Existing authorized replies/contract and provider receipt; no new outreach |
| Affiliate placements | Configuration-gated in existing audit; no provider payout evidence | Publisher legal payee and destination unknown | Network enrollment, threshold, cadence, commissions/reversals and fees unknown | Authenticated publisher/account terms and existing statement; no assumed earnings |
| Future memberships, themes, gifting or other IAP | Planned channels; collection not authorized by this ledger | Apple/Google merchant payee and bank unknown | Product/platform eligibility, cadence and fees unknown | Approved product scope plus provider ownership, tax, banking and reconciliation evidence |
| Merchandise | Planned; no verified order or supplier/merchant setup | Unknown | Supplier costs, refunds, processing fees and settlement unknown | Existing approved merchant/supplier agreements and settled order evidence |
| Events/tournaments | Planned; no verified paid event | Unknown | Legal/product eligibility, refund terms, fees and payout cadence unknown | Approved rules and provider/merchant records before collection |
| Licensing | User-initiated inquiry link; no verified executed license or invoice payment | Intended LLC; effective invoicing payee and bank unknown | Rights scope, payment terms, taxes and collection costs unknown | Executed approved agreement and cleared invoice receipt |

No separate direct-checkout processor or display-ad payout integration is established by the existing audit. Their presence, account ownership or earnings must not be inferred from the availability of a connected portfolio processor. Do not attribute another app's Stripe balance or bank receipt to RMC.

### Reconciliation record and privacy

For each actual channel and reporting period, retain a private evidence reference, currency, provider legal payee verification status, eligibility status, settlement cadence, applicable fee basis, gross sales, refunds/disputes, platform fees/adjustments, pending balance, settled payout, confirmed matching bank deposit, infrastructure/delivery costs and resulting net contribution. State **unknown** for missing evidence; do not substitute purchases or sandbox credits for cash receipts. Keep accrual sales, pending balances, paid-out amounts and bank deposits separate. Explain timing/FX/reserve differences before declaring a discrepancy or profit.

As of this receipt, acquisition, activation, retention, conversion, all monetary amounts above and net contribution are **unknown**. Do not compute a margin, earnings or valuation. Redacted public receipts may include period, currency, aggregate totals where authorized and match/unmatched status; keep account numbers, customer records, tax/identity documents, receipts and provider transaction identifiers out of GitHub and shared issue comments. No financial configuration, transfer, submission or bank routing is authorized by this document.

## Launch rule

A passing build does not prove financial ownership. A paid RMC Classics channel may go live only after the owner verifies the external account holder, legal payee, tax profile, and final payout destination. If any recipient is unknown or not owner-controlled, keep that channel disabled.
