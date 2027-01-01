# Account recovery evidence — December 2, 2026

Source audited:69b9b40b48362e506e49ea0c8acd48fadff9aa4c, PR59.
This is source inspection, not proof of operating support or delivered email.

## Verified gap and implemented entry point

The main backend server exposes registration, login, current-user, logout and
account-deletion authentication routes. No forgot-password/reset-token issuance
or token-redemption route was found in that server. The source tree contains no
separate reset module; AuthContext and App.js provide no reset operation/screen.
Login.jsx previously offered registration and legal links but no account-help
entry point.

Login now links directly to the existing public /support route using a normal
React Router link outside the login form. Users can reach it without submitting
credentials, accepting Terms or completing required fields. The link carries no
email, password, token or invitation identifier in its URL or router state.
This improves access to help; it does not implement self-service password reset.

Support currently provides hello@rmcclassics.com contact guidance and warns
against sending passwords. A mailto link is not evidence of a receiving mailbox,
staffing, identity verification, reset delivery or successful account recovery.
Do not alter account credentials manually merely because an email asks for it.

## Provider and release boundaries

Both connected Railway account inventories returned the same four previously
known projects (APEX ULTRA and HAEVEN contexts); no main-game RMC binding was
established. No other app's service, database or mail configuration was reused.
The actual RMC runtime/mail provider and support inbox remain unverified.

Do not enable a mock reset endpoint, return a reset token to the browser, send
test messages to real users, or log credentials to bridge this gap. Use an
authorized isolated environment and disposable identities for implementation
and acceptance. A future reset flow needs an approved delivery provider, generic
account-existence responses, rate limits, expiring cryptographically random
single-use tokens stored as hashes, atomic redemption, password-policy handling,
session invalidation and abuse/replay coverage. Provider delivery and signed-device
return routing need separate evidence before claiming recovery works.

Canonical receipt:PR59/HAE-12. Existing release gates in
[TESTFLIGHT_RELEASE_GATE.md](TESTFLIGHT_RELEASE_GATE.md) remain required. No
deployment, signing, mailbox verification or Apple submission follows from this change.
