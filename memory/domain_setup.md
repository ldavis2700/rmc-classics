# RMC Classics runtime destinations and domain changes

Last checked December 4, 2026 Pacific against integration candidate
`6f5f8568fc146be1b8cbb29e486fb2e10db68ac9`.
Current release evidence belongs to PR #59 and Linear HAE-12. This guide is not deployment or resubmission approval.

## What the source establishes

| Component | Configured behavior | Source |
| --- | --- | --- |
| Native shell | Bundled local assets from `frontend/build`; bundle ID `com.rmcclassics.app`; no remote `server.url` | `frontend/capacitor.config.ts` |
| Native API origin | `https://rmcclassics.com` | `codemagic.yaml`, `.github/workflows/ios-build.yml`, `.github/workflows/android-build.yml` |
| API requests | Trim trailing slashes from `REACT_APP_BACKEND_URL`, then append `/api`; absent setting yields same-origin `/api` | `frontend/src/lib/api.js` |
| Signed release preflight | Checks identity, Dominoes/Spades catalog, candidate backend source fingerprint, privacy/terms/support metadata before signing | `scripts/verify_release_endpoints.py` and signed workflows |
| Historical hosting lead | Earlier guide named `childhood-games-5.emergent.host` and Emergent ingress/dashboard | Historical versions of this file; `docs/DOMINOES_SPADES_RELEASE_2026-10-21.md` |
| Historical generation metadata | Emergent job `53d31b84-1693-46a2-9ae4-b85867a81c00`, created July 28, 2026 | `.emergent/emergent.yml` |

The configured origin is **not** proof of an active hosting account, deployed commit, existing production database or current native binary contents. The old generation job ID is a discovery lead, not a verified deployment ID.

## Connected-provider evidence

- Vercel founding pilot project `prj_6VTKBUxDau92IOD5XTBdNuSE3rfb` has one domain:
  `rmc-classics-founding-pilot-ashy.vercel.app`. The authenticated project-domain response contains no `rmcclassics.com` binding and no further page. Do not promote this pilot as the main game.
- Both connected Railway accounts returned the same four projects: apex-ultra-isolated, haeven-isolated-smoke-validation, giving-cat and jubilant-passion. This inventory does not identify an RMC runtime. Do not repurpose another app's service.
- Emergent plugin discovery returned no match. An authenticated current RMC Emergent project/deployment and its database are not established through available connected records.
- Read-only lookup probes of `https://rmcclassics.com/api/`, `https://rmcclassics.com/api/release` and the historical Emergent `/api/` address were inaccessible via that lookup service. No HTTP status, source fingerprint or provider identity was recovered. This is **unverified availability**, not a finding that the origin is down.

## Domain lookup evidence — December 4, 2026

Authenticated Vercel DNS configuration lookup for `rmcclassics.com`, scoped to
team `team_Pq6j0TvljUmrDjXtGTqlyTlr`, returned:

| Field | Observed result |
| --- | --- |
| Nameservers | `pdns1.registrar-servers.com`, `pdns2.registrar-servers.com` |
| A records | `162.159.142.117`, `172.66.2.113` |
| CNAME records | Empty list |
| Service type | `external` |
| Configured by | `null` |
| Vercel configuration assessment | `misconfigured: true` |

The same team's apex-domain/project lookup returned HTTP 404 `not_found`,
"Domain not found." This establishes only that the connected team did not
resolve an owned apex-domain record through that endpoint. It does not prove
the domain is unregistered, that no other Vercel account hosts it, or that the
main game is unavailable.

Vercel's recommended `76.76.21.21` / `cname.vercel-dns.com` values are suggestions
for hosting on Vercel, **not approved replacement records**. Its misconfiguration
flag must not be generalized into an outage diagnosis for an externally hosted
domain. The observed A records and nameservers do not identify the authenticated
origin project, database or deployed commit. Preserve existing DNS until those
bindings and a rollback are verified.

Read-only retrieval of `https://rmcclassics.com/api/release` and
`https://rmcclassics.com/privacy-policy` through the available lookup service
returned "not accessible via this tool"; neither provided an origin HTTP status
or release identity. No DNS, hosting, routing or account setting was changed.

## Required binding before a release or domain change

1. Resolve the actual provider account, project/service IDs and domain mapping for the existing main game. Capture current frontend/backend deployment IDs and source identities.
2. Verify the existing production MongoDB binding, account/progress/purchase continuity and recoverable backup. Never attach an empty database as a substitute or copy another app's credentials.
3. Prepare compatible frontend/backend builds from the same reviewed integration candidate. Record application rollback IDs and configuration before changing traffic; do not overwrite newer user activity with an older database snapshot as routine rollback.
4. Run the committed preflight against the confirmed origin with `--match-backend-source`. Passing availability/source matching still does not prove provider provenance or signed-device acceptance.
5. Verify deployed login, rematch concurrency, sharing, table privacy and public legal/support routing. Only then proceed through the existing signed native/device and Apple-review gates; this workflow does not submit to Apple.

## Editing a confirmed domain

Do not use the former blanket find-and-replace command as a deployment procedure.
After a real domain change is authorized and its provider binding is established, update build-time API configuration, public route metadata/canonicals, sitemap/robots and any native navigation requirements together. Rebuild native assets when their compiled API origin changes. Check the actual sharing/invitation implementation rather than assuming every platform uses the browser's current origin.

Re-run route, release-endpoint and native configuration checks and retain the before/after provider receipt. Do not alter DNS, service ownership, payment settings or signed-release gates merely to make a static configuration look complete.

Next evidence needed: authenticated RMC main-game provider/project/domain and database mapping. When that access changes, resolve the historical Emergent lead first and compare it with the configured public origin; do not create a duplicate service.
