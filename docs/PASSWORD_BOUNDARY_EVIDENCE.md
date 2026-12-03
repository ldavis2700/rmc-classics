# Password byte-boundary evidence

December 2, 2026. Applies to registration protection in the PR59 integration candidate; not production acceptance.

The pinned bcrypt4.1.3 was exercised locally. Two synthetic passwords sharing their first72 UTF-8 bytes but differing afterward verify against the same bcrypt hash. RegisterIn permits up to128 characters, so its existing character limit does not prevent this. Multibyte passwords can exceed72 bytes with fewer than72 characters.

Registration now rejects passwords exceeding72 UTF-8 bytes with HTTP400 and a shorter-password instruction before user lookup, hashing, or insertion. Passwords at the boundary are preserved exactly; no trimming, normalization, or silent truncation is introduced. Terms consent remains required first.

Five tests exercise the actual extracted registration/password functions with real pinned bcrypt and a fake database. Rejection cases cover73 ASCII bytes, accented and emoji strings, and a mixed string crossing the boundary. Acceptance covers72-byte ASCII/accent/emoji/mixed passwords and spaces. Legacy long-password and invalid-hash verification, wrong passwords, and Terms rejection are covered. The rejection regression fails all four subcases on the original source and passes after the guard. The existing CI stage runs these tests after installing bcrypt4.1.3.

## Compatibility and remaining limitation

Login and account-deletion verification are unchanged. Existing long-password bcrypt hashes retain their original behavior, including suffix ambiguity; this change prevents new ambiguous registrations, not repair of existing hashes. No account records or password hashes were read from production or migrated. Do not automatically rehash a legacy long-password login: the stored hash cannot establish its original suffix. Any future migration requires verified account recovery and coordinated rollout/rollback. Self-service recovery and delivery are not yet established.

## Operator bootstrap guard

Startup configuration now rejects ADMIN_PASSWORD values exceeding 72 UTF-8 bytes, before table indexes, user queries, account creation or operator updates. The existing 12-character minimum remains. Error text identifies the setting and limit without echoing credentials. Valid values are preserved exactly, including whitespace; no environment variables, stored hashes or provider settings are changed by this validation.

Five startup tests pass using the actual extracted startup/validation functions and a database stub that fails on any access. Four oversized ASCII/Unicode/mixed cases stop before database access; five valid boundary/whitespace cases pass validation. Original source reaches the forbidden database in all four oversized cases. Existing JWT and paired-operator configuration tests remain passing. The existing PR workflow already runs this test file.

Deployment impact: a backend configured with an oversized ADMIN_PASSWORD will refuse startup until an authorized operator supplies a compliant value. This has not been checked against production configuration; no secret was read or rotated. Do not silently truncate or normalize the setting. Legacy account login/deletion verification remains unchanged.

## Full-app operator startup regression coverage

The existing in-process HTTP suite now runs 25 cases, including 16 operator-startup scenarios against the actual FastAPI application with isolated in-memory MongoDB. Eight oversized ASCII/accent/emoji/mixed cases cover both missing and existing operator accounts. Rejected startup preserves the complete seeded database snapshot: account hashes and metadata, game-event records, indexes and collection names. Removing the guard makes all eight rejection cases fail.

Eight valid-boundary scenarios cover new and existing operators with 72-byte ASCII/accent/emoji and space-padded passwords. Startup provisions usable credentials without changing the established player's record or game event. Old operator credentials are rejected; the exact configured password logs in, and its token can access moderation. The ordinary player's unchanged password still logs in, but that token receives HTTP403 from moderation. Existing operator identity and XP remain intact; new accounts are marked as configuration-provisioned. All fixtures are synthetic; dotenv loading and external MongoDB construction are intercepted before importing the app.

The existing PR workflow already runs this HTTP test file; no additional workflow or service is required. Local suite: 25 passed. Hosted acceptance of this test expansion must be recorded against its commit separately.

Provider deployment, signed-device tests and Apple release evidence remain separate gates. In-process tests and unsigned build checks do not establish deployed or physical-device acceptance.


## Operator session revocation — December 2, 2026

An isolated actual-app audit on 6e0bfff reproduced old-password rejection (HTTP401) but continued moderation access with the pre-rotation token (HTTP200). Access tokens expire after seven days. Disabling the account rejected that token (HTTP401). No production accounts or tokens were used.

