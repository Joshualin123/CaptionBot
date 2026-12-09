// WebSocket hook with automatic reconnect.

import { useCallback, useEffect, useRef, useState } from 'react';
import { wsUrl } from './api';
import type { ClientMessage, ServerMessage } from './types';

export interface CaptionSocket {
  connected: boolean;
  send: (message: ClientMessage) => void;
}

export function useCaptionSocket(onMessage: (message: ServerMessage) => void): CaptionSocket {
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);
  const handlerRef = useRef(onMessage);
  handlerRef.current = onMessage;

  useEffect(() => {
    let stopped = false;
    let attempts = 0;
    let timer: number | undefined;

    const connect = () => {
      if (stopped) return;
      const socket = new WebSocket(wsUrl());
      socketRef.current = socket;

      socket.onopen = () => {
        attempts = 0;
        setConnected(true);
      };

      socket.onmessage = (event) => {
        try {
          handlerRef.current(JSON.parse(String(event.data)) as ServerMessage);
        } catch {
          // Ignore malformed messages.
        }
      };

      socket.onclose = () => {
        setConnected(false);
        socketRef.current = null;
        if (stopped) return;
        attempts = Math.min(attempts + 1, 10);
        timer = window.setTimeout(connect, Math.min(5000, 300 * attempts));
      };

      socket.onerror = () => socket.close();
    };

    connect();

    return () => {
      stopped = true;
      if (timer !== undefined) window.clearTimeout(timer);
      const socket = socketRef.current;
      socketRef.current = null;
      socket?.close();
    };
  }, []);

  const send = useCallback((message: ClientMessage) => {
    const socket = socketRef.current;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(message));
    }
  }, []);

  return { connected, send };
}
