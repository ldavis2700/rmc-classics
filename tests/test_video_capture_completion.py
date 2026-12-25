"""Recorder lifecycle tests with fake browser/encoder; not media acceptance."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location('video_capture', Path(__file__).resolve().parents[1] / 'scripts/generate_video.py')
video = importlib.util.module_from_spec(spec)
spec.loader.exec_module(video)


class CompletionTests(unittest.TestCase):
    def exercise(self, mode):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / 'new'
            manager = MagicMock()
            context = manager.__enter__.return_value.chromium.launch.return_value.new_context.return_value
            page = context.new_page.return_value
            page.locator.return_value.bounding_box.return_value = dict(x=0, y=0, width=100, height=100)
            if mode == 'missing_canvas':
                page.locator.return_value.bounding_box.return_value = None
            def close():
                if mode != 'missing_recording':
                    (video.TMP_DIR / 'fixture.webm').write_bytes(b'fake recording')
            context.close.side_effect = close
            visited = []
            def navigate(page, path, selector):
                visited.append(path)
                if mode == 'scene_failure' and path == '/library':
                    raise RuntimeError('fixture scene failure')
            def encode(cmd, **kwargs):
                self.assertIn('-n', cmd)
                self.assertEqual(kwargs['timeout'], 120)
                if mode == 'timeout':
                    raise subprocess.TimeoutExpired(cmd, 120)
                if mode == 'encoder_failure':
                    video.FINAL_MP4.write_bytes(b'partial output')
                    return types.SimpleNamespace(returncode=1, stderr='fixture failure')
                if mode != 'missing_output':
                    video.FINAL_MP4.write_bytes(b'' if mode == 'empty_output' else b'fake encoded bytes')
                return types.SimpleNamespace(returncode=0, stderr='')
            api = types.ModuleType('playwright.sync_api')
            api.sync_playwright = lambda: manager
            with patch.dict(sys.modules, {'playwright': types.ModuleType('playwright'), 'playwright.sync_api': api}), patch.dict(video.os.environ, {'VIDEO_BASE_URL': 'http://127.0.0.1:9999', 'VIDEO_OUT_DIR': str(out)}, clear=True), patch.object(video, 'navigate', side_effect=navigate), patch.object(video.subprocess, 'run', side_effect=encode) as encoder:
                if mode == 'success':
                    video.record()
                else:
                    with self.assertRaises((RuntimeError, subprocess.TimeoutExpired)):
                        video.record()
            receipt = out / 'capture-receipt.json'
            if mode != 'success':
                self.assertFalse(receipt.exists())
                if mode in ('scene_failure', 'missing_canvas', 'missing_recording'):
                    encoder.assert_not_called()
                if mode == 'scene_failure':
                    self.assertEqual(visited, ['/', '/play/jenga', '/library'])
                if mode == 'encoder_failure':
                    self.assertEqual(video.FINAL_MP4.read_bytes(), b'partial output')
                return
            self.assertEqual(visited, ['/', '/play/jenga', '/library', '/play/chess', '/play/memory', '/leaderboard'])
            data = json.loads(receipt.read_text())
            self.assertEqual(data['capture_type'], 'chromium_guest_browser_reference')
            for flag in ('signed_device_verified', 'production_deployment_verified', 'resubmission_ready'):
                self.assertIs(data[flag], False)
            self.assertEqual(data['files_sha256'], {'browser-reference.mp4': hashlib.sha256(b'fake encoded bytes').hexdigest()})
            self.assertFalse(video.TMP_DIR.exists())
            # A completed capture must also remain protected from a rerun.
            before = receipt.read_bytes()
            with self.assertRaises(ValueError):
                video.configure({'VIDEO_BASE_URL': 'http://127.0.0.1:9999', 'VIDEO_OUT_DIR': str(out)})
            self.assertEqual(receipt.read_bytes(), before)

    def test_scene_failure_has_no_receipt(self): self.exercise('scene_failure')
    def test_missing_canvas_has_no_receipt(self): self.exercise('missing_canvas')
    def test_missing_recording_has_no_receipt(self): self.exercise('missing_recording')
    def test_encoder_failure_partial_output_has_no_receipt(self): self.exercise('encoder_failure')
    def test_encoder_timeout_has_no_receipt(self): self.exercise('timeout')
    def test_missing_output_has_no_receipt(self): self.exercise('missing_output')
    def test_empty_output_has_no_receipt(self): self.exercise('empty_output')
    def test_success_hash_flags_and_rerun_protection(self): self.exercise('success')


if __name__ == '__main__':
    unittest.main()
