// Shared types for the CaptionBot backend contract.

export interface CaptureSettings {
  device: string | null;
  sample_rate: number;
  chunk_ms: number;
}

export interface AsrSettings {
  engine: string;
  model: string;
  device: string;
  compute_type: string;
  language: string | null;
  beam_size: number;
  cpu_threads: number;
  vad_threshold_db: number;
  min_speech_ms: number;
  silence_ms: number;
  max_segment_s: number;
  partial_interval_ms: number;
  initial_prompt: string | null;
}

export interface TranslationSettings {
  engine: string;
  model: string;
  device: string;
  primary_language: string;
  secondary_enabled: boolean;
  secondary_language: string;
  translate_partials: boolean;
  max_length: number;
  cache_size: number;
}

export interface OverlaySettings {
  visible: boolean;
  click_through: boolean;
  font_family: string;
  font_size: number;
  primary_color: string;
  secondary_color: string;
  source_color: string;
  background: string;
  opacity: number;
  width: number;
  bottom_offset: number;
  max_lines: number;
  show_source: boolean;
}

export interface Settings {
  capture: CaptureSettings;
  asr: AsrSettings;
  translation: TranslationSettings;
  overlay: OverlaySettings;
}

export type DeepPartial<T> = {
  [K in keyof T]?: T[K] extends object ? DeepPartial<T[K]> : T[K];
};

export interface LanguageOption {
  code: string;
  name: string;
}

export interface Subtitle {
  id: string;
  revision: number;
  final: boolean;
  source: string;
  language: string | null;
  translations: Record<string, string>;
  start: number;
  end: number;
  latency_ms?: number;
}

export interface EngineStatus {
  engine: string;
  model: string;
  ready: boolean;
  error: string | null;
  targets?: string[];
}

export interface AgentStatus {
  running: boolean;
  state: 'idle' | 'starting' | 'listening' | 'error' | string;
  device: string | null;
  uptime_s: number;
  language: string | null;
  asr: EngineStatus;
  translation: EngineStatus;
}

export type ClientMessage =
  | { type: 'start' }
  | { type: 'stop' }
  | { type: 'get_snapshot' }
  | { type: 'update_settings'; settings: DeepPartial<Settings> }
  | { type: 'clear' }
  | { type: 'ping' };

export type ServerMessage =
  | {
      type: 'hello';
      version: string;
      status: AgentStatus;
      settings: Settings;
      languages: LanguageOption[];
    }
  | { type: 'status'; status: AgentStatus }
  | { type: 'settings'; settings: Settings }
  | { type: 'subtitle'; subtitle: Subtitle }
  | { type: 'level'; db: number; speaking: boolean; running: boolean }
  | { type: 'language'; language: string; confidence: number | null }
  | { type: 'error'; scope?: string; message: string; fatal?: boolean }
  | { type: 'cleared' }
  | { type: 'pong' };

export interface DeviceList {
  default_speaker: string | null;
  loopback: Array<{ name: string; channels: number }>;
}
