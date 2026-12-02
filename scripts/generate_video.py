"""Record guest browser-reference footage; never signed-device or Apple evidence.

Set VIDEO_BASE_URL to an authorized test origin and VIDEO_OUT_DIR to a new
output directory. No account credentials are used. Failures produce no completion
receipt. Inspect every scene and verify store requirements separately.
"""
from __future__ import annotations
import os
import hashlib
import json
from urllib.parse import urlsplit
import shutil
import subprocess
from pathlib import Path

BASE_URL = OUT_DIR = TMP_DIR = FINAL_MP4 = None
CSS_W, CSS_H = 390, 844


def configure(env):
    global BASE_URL, OUT_DIR, TMP_DIR, FINAL_MP4
    if any(not env.get(k, "").strip() for k in ("VIDEO_BASE_URL", "VIDEO_OUT_DIR")):
        raise ValueError("Set VIDEO_BASE_URL and VIDEO_OUT_DIR explicitly.")
    url = env["VIDEO_BASE_URL"].rstrip("/")
    parsed = urlsplit(url)
    if (parsed.scheme not in ("https", "http") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path or
            (parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"))):
        raise ValueError("Use an HTTPS origin, or HTTP localhost, without credentials or paths.")
    out = Path(env["VIDEO_OUT_DIR"])
    if out.exists():
        raise ValueError("Choose a new output directory; existing footage is never overwritten.")
    BASE_URL, OUT_DIR = url, out
    TMP_DIR, FINAL_MP4 = out / "_video_tmp", out / "browser-reference.mp4"


def navigate(page, path, selector):
    target = f"{BASE_URL}{path}"
    response = page.goto(target, wait_until="domcontentloaded", timeout=20000)
    expected, actual = urlsplit(target), urlsplit(page.url)
    if (response is None or not response.ok
            or (actual.scheme, actual.netloc, actual.path) !=
               (expected.scheme, expected.netloc, expected.path)):
        raise RuntimeError("Video navigation did not reach the expected origin and route")
    page.wait_for_selector(selector, timeout=5000)


def scroll_slow(page, distance=400, ms=1500):
    """Smooth scroll for cinematic effect."""
    steps = 30
    for i in range(steps):
        page.evaluate(f"window.scrollBy(0, {distance / steps})")
        page.wait_for_timeout(ms // steps)


def record():
    configure(os.environ)
    OUT_DIR.mkdir(parents=True, exist_ok=False)
    TMP_DIR.mkdir()
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=shutil.which("google-chrome") or shutil.which("chromium"),
            headless=True,
        )
        context = browser.new_context(
            viewport={"width": CSS_W, "height": CSS_H},
            device_scale_factor=1,
            is_mobile=True,
            has_touch=True,
            record_video_dir=str(TMP_DIR),
            record_video_size={"width": CSS_W, "height": CSS_H},
            user_agent=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
            ),
        )
        page = context.new_page()

        # No login for the video - all games are playable as guest and it avoids
        # a "Welcome back!" toast leaking into the reel.

        # === Video timeline — Tumble Tower is the hero moment, early in the reel ===

        # Scene 1: HERO (2s)
        navigate(page, '/', "[data-testid='hero-tag']")
        page.wait_for_timeout(2000)

        # Scene 2: TUMBLE TOWER — physics collapse hero moment (7s)
        navigate(page, '/play/jenga', "[data-testid='jenga-canvas']")
        page.wait_for_timeout(2000)  # tower renders + settles
        canvas = page.locator("[data-testid='jenga-canvas']")
        box = canvas.bounding_box()
        if not box:
            raise RuntimeError("Tumble Tower canvas is not visible")
        page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.78)
        page.wait_for_timeout(700)
        page.locator("[data-testid='jenga-pull-btn']").click()
        page.wait_for_timeout(3500)

        # Scene 3: LIBRARY brief scroll (2.5s)
        navigate(page, '/library', "[data-testid='game-card-chess']")
        page.wait_for_timeout(700)
        scroll_slow(page, distance=350, ms=1200)
        page.wait_for_timeout(200)

        # Scene 4: CHESS (2s)
        navigate(page, '/play/chess', "[data-testid='chess-board']")
        page.wait_for_timeout(2000)

        # Scene 5: MEMORY MATCH (2s)
        navigate(page, '/play/memory', "[data-testid='memory-board']")
        page.wait_for_timeout(2000)

        # Scene 6: LEADERBOARD (2s)
        navigate(page, '/leaderboard', "[data-testid='leaderboard-list']")
        page.wait_for_timeout(2000)

        context.close()
        browser.close()

    # Find the recorded webm
    webms = list(TMP_DIR.glob("*.webm"))
    if len(webms) != 1:
        raise RuntimeError("Expected exactly one webm recording")
    raw = webms[0]
    print(f"Raw recording: {raw} ({raw.stat().st_size / 1024 / 1024:.1f} MB)")

    # Trim first 1s (about:blank flash) + take next 20s, re-encode to H.264 mp4
    cmd = [
        "ffmpeg", "-n",
        "-ss", "1",
        "-i", str(raw),
        "-t", "20",             # 20-second clip
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "22",
        "-pix_fmt", "yuv420p",  # Standard playback format
        "-vf", "scale=-2:1920:flags=lanczos,pad=1080:1920:(ow-iw)/2:0:black,setsar=1",
        "-r", "30",             # 30 fps
        "-movflags", "+faststart",
        "-an",                  # no audio (App Previews may be silent)
        str(FINAL_MP4),
    ]
    print(f"\n$ {' '.join(cmd)}")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        print("FFMPEG STDERR:", result.stderr[-1500:])
        raise RuntimeError("ffmpeg failed")

    if not FINAL_MP4.is_file() or FINAL_MP4.stat().st_size == 0:
        raise RuntimeError("ffmpeg produced no usable output")
    shutil.rmtree(TMP_DIR, ignore_errors=True)
    size_mb = FINAL_MP4.stat().st_size / 1024 / 1024
    print(f"\nBrowser reference video: {FINAL_MP4} ({size_mb:.1f} MB)")
    print("Encoding target: 20s · 1080x1920 · H.264 · 30fps · Silent; inspect output separately")
    (OUT_DIR / "capture-receipt.json").write_text(json.dumps({
        "capture_type": "chromium_guest_browser_reference",
        "base_url": BASE_URL,
        "signed_device_verified": False,
        "production_deployment_verified": False,
        "resubmission_ready": False,
        "files_sha256": {FINAL_MP4.name: hashlib.sha256(FINAL_MP4.read_bytes()).hexdigest()},
        "limitations": "Trimmed, scaled and padded browser footage; manually inspect all scenes. Not Apple upload acceptance.",
    }, indent=2) + "\n")
    print("Browser reference only; not signed-device evidence or verified Apple upload media.")


if __name__ == "__main__":
    record()

