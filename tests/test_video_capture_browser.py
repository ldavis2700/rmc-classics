"""Real Chromium/FFmpeg pipeline on localhost synthetic pages, not RMC gameplay."""
import hashlib
import http.server
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('video', Path(__file__).resolve().parents[1] / 'scripts/generate_video.py')
video = importlib.util.module_from_spec(spec)
spec.loader.exec_module(video)
ROUTES = {'/': 'hero-tag', '/play/jenga': 'jenga-canvas', '/library': 'game-card-chess', '/play/chess': 'chess-board', '/play/memory': 'memory-board', '/leaderboard': 'leaderboard-list'}


class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def do_GET(self):
        if self.path not in ROUTES:
            self.send_error(404)
            return
        self.server.visited.append(self.path)
        if self.server.fail_scene and self.path == '/play/jenga':
            self.send_error(503, 'Controlled fixture failure')
            return
        body = ('<!doctype html><html><body style="background:#123456;color:white;font:20px sans-serif">'
                '<h1>SYNTHETIC PIPELINE TEST</h1><p>NOT RMC RELEASE FOOTAGE</p>'
                f'<div style="height:200px" data-testid="{ROUTES[self.path]}">{self.path}</div>'
                '<button data-testid="jenga-pull-btn">Fixture interaction</button></body></html>')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.end_headers()
        self.wfile.write(body.encode())


class VideoBrowserTests(unittest.TestCase):
    def test_real_record_encode_probe_decode_and_scene_failure(self):
        # Fail explicitly if this acceptance environment lacks prerequisites.
        self.assertIsNotNone(shutil.which('ffmpeg'))
        self.assertIsNotNone(shutil.which('ffprobe'))
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
        server.visited, server.fail_scene = [], False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as root:
                output = Path(root) / 'success'
                env = {'VIDEO_BASE_URL': f'http://127.0.0.1:{server.server_port}', 'VIDEO_OUT_DIR': str(output)}
                with patch.dict(os.environ, env):
                    video.record()
                self.assertEqual(server.visited, list(ROUTES))
                receipt = json.loads((output / 'capture-receipt.json').read_text())
                media = output / 'browser-reference.mp4'
                self.assertEqual(receipt['files_sha256'][media.name], hashlib.sha256(media.read_bytes()).hexdigest())
                for flag in ['signed_device_verified', 'production_deployment_verified', 'resubmission_ready']:
                    self.assertIs(receipt[flag], False)
                probe = json.loads(subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(media)], check=True, capture_output=True, text=True, timeout=30).stdout)
                self.assertEqual(len(probe['streams']), 1)
                stream = probe['streams'][0]
                self.assertEqual((stream['codec_name'], stream['width'], stream['height'], stream['pix_fmt']), ('h264', 1080, 1920, 'yuv420p'))
                self.assertEqual(stream['r_frame_rate'], '30/1')
                duration = float(probe['format']['duration'])
                self.assertGreater(duration, 10)
                self.assertLessEqual(duration, 20.1)
                subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(media), '-f', 'null', '-'], check=True, capture_output=True, timeout=60)
                for second in [2, 8]:
                    subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(second), '-i', str(media), '-frames:v', '1', str(output / f'fixture-frame-{second}.png')], check=True, capture_output=True, timeout=30)
                # A real failed navigation must not reach encoding or issue a receipt.
                failed = Path(root) / 'failure'
                server.fail_scene, server.visited = True, []
                with patch.dict(os.environ, {**env, 'VIDEO_OUT_DIR': str(failed)}), patch.object(video.subprocess, 'run') as encoder:
                    with self.assertRaisesRegex(RuntimeError, 'navigation'):
                        video.record()
                    encoder.assert_not_called()
                self.assertEqual(server.visited, ['/', '/play/jenga'])
                self.assertFalse((failed / 'capture-receipt.json').exists())
                self.assertFalse((failed / 'browser-reference.mp4').exists())
                evidence = {'scope': 'synthetic-localhost-video-pipeline-only', 'candidate_commit': os.environ.get('RMC_CAPTURE_CANDIDATE'), 'run_id': os.environ.get('GITHUB_RUN_ID'), 'actual_duration_seconds': duration, 'codec': stream['codec_name'], 'width': stream['width'], 'height': stream['height'], 'decode_passed': True, 'controlled_scene_failure_passed': True, 'signed_device_verified': False, 'production_deployment_verified': False, 'resubmission_ready': False}
                (output / 'pipeline-test.json').write_text(json.dumps(evidence, indent=2) + '\n')
                if os.environ.get('RMC_VIDEO_FIXTURE_DIR'):
                    shutil.copytree(output, os.environ['RMC_VIDEO_FIXTURE_DIR'])
                print('PASS: synthetic video recorded, encoded, probed, fully decoded; real scene failure produced no completion receipt')
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
