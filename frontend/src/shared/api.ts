// REST helpers for the CaptionBot backend.

import type {
  AgentStatus,
  DeepPartial,
  DeviceList,
  LanguageOption,
  Settings,
} from './types';

export const DEFAULT_PORT = 8765;

export interface CaptionbotBridge {
  port?: number;
  setClickThrough?: (value: boolean) => Promise<unknown>;
  setVisible?: (value: boolean) => Promise<unknown>;
  resizeHeight?: (height: number) => Promise<unknown>;
}

declare global {
  interface Window {
    captionbot?: CaptionbotBridge;
  }
}

export function backendPort(): number {
  const fromShell = typeof window !== 'undefined' ? window.captionbot?.port : undefined;
  if (typeof fromShell === 'number' && Number.isFinite(fromShell) && fromShell > 0) {
    return fromShell;
  }
  const fromEnv = Number(import.meta.env.VITE_BACKEND_PORT ?? '');
  if (Number.isFinite(fromEnv) && fromEnv > 0) {
    return fromEnv;
  }
  return DEFAULT_PORT;
}

export function httpBase(): string {
  return `http://127.0.0.1:${backendPort()}`;
}

export function wsUrl(): string {
  return `ws://127.0.0.1:${backendPort()}/ws`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${httpBase()}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!response.ok) {
    const text = await response.text().catch(() => '');
    throw new Error(
      `${init?.method ?? 'GET'} ${path} failed (${response.status})${text ? `: ${text}` : ''}`,
    );
  }
  const text = await response.text();
  return (text ? JSON.parse(text) : null) as T;
}

export const getHealth = () => request<{ status: string; version: string }>('/api/health');
export const getSettings = () => request<Settings>('/api/settings');
export const updateSettings = (patch: DeepPartial<Settings>) =>
  request<Settings>('/api/settings', { method: 'PUT', body: JSON.stringify(patch) });
export const getStatus = () => request<AgentStatus>('/api/status');
export const startCapture = () => request<AgentStatus>('/api/capture/start', { method: 'POST' });
export const stopCapture = () => request<AgentStatus>('/api/capture/stop', { method: 'POST' });
export const getLanguages = () => request<LanguageOption[]>('/api/languages');
export const getDevices = () => request<DeviceList>('/api/devices');

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Recursive merge of a settings patch into a settings object. */
export function deepMerge<T>(base: T, patch: unknown): T {
  if (!isPlainObject(base) || !isPlainObject(patch)) {
    return (patch === undefined ? base : patch) as T;
  }
  const result: Record<string, unknown> = { ...base };
  for (const [key, value] of Object.entries(patch)) {
    if (value === undefined) continue;
    result[key] = key in result ? deepMerge(result[key], value) : value;
  }
  return result as T;
}
