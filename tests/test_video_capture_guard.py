"""No browser, network or provider activity in these capture guard tests."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('video_capture', Path(__file__).resolve().parents[1] / 'scripts/generate_video.py')
video = importlib.util.module_from_spec(spec)
spec.loader.exec_module(video)


class VideoCaptureGuardTests(unittest.TestCase):
    def test_missing_configuration_stops_before_output_or_browser(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / 'new'
            with patch.dict(video.os.environ, {'VIDEO_OUT_DIR': str(out)}, clear=True):
                with self.assertRaises(ValueError):
                    video.record()
            self.assertFalse(out.exists())

    def test_rejects_unsafe_or_ambiguous_origins(self):
        with tempfile.TemporaryDirectory() as root:
            for origin in ['http://example.com', 'https://user:pass@example.com', 'https://example.com/login', 'https://example.com?token=x', 'https://example.com#x', 'file:///tmp/test', 'https://']:
                with self.subTest(origin=origin), self.assertRaises(ValueError):
                    video.configure({'VIDEO_BASE_URL': origin, 'VIDEO_OUT_DIR': root + '/new'})

    def test_existing_directory_is_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            marker = Path(root) / 'browser-reference.mp4'
            marker.write_bytes(b'existing evidence')
            with self.assertRaises(ValueError):
                video.configure({'VIDEO_BASE_URL': 'https://example.com', 'VIDEO_OUT_DIR': root})
            self.assertEqual(marker.read_bytes(), b'existing evidence')

    def test_explicit_origin_and_new_directory(self):
        with tempfile.TemporaryDirectory() as root:
            for origin in ['https://example.com/', 'http://localhost:3000', 'http://127.0.0.1:3000']:
                video.configure({'VIDEO_BASE_URL': origin, 'VIDEO_OUT_DIR': root + '/new'})
                self.assertEqual(video.BASE_URL, origin.rstrip('/'))
                self.assertFalse(video.OUT_DIR.exists())

    def test_redirect_or_failed_response_rejects_scene(self):
        video.BASE_URL = 'https://example.com'
        for url, response in [('https://other.example/library', Mock(ok=True)), ('https://example.com/login', Mock(ok=True)), ('https://example.com/library', Mock(ok=False)), ('https://example.com/library', None)]:
            page = Mock(url=url)
            page.goto.return_value = response
            with self.assertRaises(RuntimeError):
                video.navigate(page, '/library', '#game')
            page.wait_for_selector.assert_not_called()

    def test_scene_requires_expected_element(self):
        video.BASE_URL = 'https://example.com'
        page = Mock(url='https://example.com/library')
        page.goto.return_value = Mock(ok=True)
        page.wait_for_selector.side_effect = TimeoutError('missing game')
        with self.assertRaises(TimeoutError):
            video.navigate(page, '/library', '#game')


if __name__ == '__main__':
    unittest.main()
