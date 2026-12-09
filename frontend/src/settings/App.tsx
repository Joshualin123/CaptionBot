import { useCallback, useEffect, useRef, useState } from 'react';
import * as api from '../shared/api';
import { useCaptionSocket } from '../shared/useCaptionSocket';
import type {
  AgentStatus,
  DeepPartial,
  DeviceList,
  LanguageOption,
  ServerMessage,
  Settings,
  Subtitle,
} from '../shared/types';

const MODELS = ['tiny', 'base', 'small', 'medium', 'large-v3'];
const MAX_LOG = 20;

function levelPercent(db: number): number {
  return Math.max(0, Math.min(100, Math.round((db + 60) * 2)));
}

export default function App() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [languages, setLanguages] = useState<LanguageOption[]>([]);
  const [devices, setDevices] = useState<DeviceList | null>(null);
  const [level, setLevel] = useState<{ db: number; speaking: boolean }>({ db: -100, speaking: false });
  const [detected, setDetected] = useState<{ language: string; confidence: number | null } | null>(null);
  const [log, setLog] = useState<Subtitle[]>([]);
  const [bootError, setBootError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const pendingRef = useRef<DeepPartial<Settings>>({});
  const timerRef = useRef<number | null>(null);

  const handleMessage = useCallback((message: ServerMessage) => {
    switch (message.type) {
      case 'hello':
        setSettings(message.settings);
        setStatus(message.status);
        setLanguages(message.languages);
        setBootError(null);
        break;
      case 'status':
        setStatus(message.status);
        break;
      case 'settings':
        // Do not overwrite a local edit that is still waiting to be saved.
        if (timerRef.current === null) setSettings(message.settings);
        break;
      case 'level':
        setLevel({ db: message.db, speaking: message.speaking });
        break;
      case 'language':
        setDetected({ language: message.language, confidence: message.confidence });
        break;
      case 'subtitle':
        setLog((current) => [message.subtitle, ...current].slice(0, MAX_LOG));
        break;
      case 'error':
        setNotice(`${message.scope ? `${message.scope}: ` : ''}${message.message}`);
        break;
      case 'cleared':
        setLog([]);
        break;
      default:
        break;
    }
  }, []);

  const { connected, send } = useCaptionSocket(handleMessage);

  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      try {
        const [loadedSettings, loadedStatus, loadedLanguages, loadedDevices] = await Promise.all([
          api.getSettings(),
          api.getStatus(),
          api.getLanguages(),
          api.getDevices(),
        ]);
        if (cancelled) return;
        setSettings(loadedSettings);
        setStatus(loadedStatus);
        setLanguages(loadedLanguages);
        setDevices(loadedDevices);
        setBootError(null);
      } catch (error) {
        if (!cancelled) setBootError(String(error));
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  const patch = useCallback((next: DeepPartial<Settings>) => {
    setSettings((current) => (current ? api.deepMerge(current, next) : current));
    pendingRef.current = api.deepMerge(pendingRef.current, next);
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => {
      const body = pendingRef.current;
      pendingRef.current = {};
      timerRef.current = null;
      api
        .updateSettings(body)
        .then((saved) => {
          setSettings(saved);
          setNotice(null);
        })
        .catch((error: unknown) => setNotice(String(error)));
    }, 300);
  }, []);

  const toggleCapture = useCallback(async () => {
    const running = status?.running ?? false;
    try {
      const next = running ? await api.stopCapture() : await api.startCapture();
      setStatus(next);
      setNotice(null);
    } catch (error) {
      setNotice(String(error));
    }
  }, [status?.running]);

  if (!settings) {
    return (
      <div className="app">
        <h1>CaptionBot</h1>
        <p className="error">Backend not reachable. {bootError ?? 'Connecting…'}</p>
      </div>
    );
  }

  const overlay = settings.overlay;
  const translation = settings.translation;
  const asr = settings.asr;
  const running = status?.running ?? false;

  return (
    <div className="app">
      <header className="header">
        <h1>CaptionBot</h1>
        <span className={connected ? 'dot ok' : 'dot'} title={connected ? 'Connected' : 'Disconnected'} />
        <span className="muted">{connected ? 'backend connected' : 'backend offline'}</span>
      </header>

      {notice ? <p className="error">{notice}</p> : null}

      <section className="controls">
        <button className={running ? 'button stop' : 'button start'} onClick={toggleCapture} type="button">
          {running ? 'Stop capture' : 'Start capture'}
        </button>
        <span className="muted">
          {status?.state ?? 'idle'} · device: {status?.device ?? 'none'} · uptime {Math.round(status?.uptime_s ?? 0)}s
        </span>
      </section>

      <section>
        <h2>Status</h2>
        <p>
          Speech language: <strong>{detected?.language ?? status?.language ?? 'unknown'}</strong>
          {detected?.confidence != null ? <span className="muted"> ({Math.round(detected.confidence * 100)}%)</span> : null}
        </p>
        <p>
          Speech recognition: {status?.asr.engine ?? asr.engine} / {status?.asr.model ?? asr.model}{' '}
          <span className={status?.asr.ready ? 'badge ok' : 'badge'}>{status?.asr.ready ? 'ready' : 'not loaded'}</span>
        </p>
        {status?.asr.error ? <p className="error">{status.asr.error}</p> : null}
        <p>
          Translation: {status?.translation.engine ?? translation.engine}{' '}
          <span className={status?.translation.ready ? 'badge ok' : 'badge'}>
            {status?.translation.ready ? 'ready' : 'not loaded'}
          </span>{' '}
          <span className="muted">targets: {(status?.translation.targets ?? []).join(', ') || 'none'}</span>
        </p>
        {status?.translation.error ? <p className="error">{status.translation.error}</p> : null}
        <div className="level" title={`${level.db.toFixed(1)} dBFS`}>
          <div className="level-fill" style={{ width: `${levelPercent(level.db)}%` }} />
        </div>
        <p className="muted">
          level {level.db.toFixed(1)} dBFS{level.speaking ? ' · speech detected' : ''}
        </p>
      </section>

      <section>
        <h2>Languages</h2>
        <label>
          First language
          <select
            value={translation.primary_language}
            onChange={(event) => patch({ translation: { primary_language: event.target.value } })}
          >
            {languages.map((language) => (
              <option key={language.code} value={language.code}>
                {language.name} ({language.code})
              </option>
            ))}
          </select>
        </label>

        <label className="row">
          <input
            type="checkbox"
            checked={translation.secondary_enabled}
            onChange={(event) => patch({ translation: { secondary_enabled: event.target.checked } })}
          />
          Second language
        </label>
        <label>
          Second language
          <select
            value={translation.secondary_language}
            disabled={!translation.secondary_enabled}
            onChange={(event) => patch({ translation: { secondary_language: event.target.value } })}
          >
            {languages.map((language) => (
              <option key={language.code} value={language.code}>
                {language.name} ({language.code})
              </option>
            ))}
          </select>
        </label>

        <label className="row">
          <input
            type="checkbox"
            checked={overlay.show_source}
            onChange={(event) => patch({ overlay: { show_source: event.target.checked } })}
          />
          Show original transcript
        </label>
      </section>

      <section>
        <h2>Speech recognition</h2>
        <label>
          Model
          <select value={asr.model} onChange={(event) => patch({ asr: { model: event.target.value } })}>
            {MODELS.map((model) => (
              <option key={model} value={model}>
                {model}
              </option>
            ))}
          </select>
        </label>
        <label>
          Spoken language
          <select
            value={asr.language ?? ''}
            onChange={(event) => patch({ asr: { language: event.target.value === '' ? null : event.target.value } })}
          >
            <option value="">Detect automatically</option>
            {languages.map((language) => (
              <option key={language.code} value={language.code}>
                {language.name} ({language.code})
              </option>
            ))}
          </select>
        </label>
        <label>
          Audio device
          <select
            value={settings.capture.device ?? ''}
            onChange={(event) => patch({ capture: { device: event.target.value === '' ? null : event.target.value } })}
          >
            <option value="">Default speaker{devices?.default_speaker ? ` (${devices.default_speaker})` : ''}</option>
            {(devices?.loopback ?? []).map((device) => (
              <option key={device.name} value={device.name}>
                {device.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Partial interval (ms)
          <input
            type="number"
            min={200}
            max={5000}
            step={50}
            value={asr.partial_interval_ms}
            onChange={(event) => {
              const value = Number(event.target.value);
              if (Number.isFinite(value)) patch({ asr: { partial_interval_ms: value } });
            }}
          />
        </label>
      </section>

      <section>
        <h2>Subtitle appearance</h2>
        <div className="grid">
          <label>
            Font size
            <input
              type="number"
              min={10}
              max={96}
              value={overlay.font_size}
              onChange={(event) => {
                const value = Number(event.target.value);
                if (Number.isFinite(value)) patch({ overlay: { font_size: value } });
              }}
            />
          </label>
          <label>
            Max lines
            <input
              type="number"
              min={1}
              max={4}
              value={overlay.max_lines}
              onChange={(event) => {
                const value = Number(event.target.value);
                if (Number.isFinite(value)) patch({ overlay: { max_lines: value } });
              }}
            />
          </label>
          <label>
            Width (px)
            <input
              type="number"
              min={200}
              max={3840}
              step={20}
              value={overlay.width}
              onChange={(event) => {
                const value = Number(event.target.value);
                if (Number.isFinite(value)) patch({ overlay: { width: value } });
              }}
            />
          </label>
          <label>
            Bottom offset (px)
            <input
              type="number"
              min={0}
              max={2000}
              step={4}
              value={overlay.bottom_offset}
              onChange={(event) => {
                const value = Number(event.target.value);
                if (Number.isFinite(value)) patch({ overlay: { bottom_offset: value } });
              }}
            />
          </label>
          <label>
            Opacity ({overlay.opacity.toFixed(2)})
            <input
              type="range"
              min={0.2}
              max={1}
              step={0.05}
              value={overlay.opacity}
              onChange={(event) => {
                const value = Number(event.target.value);
                if (Number.isFinite(value)) patch({ overlay: { opacity: value } });
              }}
            />
          </label>
          <label>
            Background
            <input
              type="text"
              value={overlay.background}
              onChange={(event) => patch({ overlay: { background: event.target.value } })}
            />
          </label>
          <label>
            First line color
            <input
              type="text"
              value={overlay.primary_color}
              onChange={(event) => patch({ overlay: { primary_color: event.target.value } })}
            />
          </label>
          <label>
            Second line color
            <input
              type="text"
              value={overlay.secondary_color}
              onChange={(event) => patch({ overlay: { secondary_color: event.target.value } })}
            />
          </label>
        </div>
        <label className="row">
          <input
            type="checkbox"
            checked={overlay.visible}
            onChange={(event) => patch({ overlay: { visible: event.target.checked } })}
          />
          Overlay visible
        </label>
        <label className="row">
          <input
            type="checkbox"
            checked={overlay.click_through}
            onChange={(event) => patch({ overlay: { click_through: event.target.checked } })}
          />
          Click-through
        </label>
      </section>

      <section>
        <h2>Recent subtitles</h2>
        <button
          className="button small"
          type="button"
          onClick={() => {
            send({ type: 'clear' });
            setLog([]);
          }}
        >
          Clear
        </button>
        <ul className="log">
          {log.length === 0 ? <li className="muted">No subtitles yet.</li> : null}
          {log.map((subtitle) => (
            <li key={`${subtitle.id}-${subtitle.revision}`}>
              <div className="muted">
                {subtitle.id} · {subtitle.final ? 'final' : 'partial'}
                {subtitle.latency_ms != null ? ` · ${subtitle.latency_ms} ms` : ''}
              </div>
              <div>{subtitle.source}</div>
              {Object.entries(subtitle.translations).map(([language, text]) => (
                <div key={language} className="translated">
                  <span className="muted">{language}: </span>
                  {text}
                </div>
              ))}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
