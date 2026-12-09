# CaptionBot

CaptionBot is a Windows desktop app that puts live subtitles over any program.
It listens to the sound your computer plays, turns speech into text, translates
that text into one or two languages, and draws the result in a transparent
window on top of other windows. The audio never leaves the machine: speech
recognition and translation run locally with free, open-source models.

Use it for videos, streams, games or calls in a language you do not speak, or
to follow a film in your own language.

## What it does

- Captures the system audio output (WASAPI loopback), so it works with any app:
  browsers, players, games, Discord, and so on.
- Detects when someone speaks and cuts the audio into utterances. No speech, no
  model work.
- Transcribes speech with Faster-Whisper (local, offline after the model is
  downloaded).
- Translates each finished sentence into a first language and, if enabled, a
  second language with NLLB-200.
- Shows the translation, and optionally the original text, in a transparent,
  always-on-top, click-through overlay near the bottom of the screen.
- Keeps one subtitle line per utterance: partial text is replaced by better text
  and then by the final sentence, instead of piling up.
- Starts capture, changes languages and changes the overlay look from a
  settings window.

## How it works

```
system audio
   |
   v
[audio capture]  WASAPI loopback, mono 16 kHz, 100 ms chunks, dBFS level
   |
   v
[segmenter]      energy voice detection; cuts utterances at 500 ms of silence;
   |             emits partial snapshots every 700 ms and a final clip
   v
[work queue]     newest partials win, finals are never dropped
   |
   v
[speech recognition]  Faster-Whisper (CTranslate2), one engine instance
   |
   v
[translation]    NLLB-200 into 1-2 target languages, with an LRU cache
   |
   v
[WebSocket]      subtitle / status / level / error / settings events
   |
   v
[Electron]       settings window  +  transparent overlay window
```

**Threads, not async.** Audio capture and model inference are blocking calls, so
each gets its own thread. The capture thread only reads audio and measures the
level; a slow model can never make the audio device stutter. A third, small
thread sends the status (uptime, model readiness) to the windows every 2 s.

**Stable subtitle ids.** Partials and the final result of one utterance share an
id and increase `revision`. The overlay replaces a line instead of adding one.
Repeated final text is dropped, and a tail of three words or fewer is merged
into the previous subtitle so the translation keeps its context.

**Lazy models.** The app and the windows start in seconds. The speech model
loads on the first utterance and the translation model on the first sentence;
until then the status shows `not loaded`. A missing or broken model shows an
error in the window instead of crashing the app.

**One backend, two clients.** The Python backend serves HTTP for settings and
one WebSocket (`/ws`) for events. The settings window and the overlay are two
separate clients of the same socket.

### Main parts

| Path | Role |
|---|---|
| `backend/captionbot/audio/` | loopback device discovery, capture, voice detection |
| `backend/captionbot/asr/` | speech engines (`faster-whisper`, `mock`) |
| `backend/captionbot/translate/` | translators (`nllb`, `passthrough`), cache |
| `backend/captionbot/pipeline.py` | threads, ordering, dedupe, events |
| `backend/captionbot/server.py` | REST and WebSocket API |
| `backend/captionbot/settings.py` | validated settings, JSON persistence |
| `frontend/electron/` | Electron main process, windows, shortcuts |
| `frontend/src/settings/` | settings window (React) |
| `frontend/src/overlay/` | subtitle overlay (React) |
| `backend/smoke_test.py` | end-to-end test with no models and no audio hardware |

### Requirements

- Windows 10 or 11 (the audio capture uses WASAPI loopback).
- Python 3.10 or newer, 64-bit. Python 3.14 is tested.
- Node.js 18 or newer with npm (Node 24 is tested).
- About 3 GB of disk for the two models, and 4-6 GB of RAM for the translation
  model.
- CPU only is enough. A CUDA GPU makes it much faster.

## Build and run

From the repository root, in PowerShell or Git Bash:

```bash
# 1. Python environment
python -m venv venv

# 2. Backend core: FastAPI, uvicorn, numpy, soundcard
venv/Scripts/python.exe -m pip install -r backend/requirements.txt

# 3. AI packages: Faster-Whisper, CTranslate2, transformers, sentencepiece
venv/Scripts/python.exe -m pip install -r backend/requirements-ai.txt

# 4. NLLB translation needs PyTorch (CPU build is fine)
venv/Scripts/python.exe -m pip install torch

# 5. Frontend
cd frontend
npm install

# 6. Start the app (builds the windows, then starts Electron)
npm start
```

Electron starts the Python backend itself:

```
venv/Scripts/python.exe -m captionbot --port 8765
```

so you do not start the backend by hand. To run only the backend, for API work:

```bash
cd backend
../venv/Scripts/python.exe -m captionbot --port 8765
```

### Models

The models download on first use and are then reused. Their default location is
`%USERPROFILE%\.cache\huggingface`. To keep them on another drive, set
`HF_HOME` before starting the app:

```bash
setx HF_HOME "D:\AI\captionbot-models"
```

Sizes: Whisper `small` about 460 MB, NLLB-200 distilled 600M about 2.4 GB.
To download them ahead of time:

```bash
# speech
venv/Scripts/python.exe -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"

# translation
venv/Scripts/hf.exe download facebook/nllb-200-distilled-600M --exclude "*.md" --exclude "*.h5"
```

If a download is interrupted, run the `hf download` command again. Run it to
the end before you use the app; a partly downloaded model stays `not loaded`.

