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

Provider deployment, signed-device tests and Apple release evidence remain separate gates. These startup tests are isolated function tests, not deployed acceptance.
