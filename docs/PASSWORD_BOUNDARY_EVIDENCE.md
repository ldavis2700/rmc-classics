# Password byte-boundary evidence

December 2, 2026. Applies to registration protection in the PR59 integration candidate; not production acceptance.

The pinned bcrypt4.1.3 was exercised locally. Two synthetic passwords sharing their first72 UTF-8 bytes but differing afterward verify against the same bcrypt hash. RegisterIn permits up to128 characters, so its existing character limit does not prevent this. Multibyte passwords can exceed72 bytes with fewer than72 characters.

Registration now rejects passwords exceeding72 UTF-8 bytes with HTTP400 and a shorter-password instruction before user lookup, hashing, or insertion. Passwords at the boundary are preserved exactly; no trimming, normalization, or silent truncation is introduced. Terms consent remains required first.

Five tests exercise the actual extracted registration/password functions with real pinned bcrypt and a fake database. Rejection cases cover73 ASCII bytes, accented and emoji strings, and a mixed string crossing the boundary. Acceptance covers72-byte ASCII/accent/emoji/mixed passwords and spaces. Legacy long-password and invalid-hash verification, wrong passwords, and Terms rejection are covered. The rejection regression fails all four subcases on the original source and passes after the guard. The existing CI stage runs these tests after installing bcrypt4.1.3.

## Compatibility and remaining limitation

Login and account-deletion verification are unchanged. Existing long-password bcrypt hashes retain their original behavior, including suffix ambiguity; this change prevents new ambiguous registrations, not repair of existing hashes. No account records or password hashes were read from production or migrated. Do not automatically rehash a legacy long-password login: the stored hash cannot establish its original suffix. Any future migration requires verified account recovery and coordinated rollout/rollback. Self-service recovery and delivery are not yet established.

The bootstrap admin hashing path is unchanged. Provider deployment, signed-device tests and Apple release evidence remain separate gates. Local extracted-function tests are not HTTP/browser or deployed acceptance.
