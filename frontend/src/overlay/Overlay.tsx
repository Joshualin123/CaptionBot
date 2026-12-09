import { useCallback, useEffect, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import { useCaptionSocket } from '../shared/useCaptionSocket';
import type { ServerMessage, Settings, Subtitle } from '../shared/types';

const MAX_ITEMS = 10;

function orderedLanguages(subtitle: Subtitle, settings: Settings): string[] {
  const keys = Object.keys(subtitle.translations);
  const order = [settings.translation.primary_language];
  if (settings.translation.secondary_enabled) order.push(settings.translation.secondary_language);

  const result: string[] = [];
  for (const language of order) {
    if (keys.includes(language) && subtitle.translations[language] && !result.includes(language)) {
      result.push(language);
    }
  }
  for (const language of keys) {
    if (!result.includes(language) && subtitle.translations[language]) result.push(language);
  }
  return result;
}

export default function Overlay() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [items, setItems] = useState<Subtitle[]>([]);
  const appliedRef = useRef<{ visible: boolean; click_through: boolean } | null>(null);

  const handleMessage = useCallback((message: ServerMessage) => {
    if (message.type === 'hello' || message.type === 'settings') {
      setSettings(message.settings);
    } else if (message.type === 'subtitle') {
      const subtitle = message.subtitle;
      setItems((current) => {
        const index = current.findIndex((item) => item.id === subtitle.id);
        if (index === -1) return [...current, subtitle].slice(-MAX_ITEMS);
        const next = current.slice();
        next[index] = subtitle;
        return next;
      });
    } else if (message.type === 'cleared') {
      setItems([]);
    }
  }, []);

  useCaptionSocket(handleMessage);

  // Keep the Electron window in sync with the overlay settings.
  useEffect(() => {
    const bridge = window.captionbot;
    if (!settings || !bridge) return;
    const { visible, click_through } = settings.overlay;
    const applied = appliedRef.current;
    if (!applied || applied.click_through !== click_through) {
      void bridge.setClickThrough?.(click_through);
    }
    if (!applied || applied.visible !== visible) {
      void bridge.setVisible?.(visible);
    }
    appliedRef.current = { visible, click_through };
  }, [settings]);

  const overlay = settings?.overlay;
  if (!overlay) return null;

  const visibleItems = items.slice(-Math.max(1, overlay.max_lines));
  if (visibleItems.length === 0) return null;

  const rootStyle: CSSProperties = {
    width: `${overlay.width}px`,
    bottom: `${overlay.bottom_offset}px`,
    opacity: overlay.opacity,
    fontFamily: overlay.font_family,
    fontSize: `${overlay.font_size}px`,
  };

  return (
    <div className="overlay-root" style={rootStyle}>
      {visibleItems.map((subtitle) => (
        <div
          key={subtitle.id}
          className={subtitle.final ? 'subtitle' : 'subtitle partial'}
          style={{ background: overlay.background }}
        >
          {overlay.show_source && subtitle.source && orderedLanguages(subtitle, settings).length > 0 ? (
            <div className="line source" style={{ color: overlay.source_color }}>
              {subtitle.source}
            </div>
          ) : null}
          {orderedLanguages(subtitle, settings).length === 0 && subtitle.source ? (
            <div className="line" style={{ color: overlay.primary_color }}>
              {subtitle.source}
            </div>
          ) : null}
          {orderedLanguages(subtitle, settings).map((language, index) => (
            <div
              className="line"
              key={language}
              style={{ color: index === 0 ? overlay.primary_color : overlay.secondary_color }}
            >
              {subtitle.translations[language]}
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}
