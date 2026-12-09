# CaptionBot backend

Local Python service for the desktop app described in `../README.md`. It captures
the Windows output device, transcribes it, translates into one or two
languages, and pushes subtitles to the Electron windows over a WebSocket.

## Run

```bash
# from the repo root, with the project venv
venv/Scripts/python.exe -m pip install -r backend/requirements.txt
cd backend
../venv/Scripts/python.exe -m captionbot --port 8765
```

The Electron shell starts this command itself. `python smoke_test.py` runs the
whole pipeline with a mock speech engine and synthetic audio, so it needs no
models and no audio hardware.

## Structure

| Path | Role |
|---|---|
| `captionbot/audio/devices.py` | WASAPI loopback device discovery |
| `captionbot/audio/capture.py` | continuous capture, mono 16 kHz float32 chunks, dBFS level |
| `captionbot/audio/segmenter.py` | energy VAD, utterance cutting, partial snapshots |
| `captionbot/asr/` | speech engines (`faster-whisper`, `mock`) behind one protocol |
| `captionbot/translate/` | translators (`nllb`, `passthrough`) plus an LRU cache |
| `captionbot/pipeline.py` | threads, ordering, dedupe, merge, latency, events |
| `captionbot/server.py` | REST + WebSocket API |
| `captionbot/settings.py` | validated settings, JSON persistence |

## Decisions

- **Python backend, Electron shell.** Faster-Whisper, CTranslate2 and NLLB are
  Python libraries. The shell only draws windows and owns the overlay window
  flags, so models can be replaced without touching the UI.
- **Threads, not asyncio, for audio and models.** Capture and inference are
  blocking calls. One capture thread plus one worker thread keeps the audio
  device on time and never blocks it with a slow model.
- **Chunked recognition with overlap.** Faster-Whisper is not a streaming
  model. The segmenter cuts utterances at 500 ms of silence (configurable) and
  emits partial snapshots every 700 ms, so text appears while someone speaks.
- **Stable subtitle ids.** Partials and the final result of one utterance share
  an id and increment `revision`, so the overlay replaces a line instead of
  adding a new one. Repeated final text is dropped, and a tail of three words or
  fewer is merged into the previous subtitle to keep translation context.
- **Translation after recognition only.** Audio is recognized once; the text is
  then translated into each target language, cached by (language, text) so a
  repeated partial costs nothing.
- **Lazy models.** Engines load on the first utterance. The server and windows
  start even with no model installed, and errors arrive as `error` events
  instead of a crash.

## Models

- Speech: `pip install faster-whisper`. `base` with `int8` is the default:
  `small` is 3 times slower on CPU and makes subtitles late. Use `medium` or
  `large-v3` only with a GPU. The model downloads on the first utterance.
- Translation: `pip install torch transformers sentencepiece` for NLLB-200
  distilled 600M, or convert it once to CTranslate2 and set
  `CAPTIONBOT_NLLB_CT2_DIR` to run int8 without torch at runtime.
- No model at hand? Set `asr.engine` to `mock` and `translation.engine` to
  `passthrough` to exercise the full pipeline.

## API

`GET /api/health`, `GET /api/devices`, `GET /api/languages`, `GET /api/settings`,
`PUT /api/settings` (partial update), `GET /api/status`,
`POST /api/capture/start`, `POST /api/capture/stop`, `POST /api/subtitles/clear`,
`WS /ws`.

The WebSocket sends `hello`, `status`, `settings`, `subtitle`, `level`,
`language`, `error` and `cleared` messages; clients send `start`, `stop`,
`get_snapshot`, `update_settings`, `clear` and `ping`.
