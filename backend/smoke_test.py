"""End-to-end smoke test with no AI models and no audio hardware.

    python smoke_test.py

Feeds synthetic speech-like audio through the pipeline with the mock speech
engine and the pass-through translator, then checks the emitted subtitles.
"""

from __future__ import annotations

import json
import math
import sys
import threading
import time

import numpy as np

from captionbot.pipeline import CaptionPipeline
from captionbot.settings import Settings

SAMPLE_RATE = 16000
CHUNK_MS = 100

results: list[str] = []


def check(condition: bool, label: str, detail: str = "") -> None:
    results.append(f"{'PASS' if condition else 'FAIL'} {label}")
    print(results[-1] + (f" -- {detail}" if detail and not condition else ""))


class FakeCapture:
    """Plays a scripted tone/silence pattern instead of using WASAPI."""

    def __init__(self, on_chunk, on_level, on_error, *, sample_rate=16000, chunk_ms=100, device=None):
        self.on_chunk = on_chunk
        self.on_level = on_level
        self.on_error = on_error
        self.sample_rate = sample_rate
        self.chunk_ms = chunk_ms
        self.running = False
        self.device_name = "fake loopback"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, device=None):
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.running = False

    def _run(self):
        frames = int(self.sample_rate * self.chunk_ms / 1000)
        pattern = [(1.0, 0.15), (0.8, 0.0), (1.2, 0.15), (0.9, 0.0)]
        for seconds, amplitude in pattern:
            count = int(seconds * 1000 / self.chunk_ms)
            for _ in range(count):
                if self._stop.is_set():
                    return
                t = np.arange(frames) / self.sample_rate
                chunk = (amplitude * np.sin(2 * math.pi * 220 * t)).astype(np.float32)
                self.on_chunk(chunk)
                self.on_level(-20.0 if amplitude else -80.0, 0.1 if amplitude else 0.0)
                time.sleep(0.002)
        self.running = False


def main() -> int:
    events: list[dict] = []
    lock = threading.Lock()

    def emit(event: dict) -> None:
        with lock:
            events.append(event)

    settings = Settings()
    settings.asr.engine = "mock"
    settings.capture.chunk_ms = CHUNK_MS
    settings.translation.engine = "passthrough"
    settings.translation.primary_language = "es"
    settings.translation.secondary_enabled = True
    settings.translation.secondary_language = "de"

    pipeline = CaptionPipeline(settings, emit, capture_factory=FakeCapture)
    started = pipeline.start()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        with lock:
            finals = [e for e in events if e["type"] == "subtitle" and e["subtitle"]["final"]]
        if len(finals) >= 2:
            break
        time.sleep(0.05)
    time.sleep(0.3)
    pipeline.stop()
    pipeline.close()

    with lock:
        snapshot = list(events)

    subtitles = [e["subtitle"] for e in snapshot if e["type"] == "subtitle"]
    partials = [s for s in subtitles if not s["final"]]
    finals = [s for s in subtitles if s["final"]]
    errors = [e for e in snapshot if e["type"] == "error"]

    check(bool(partials), "partial subtitle emitted")
    check(len(finals) >= 2, f"at least two final subtitles (got {len(finals)})")
    check(all(s["source"] for s in finals), "every final subtitle has text")
    check(all("es" in s["translations"] and "de" in s["translations"] for s in finals), "both target languages present")
    check(all(s["translations"].get("es") == s["source"] for s in finals), "pass-through translation copies the source")
    check(all(s["language"] == "en" for s in finals), "spoken language reported")
    check(all(0 <= s["latency_ms"] < 15000 for s in finals), "latency measured per subtitle")
    check(all(0 <= s["start"] <= s["end"] for s in finals), "subtitle timestamps are ordered")
    levels = [e for e in snapshot if e["type"] == "level"]
    check(len(levels) >= 10, f"audio level events emitted (got {len(levels)})")
    check(any(e["speaking"] for e in levels), "speech activity flag reported while speech runs")
    check(len({s["id"] for s in finals}) == len(finals), "each final subtitle has its own id")
    check(all(e["scope"] != "asr" for e in errors), "no speech engine errors")
    revision_ids = {s["id"] for s in subtitles}
    check(all(max(s["revision"] for s in subtitles if s["id"] == i) >= 1 for i in revision_ids), "revision numbers are positive")
    check(started["device"] == "fake loopback", "start status reports the capture device", json.dumps(started)[:300])
    check(pipeline.status()["device"] is None, "stopped pipeline reports no capture device")

    # Unknown settings must be rejected, known partial updates must merge.
    try:
        pipeline.update_settings({"overlay": {"font_size": 40}})
        ok = pipeline.settings.overlay.font_size == 40 and pipeline.settings.capture.chunk_ms == CHUNK_MS
    except Exception:
        ok = False
    check(ok, "partial settings update merges and keeps other values")
    try:
        pipeline.update_settings({"overlay": {"font_size": -5}})
        check(False, "invalid settings are rejected")
    except ValueError:
        check(True, "invalid settings are rejected")

    failed = [line for line in results if line.startswith("FAIL")]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