The candidate now stores a random operator_session_id on provisioned operator accounts and embeds it in operator login JWTs. The shared authenticated HTTP dependency requires an exact match for moderation operators. Startup replaces the identifier when credentials change, the account is re-enabled/promoted, or the identifier is missing; unchanged-password restarts retain it. Returning to an earlier password generates a new identifier and cannot revive older sessions. Public user responses do not include this identifier. Ordinary-player token format and legacy password verification remain unchanged.

The actual-app HTTP regression covers legacy operator tokens without the claim, unchanged restart, password rotation, both old and fresh tokens, restoration of a previous password, and account re-enablement. The existing 25 password/startup cases remain applicable. Initial expanded suite:26 passed; final operator-specific validation recorded in the canonical receipt.

Rollout constraint: existing operator sessions must sign in again after upgrading. Every backend replica serving authenticated HTTP must enforce the new check; a mixed rollout or rollback to older code can accept old tokens again. Coordinate this with the existing synchronized deployment/rollback gate. Startup credential configuration must be consistent across replicas. No provider setting, credential or production database was changed here.

Scope: this protects HTTP endpoints using get_current_user, including moderation and table routes. The separate battle WebSocket authenticates directly from JWT and needs a separate revocation/account-state audit, including already-connected sockets. No claim of global session revocation or signed-device/deployed acceptance is made.


## Battle WebSocket account/session enforcement — December 2, 2026

The candidate now uses get_current_user through battle_socket_user at connection, after every received message (including malformed JSON), and before each outbound room broadcast. Deleted/disabled accounts and rotated operator sessions close4401; stale Terms acceptance closes4403. Database/authentication infrastructure errors fail closed with1011. Connection token references are removed on disconnect or rejected broadcast and are never logged by this helper.

Sixteen new cases run the actual handler, real JWT/account checks and in-memory MongoDB with a synthetic socket: deleted, disabled, stale-Terms and rotated-operator states at connection, incoming move, malformed JSON and outgoing broadcast. They assert close codes, no additional state delivery, unchanged game board, and connection/token cleanup. All16 fail against parent c767337. Existing malformed-input recovery and valid-move tests remain in the suite with an explicit authorized-user stub; the new tests exercise real authorization.

Revocation is checked at these activity boundaries; no idle timer or instantaneous cross-process disconnect is claimed. A mutation racing immediately after an authorization check is outside this check's atomic boundary. No new background service or polling schedule was introduced. All backend replicas must run this enforcement; old-code rollback removes it. Real-network, deployed multiplayer and physical-device acceptance remain separate gates.


## In-process ASGI WebSocket acceptance — December 2, 2026

Eighteen additional TestClient cases exercise FastAPI routing, Starlette WebSocket transport, actual JWT validation and the isolated account database. Nine connection cases cover absent/malformed/expired/wrong-type/missing-subject tokens, nonexistent users, forced database lookup failure, a nonparticipant and a missing room. Expected close codes are4401/1011/4403/4404 respectively, without board mutation or retained connection/token entries. The outage fixture explicitly asserts that its failing lookup was awaited.

Eight connected-session cases revoke deleted/disabled/stale-Terms/rotated-operator accounts after the initial state message, then trigger either a move or an outbound broadcast. Each receives the expected close frame, receives no subsequent state, leaves the board unchanged and cleans connection/token references. A healthy-player case verifies malformed JSON recovery, ping/pong, exactly one valid move and normal disconnect cleanup.

These tests use real in-process ASGI WebSocket messages, not a TCP listener, deployed endpoint or native device. They do not establish idle disconnect timing, cross-process room delivery, production latency or capacity. Existing workflows already run the expanded HTTP test file; no new service or workflow is needed.


## Two connected players and scoring isolation — December 2, 2026

Eight additional ASGI cases keep both players connected while revoking the guest account/session before the host's move. Deleted, disabled, stale-Terms and rotated-operator cases are each exercised for an ordinary move and a winning move. The healthy host receives exactly the expected board update; the revoked guest receives a close frame instead of state. The connection/token registries retain only the healthy peer until normal disconnect.

The board changes by one cell and the move counter by one. Healthy-host connect4 plays/wins and total plays/wins are zero for ordinary moves and one for the terminal win. A subsequent ping succeeds; a repeat move receives Not your turn or Battle not active, leaving the complete host account record and board unchanged. This proves connection isolation and no duplicate application in these ordered scenarios; it does not prove concurrent scoring across processes or award correctness after an infrastructure crash. An ordinary game still waits for the other player's turn; no replacement-player or automatic-forfeit behavior is asserted.

Focused local result:8 passed,60 existing HTTP cases deselected (previous candidate's full hosted checks passed). Synthetic in-process ASGI and in-memory MongoDB only. No production account mutation, deployment or signed-device evidence.