### Run without models

Set `asr.engine` to `mock` and `translation.engine` to `passthrough` to test the
pipeline with no downloads at all:

```bash
cd backend
../venv/Scripts/python.exe smoke_test.py      # 17 checks, no hardware needed
```

### Ports and shortcuts

- HTTP and WebSocket: `127.0.0.1:8765`. Change it with `CAPTIONBOT_PORT`.
- `Ctrl+Shift+S`: show or hide the overlay.
- `Ctrl+Shift+L`: turn click-through on or off.
- Closing the settings window stops the backend and exits the app.

### GPU note

If an NVIDIA driver is present, CTranslate2 reports a CUDA device even when the
CUDA runtime is missing. The speech engine then fails with
`Library cublas64_12.dll is not found`, falls back to CPU automatically, and
logs a warning. Set `asr.device` to `cpu` to skip this check. For real GPU use,
install the CUDA 12 runtime (cuBLAS and cuDNN) and keep `asr.device` on `auto`.

## Settings

Most settings live in `%APPDATA%\CaptionBot\settings.json` and can also be
changed from the window:

| Setting | Meaning |
|---|---|
| `asr.model` | `tiny`, `base` (default), `small`, `medium`, `large-v3` |
| `asr.device`, `asr.compute_type` | `auto`/`cpu`/`cuda`, `int8`/`float16`/`float32` |
| `asr.silence_ms` | silence that ends an utterance (500 ms by default) |
| `asr.max_segment_s` | longest utterance (12 s by default) |
| `asr.partial_interval_ms` | how often partial text is refreshed (700 ms) |
| `translation.primary_language` | first subtitle language |
| `translation.secondary_enabled`, `secondary_language` | second subtitle language |
| `translation.translate_partials` | translate partial lines too (off by default) |
| `overlay.*` | font, size, colours, width, opacity, position, click-through |

## Limitations and known issues

These are measured on a 6-core CPU machine with the default models.

### 1. Subtitle delay

**What you see:** captions arrive several seconds after the speech, and a whole
block of them can arrive together.

**Why:** each utterance must be transcribed and then translated before its
subtitle is sent. On a CPU that work is the delay. Measured on a 6-core machine
with 1.5 s of speech:

| Speech model | Time per transcription |
|---|---|
| `tiny` | 0.72 s |
| `base` | 1.59 s |
| `small` | 4.68 s |

NLLB translation adds 2-3 s per sentence, and about 20 s for its first load. The
design target is 1-3 s.

**What the app does now:**

- `asr.model` defaults to `base`. `small` is 3 times slower on CPU.
- Only finished lines are translated (`translation.translate_partials` is off).
- Partial text older than 2 s is thrown away instead of shown late.
- Speech recognition uses all physical cores, up to 8 (`asr.cpu_threads`).
- Queued audio is discarded when you press Stop, so no late block follows.

If it is still too slow, use these in order of effect:

1. **Use the GPU.** Install the CUDA 12 runtime (cuBLAS and cuDNN) so
   CTranslate2 runs on the GPU. Speech then takes tenths of a second.
2. **Try `tiny`.** Set `asr.model` to `tiny` for 2 times the speed of `base`,
   with less accuracy on unclear speech.
3. **Convert NLLB to CTranslate2 int8.** It runs 3-5 times faster than the
   PyTorch build on CPU and needs no PyTorch at runtime:
   ```bash
   venv/Scripts/ct2-transformers-converter --model facebook/nllb-200-distilled-600M \
       --output_dir D:\AI\nllb-600m-ct2 --quantization int8
   ```
   Then set `CAPTIONBOT_NLLB_CT2_DIR` to `D:\AI\nllb-600m-ct2`.
4. **Shorter utterances.** Lower `asr.max_segment_s` to 5-6 s and
   `asr.silence_ms` to 300-400 ms, so a sentence leaves the queue sooner.
5. **Fewer partials.** Raise `asr.partial_interval_ms` to 1500-2000 ms.
6. **Turn translation off** (`translation.engine` = `passthrough`) to check
   that speech recognition alone keeps up.

If a subtitle is already 2 s old when its partial is thrown away, the final
result still arrives. A late final line is kept, because the text is complete.

### 2. Capture did not start again after Stop (fixed)

**What you saw:** Stop worked, but the next Start did nothing, or the window
showed `Audio capture failed: ...` in red.

**Cause:** the capture thread had no COM apartment. The second capture thread
could not find the playback device and failed with `0x800401f0`
(`CO_E_NOTINITIALIZED`). The audio driver also needs a moment to release the
device after Stop.

**Fix:** every capture thread now sets up COM itself, Stop waits up to 6 s for
the thread to end, and opening the device retries 4 times with a short pause.
Tested with 5 Start/Stop cycles in a row: all 5 opened
`Speakers/Headphones (Realtek(R) Audio)` with no errors.

If it still fails on your machine, close the settings window and start the app
again, and choose a named capture device instead of `Default`.

### 3. Other notes

- An exclusive-fullscreen game hides the overlay. Use borderless windowed mode.
- The overlay is invisible while it has no subtitle. That is normal.
- Captions are also listed under **Recent subtitles** in the settings window,
  with their latency, which is the easiest way to see what the backend produced.
- The translation model stays `not loaded` until the first sentence is
  translated. That is lazy loading, not an error.
- Windows without Developer Mode cannot create symlinks, so Hugging Face prints
  a warning and stores the cache without them. The app turns that warning off.
