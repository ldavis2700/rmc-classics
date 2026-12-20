"""Guard the non-publishing RMC Classics Android readiness workflow."""

from pathlib import Path
import unittest
import ast
import fnmatch


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/android-build.yml").read_text()
RUNBOOK = (ROOT / "docs/GOOGLE_PLAY_RELEASE_GATE.md").read_text()
IAP = (ROOT / "frontend/src/lib/iap.js").read_text()
AUTH_CONTEXT = (ROOT / "frontend/src/context/AuthContext.jsx").read_text()


class AndroidBuildGuardTests(unittest.TestCase):
    def test_all_frontend_build_inputs_trigger_readiness(self):
        # These representative inputs affect npm build or cap sync, even when
        # the PR changes no frontend/src file.
        block = WORKFLOW.split("    paths:\n", 1)[1].split("\npermissions:", 1)[0]
        patterns = [ast.literal_eval(line.strip()[2:])
                    for line in block.splitlines() if line.strip().startswith("- ")]
        for changed in (
            "frontend/public/index.html",
            "frontend/scripts/generate-route-shells.mjs",
            "frontend/scripts/generate-release-manifest.mjs",
            "frontend/craco.config.js",
            "frontend/android/app/build.gradle",
            "frontend/capacitor.config.ts",
            "frontend/package-lock.json",
            "frontend/src/pages/games/Chess.jsx",
            ".github/workflows/android-build.yml",
            "tests/test_android_build_guard.py",
        ):
            with self.subTest(path=changed):
                self.assertTrue(any(fnmatch.fnmatchcase(changed, p) for p in patterns),
                                f"Native build input is not covered: {changed}")
        for changed in ("docs/notes.md", "scripts/verify-table-browser.cjs"):
            with self.subTest(path=changed):
                self.assertFalse(any(fnmatch.fnmatchcase(changed, p) for p in patterns))

    def test_workflow_is_read_only_and_never_publishes(self):
        self.assertIn("permissions:\n  contents: read", WORKFLOW)
        self.assertIn("pull_request:", WORKFLOW)
        self.assertNotIn("google_play", WORKFLOW.lower())
        self.assertNotIn("play_store", WORKFLOW.lower())
        self.assertNotIn(
            "publish", WORKFLOW.lower().replace("non-publishing", ""))
        self.assertNotIn("secrets.", WORKFLOW)

    def test_third_party_actions_are_pinned_to_reviewed_commits(self):
        expected = (
            "actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09 # v5",
            "actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020 # v4",
            "actions/setup-java@b6effb05e454b25005698d916606bdc6ffcbf961 # v5",
            "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4",
        )
        for action in expected:
            self.assertIn(f"uses: {action}", WORKFLOW)
        for line in WORKFLOW.splitlines():
            if "uses: actions/" in line:
                self.assertRegex(
                    line,
                    r"uses: actions/[a-z-]+@[0-9a-f]{40} # v[0-9]+$",
                )

    def test_android_iap_uses_its_own_public_revenuecat_key(self):
        self.assertIn("REACT_APP_REVENUECAT_IOS_KEY", IAP)
        self.assertIn("REACT_APP_REVENUECAT_ANDROID_KEY", IAP)
        self.assertIn("window.Capacitor.getPlatform", IAP)
        self.assertIn("revenueCatKeyForPlatform", IAP)
        self.assertIn("apiKey: revenueCatKey", IAP)
        self.assertIn('platform === "ios"', IAP)
        self.assertIn('platform === "android"', IAP)
        self.assertIn('"appl_"', IAP)
        self.assertIn('"goog_"', IAP)
        self.assertIn("key.startsWith(requiredPrefix)", IAP)
        self.assertNotIn("const REVENUECAT_KEY =", IAP)
        self.assertNotIn("only available in the iOS app", IAP)

    def test_google_play_runbook_keeps_signing_and_upload_owner_gated(self):
        for required in (
            "unsigned, non-publishing readiness AAB",
            "Never upload that readiness artifact to Google Play.",
            "com.rmcclassics.app",
            "compile_sdk=36",
            "target_sdk=36",
            "version_code",
            "sha256sum --check --strict app-release.aab.sha256",
            "jarsigner -verify -verbose -certs app-release.aab",
            "owner-approved consequential actions",
            "Do not paste keystores, passwords, service-account keys",
        ):
            self.assertIn(required, RUNBOOK)
        self.assertIn(
            "Google Play requires new apps and updates to target "
            "Android 16 / API level 36 from August 31, 2026",
            RUNBOOK,
        )

    def test_pull_request_build_is_bound_to_exact_head(self):
        source = (
            "${{ github.event.pull_request.head.sha || github.sha }}"
        )
        self.assertIn(f"SOURCE_COMMIT: {source}", WORKFLOW)
        self.assertIn("ref: ${{ env.SOURCE_COMMIT }}", WORKFLOW)
        checkout_block = WORKFLOW.split(
            "- uses: actions/checkout@fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09 # v5", 1)[1].split(
                "- name:", 1)[0]
        self.assertIn("persist-credentials: false", checkout_block)
        self.assertIn(
            'test "$(git rev-parse --verify \'HEAD^{commit}\')" '
            '= "$SOURCE_COMMIT"',
            WORKFLOW,
        )
        self.assertIn(
            "name: rmc-classics-android-readiness-"
            "${{ env.SOURCE_COMMIT }}",
            WORKFLOW,
        )
        checkout = WORKFLOW.index("ref: ${{ env.SOURCE_COMMIT }}")
        verify = WORKFLOW.index(
            'test "$(git rev-parse --verify \'HEAD^{commit}\')"'
        )
        build = WORKFLOW.index("./gradlew --no-daemon bundleRelease")
        self.assertLess(checkout, verify)
        self.assertLess(verify, build)

    def test_android_shell_and_bundle_are_built_from_locked_frontend(self):
        self.assertIn("uses: actions/setup-java@b6effb05e454b25005698d916606bdc6ffcbf961 # v5", WORKFLOW)
        self.assertIn("cache: gradle", WORKFLOW)
        for cache_input in (
            "frontend/android/**/*.gradle*",
            "frontend/android/**/gradle-wrapper.properties",
            "frontend/package-lock.json",
            ".github/workflows/android-build.yml",
        ):
            self.assertIn(cache_input, WORKFLOW)
        shell = WORKFLOW.index("- name: Generate and sync isolated Capacitor Android shell")
        java = WORKFLOW.index("- name: Setup Java 21")
        compile_bundle = WORKFLOW.index("- name: Compile non-publishing Android App Bundle")
        self.assertLess(shell, java)
        self.assertLess(java, compile_bundle)
        self.assertIn("npm install --global npm@10.9.4", WORKFLOW)
        self.assertIn(
            'test "$(npm --version)" = "10.9.4"', WORKFLOW)
        pin_npm = WORKFLOW.index("npm install --global npm@10.9.4")
        install_dependencies = WORKFLOW.index("run: npm ci")
        self.assertLess(pin_npm, install_dependencies)
        self.assertIn("run: npm ci", WORKFLOW)
        self.assertIn("run: npm run build", WORKFLOW)
        self.assertIn("./node_modules/.bin/cap add android", WORKFLOW)
        self.assertIn("./node_modules/.bin/cap sync android", WORKFLOW)
        self.assertIn("./gradlew --no-daemon bundleRelease", WORKFLOW)
        self.assertIn(
            'applicationId "com.rmcclassics.app"', WORKFLOW)
        self.assertIn(
            "app/build/outputs/bundle/release/app-release.aab", WORKFLOW)
        self.assertIn("VERSION_CODE=\"$(sed -nE", WORKFLOW)
        self.assertIn("VERSION_NAME=\"$(sed -nE", WORKFLOW)
        self.assertIn('test "$VERSION_CODE" -gt 0', WORKFLOW)
        self.assertIn('test -n "$VERSION_NAME"', WORKFLOW)
        self.assertIn("compileSdkVersion = 36", WORKFLOW)
        self.assertIn("targetSdkVersion = 36", WORKFLOW)
        self.assertIn('COMPILE_SDK="$(sed -nE', WORKFLOW)
        self.assertIn('TARGET_SDK="$(sed -nE', WORKFLOW)
        self.assertIn('test "$COMPILE_SDK" -ge 36', WORKFLOW)
        self.assertIn('test "$TARGET_SDK" -ge 36', WORKFLOW)
        self.assertNotIn("bundleDebug", WORKFLOW)
        self.assertNotIn("/bundle/debug/", WORKFLOW)

    def test_release_bundle_is_validated_and_must_remain_unsigned(self):
        self.assertIn('unzip -t "$AAB"', WORKFLOW)
        self.assertIn(
            "base/manifest/AndroidManifest.xml", WORKFLOW)
        self.assertIn(
            "^META-INF/[^/]+\\.(RSA|DSA|EC)$", WORKFLOW)
        self.assertIn(
            "Refusing signed artifact in non-publishing readiness workflow.",
            WORKFLOW,
        )
        validate_step = WORKFLOW.index('unzip -t "$AAB"')
        unsigned_step = WORKFLOW.index('test -z "$SIGNATURES"')
        hash_step = WORKFLOW.index('sha256sum "$AAB"')
        self.assertLess(validate_step, unsigned_step)
        self.assertLess(unsigned_step, hash_step)

    def test_bundle_receipt_binds_hash_to_exact_source_and_unsigned_state(self):
        for field in (
            "repository=${GITHUB_REPOSITORY}",
            "commit=$(git rev-parse --verify 'HEAD^{commit}')",
            "bundle_id=com.rmcclassics.app",
            "version_code=$VERSION_CODE",
            "version_name=$VERSION_NAME",
            "compile_sdk=$COMPILE_SDK",
            "target_sdk=$TARGET_SDK",
            "artifact=$AAB",
            "sha256=$BUNDLE_SHA256",
            "signing_state=unsigned-readiness-only",
        ):
            self.assertIn(field, WORKFLOW)
        self.assertIn(
            "frontend/android/android-readiness-metadata.txt",
            WORKFLOW,
        )
        receipt = WORKFLOW.index(
            '} > android-readiness-metadata.txt')
        retain = WORKFLOW.index(
            "      - name: Retain Android readiness evidence")
        self.assertLess(receipt, retain)

    def test_retained_evidence_set_is_verified_before_upload(self):
        verify_step = WORKFLOW.index(
            "      - name: Verify Android evidence set")
        retain_step = WORKFLOW.index(
            "      - name: Retain Android readiness evidence")
        self.assertLess(verify_step, retain_step)
        verification = WORKFLOW[verify_step:retain_step]
        self.assertIn(
            'test "$(git rev-parse --verify \'HEAD^{commit}\')" '
            '= "$SOURCE_COMMIT"',
            verification,
        )
        self.assertIn(
            "Retained Android evidence does not match the requested "
            "source commit.",
            verification,
        )
        self.assertIn(
            'test "$(wc -l < app-release.aab.sha256)" -eq 1',
            verification,
        )
        self.assertIn(
            "grep -Eq '^[0-9a-f]{64}  "
            "app/build/outputs/bundle/release/app-release\\.aab$'",
            verification,
        )
        self.assertIn(
            'test "$(wc -l < android-readiness-metadata.txt.sha256)" -eq 1',
            verification,
        )
        self.assertIn(
            "grep -Eq '^[0-9a-f]{64}  "
            "android-readiness-metadata\\.txt$'",
            verification,
        )
        self.assertIn(
            "sha256sum --check --strict app-release.aab.sha256",
            verification,
        )
        for field in (
            "repository=$GITHUB_REPOSITORY",
            "commit=$SOURCE_COMMIT",
            "bundle_id=com.rmcclassics.app",
            "version_code=$EXPECTED_VERSION_CODE",
            "version_name=$EXPECTED_VERSION_NAME",
            "compile_sdk=36",
            "target_sdk=36",
            "artifact=app/build/outputs/bundle/release/app-release.aab",
            "signing_state=unsigned-readiness-only",
        ):
            self.assertIn(field, verification)
        self.assertIn('unzip -t "$AAB"', verification)
        self.assertIn(
            "base/manifest/AndroidManifest.xml", verification)
        self.assertIn(
            "^META-INF/[^/]+\\.(RSA|DSA|EC)$", verification)
        self.assertIn(
            "Refusing signed artifact at evidence retention boundary.",
            verification,
        )
        retained_validation = verification.index('unzip -t "$AAB"')
        retained_hash = verification.index(
            "sha256sum --check --strict app-release.aab.sha256")
        self.assertLess(retained_validation, retained_hash)
        self.assertIn(
            "grep -Eq '^version_code=[1-9][0-9]*$' \"$METADATA\"",
            verification,
        )
        self.assertIn(
            "grep -Eq '^version_name=.+$' \"$METADATA\"",
            verification,
        )
        self.assertIn(
            "grep -Eq '^sha256=[0-9a-f]{64}$' \"$METADATA\"",
            verification,
        )
        self.assertIn(
            "grep -Eq '^commit=[0-9a-f]{40}$' \"$METADATA\"",
            verification,
        )
        self.assertIn("grep -Eq '^compile_sdk=", verification)
        self.assertIn("grep -Eq '^target_sdk=", verification)
        self.assertIn('test "$RECORDED_SHA" = "$ACTUAL_SHA"', verification)

    def test_bundle_receipt_is_hashed_and_retained(self):
        compile_step = WORKFLOW.index(
            "      - name: Compile non-publishing Android App Bundle")
        hash_step = WORKFLOW.index('sha256sum "$AAB"')
        retain_step = WORKFLOW.index(
            "      - name: Retain Android readiness evidence")
        self.assertLess(compile_step, hash_step)
        self.assertLess(hash_step, retain_step)
        self.assertIn(
            "sha256sum android-readiness-metadata.txt > \\",
            WORKFLOW,
        )
        self.assertIn(
            "sha256sum --check --strict "
            "android-readiness-metadata.txt.sha256",
            WORKFLOW,
        )
        self.assertIn(
            "frontend/android/android-readiness-metadata.txt.sha256",
            WORKFLOW,
        )
        receipt_hash = WORKFLOW.index(
            "sha256sum android-readiness-metadata.txt > \\"
        )
        verify_receipt = WORKFLOW.index(
            "sha256sum --check --strict "
            "android-readiness-metadata.txt.sha256"
        )
        self.assertLess(receipt_hash, verify_receipt)
        self.assertLess(verify_receipt, retain_step)
        self.assertIn("if-no-files-found: error", WORKFLOW)
        self.assertIn("retention-days: 30", WORKFLOW)


    def test_iap_provider_errors_are_not_exposed_to_users(self):
        # Actual purchase error sanitization is exercised by the runtime suite;
        # do not pin recovery guidance to an obsolete literal sentence.
        self.assertIn(
            'error: "Restore could not be completed. Try again."',
            IAP,
        )
        self.assertNotIn("return { ok: false, error: msg }", IAP)
        self.assertNotIn('err?.message || "Restore failed"', IAP)
        for raw_log in (
            'console.warn("RevenueCat configure failed:", err)',
            'console.warn("purchaseFreezePack failed:", err)',
            'console.warn("Freeze pack purchased; credit sync pending:", err)',
            'console.warn("restorePurchases failed:", err)',
        ):
            self.assertNotIn(raw_log, IAP)
        for safe_log in (
            'console.warn("RevenueCat configure failed")',
            'console.warn("purchaseFreezePack failed")',
            'console.warn("Freeze pack purchased; credit sync pending")',
            'console.warn("restorePurchases failed")',
        ):
            self.assertIn(safe_log, IAP)

    def test_iap_switches_provider_identity_between_local_accounts(self):
        configure_request = IAP[
            IAP.index("async function configureIAPRequest"):
            IAP.index("/** Configure RevenueCat with the logged-in user's stable ID.")
        ]
        switch = configure_request[
            configure_request.index("if (configured) {"):
            configure_request.index("  try {\n    await Purchases.configure")
        ]
        self.assertIn(
            "await Purchases.logIn({ appUserID: normalizedUserId })",
            switch,
        )
        self.assertIn("configuredUserId = normalizedUserId", switch)
        self.assertNotIn("configured = false", switch)
        self.assertIn('configuredUserId = ""', switch)
        self.assertIn('console.warn("RevenueCat user switch failed")', switch)
        self.assertLess(
            switch.index("await Purchases.logIn"),
            switch.index("configuredUserId = normalizedUserId"),
        )
        switch_failure = switch.split(
            'console.warn("RevenueCat user switch failed")', 1
        )[0].rsplit("} catch {", 1)[1]
        self.assertIn('configuredUserId = "";', switch_failure)
        self.assertNotIn("configured = false", switch_failure)

    def test_purchase_binds_selected_product_to_requested_identifier(self):
        purchase = IAP[
            IAP.index("export async function purchaseFreezePack"):
            IAP.index("/** Restore purchases")
        ]
        self.assertIn("products?.find(", purchase)
        self.assertIn(
            "candidate?.identifier === IAP_PRODUCTS.FREEZE_PACK_5.id",
            purchase,
        )
        self.assertNotIn("products?.[0]", purchase)
        self.assertLess(
            purchase.index("products?.find("),
            purchase.index("Purchases.purchaseStoreProduct({ product })"),
        )

    def test_iap_sync_accepts_only_nonnegative_integer_counters(self):
        self.assertIn("function validatedSyncPayload(data)", IAP)
        self.assertIn("Number.isSafeInteger(freezesAvailable)", IAP)
        self.assertIn("freezesAvailable < 0", IAP)
        self.assertIn("Number.isSafeInteger(credited)", IAP)
        self.assertIn("credited < 0", IAP)
        self.assertEqual(
            IAP.count('throw new Error("invalid_iap_sync_response")'),
            2,
        )
        self.assertEqual(IAP.count("return { ok: true, ...sync };"), 2)
        self.assertNotIn(
            "freezes_available: data.freezes_available",
            IAP,
        )
        self.assertNotIn("credited: data.credited", IAP)

    def test_restore_fails_closed_before_loading_unconfigured_store(self):
        restore = IAP[IAP.index("export async function restorePurchases"):]
        key_gate = restore.index(
            "if (!revenueCatKeyForPlatform() || !configured || !configuredUserId)"
        )
        store_load = restore.index("const Purchases = await getPurchases()")
        self.assertLess(key_gate, store_load)
        self.assertIn("Purchases are temporarily unavailable.", restore)

    def test_iap_requires_configured_stable_user_before_store_calls(self):
        normalizer = IAP[
            IAP.index("function normalizedIAPUserId"):
            IAP.index("/** Configure one serialized RevenueCat identity request.")
        ]
        self.assertIn(
            'if (typeof userId !== "string") return "";',
            normalizer,
        )
        self.assertIn("const value = userId.trim();", normalizer)
        configure_request = IAP[
            IAP.index("async function configureIAPRequest"):
            IAP.index("/** Configure RevenueCat with the logged-in user's stable ID.")
        ]
        configure = IAP[
            IAP.index("export async function configureIAP"):
            IAP.index("/** Buy the 5-pack")
        ]
        self.assertIn("!normalizedUserId", configure_request)
        self.assertIn("appUserID: normalizedUserId", configure_request)
        self.assertIn('let configuredUserId = "";', IAP)
        self.assertIn("configuredUserId === normalizedUserId", configure_request)
        self.assertIn("configuredUserId !== normalizedUserId", configure)
        self.assertIn('configuredUserId = "";', configure)
        self.assertIn("configuredUserId = normalizedUserId", configure_request)
        missing_identity_gate = configure_request.index(
            "if (!normalizedUserId || !revenueCatKey) {"
        )
        clear_identity = configure_request.index(
            'configuredUserId = "";', missing_identity_gate
        )
        reject_configuration = configure_request.index(
            "return false;", clear_identity
        )
        self.assertLess(missing_identity_gate, clear_identity)
        self.assertLess(clear_identity, reject_configuration)

        purchase = IAP[
            IAP.index("export async function purchaseFreezePack"):
            IAP.index("/** Restore purchases")
        ]
        restore = IAP[IAP.index("export async function restorePurchases"):]
        for flow in (purchase, restore):
            identity_gate = flow.index(
                "if (!revenueCatKeyForPlatform() || !configured || !configuredUserId)"
            )
            store_load = flow.index("const Purchases = await getPurchases()")
            self.assertLess(identity_gate, store_load)
            self.assertIn(
                "Purchases are temporarily unavailable.",
                flow[:store_load],
            )

    def test_fresh_authentication_configures_iap_without_restart(self):
        login = AUTH_CONTEXT.split(
            "  const login = async", 1
        )[1].split("  const register = async", 1)[0]
        register = AUTH_CONTEXT.split(
            "  const register = async", 1
        )[1].split("  const logout =", 1)[0]
        for flow in (login, register):
            self.assertIn('localStorage.setItem("rmc_token", data.token)', flow)
            self.assertIn("setUser(data.user)", flow)
            self.assertIn("await configureIAP(data.user?.id)", flow)
            self.assertLess(
                flow.index("setUser(data.user)"),
                flow.index("await configureIAP(data.user?.id)"),
            )
            self.assertLess(
                flow.index("await configureIAP(data.user?.id)"),
                flow.index("return { ok: true }"),
            )
        self.assertEqual(
            AUTH_CONTEXT.count("await configureIAP(data.user?.id)"),
            3,
        )
        self.assertNotIn("void configureIAP(data.user?.id)", AUTH_CONTEXT)

    def test_google_play_runbook_binds_signed_build_to_android_revenuecat_key(self):
        self.assertIn("REACT_APP_REVENUECAT_ANDROID_KEY", RUNBOOK)
        self.assertIn("goog_", RUNBOOK)
        self.assertIn("REACT_APP_REVENUECAT_IOS_KEY", RUNBOOK)
        self.assertIn("appl_", RUNBOOK)
        self.assertIn("must fail closed", RUNBOOK)
        self.assertIn("without recording the full key", RUNBOOK)
        self.assertIn("verify_android_revenuecat_key.py", RUNBOOK)
        self.assertIn("android_revenuecat_key_sha256=", RUNBOOK)


if __name__ == "__main__":
    unittest.main()

