import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronLeft, ChevronRight, Lightbulb, X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { getPreference, setPreference } from '../../utils/preferences';
import {
  NEXT_TIP_PREF,
  SHOW_TIPS_PREF,
  STARTUP_TIP_IDS,
  startupTipsEnabled,
  stepTip,
  tipIndex,
} from '../../utils/startupTips';

/**
 * "Did you know?": one tip at a time about a feature the interface does not
 * show on its own (utils/startupTips.js). Opened at startup unless the user
 * unchecks "Show tips at startup" here (or in Settings), and from Settings on
 * demand. Each launch starts at the tip after the last one shown.
 *
 * Rendered in a portal on `.vscode-app`, like the other dialogs that open over
 * the window, so the interface scale applies to it.
 */
export default function StartupTipsModal({ onClose }) {
  const { t } = useTranslation();
  const [index, setIndex] = useState(() => tipIndex(getPreference(NEXT_TIP_PREF, '0')));
  const [showAtStartup, setShowAtStartup] = useState(
    () => startupTipsEnabled(getPreference(SHOW_TIPS_PREF, 'true')),
  );

  const close = () => {
    setPreference(NEXT_TIP_PREF, stepTip(index, 1));
    onClose();
  };

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(); }
      else if (e.key === 'ArrowRight') setIndex(i => stepTip(i, 1));
      else if (e.key === 'ArrowLeft') setIndex(i => stepTip(i, -1));
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  });

  const toggleShowAtStartup = (checked) => {
    setShowAtStartup(checked);
    setPreference(SHOW_TIPS_PREF, checked ? 'true' : 'false');
  };

  const id = STARTUP_TIP_IDS[index];

  return createPortal(
    <div
      className="vscode-modal-overlay"
      style={{ zIndex: 105 }}
      onClick={(e) => { if (e.target === e.currentTarget) close(); }}
    >
      <div
        className="vscode-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="startup-tips-title"
        style={{ width: '520px', display: 'flex', flexDirection: 'column' }}
        onClick={e => e.stopPropagation()}
      >
        <div className="vscode-modal-header">
          <h3 id="startup-tips-title" style={{ margin: 0, fontSize: '14px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <Lightbulb size={16} />
            {t('startupTips.title')}
          </h3>
          <button type="button" onClick={close} className="vscode-modal-close" aria-label={t('common.close', 'Close')}>
            <X size={16} />
          </button>
        </div>

        <div className="vscode-modal-content" style={{ display: 'flex', flexDirection: 'column', gap: '8px', minHeight: '150px' }}>
          <span style={{ fontSize: '11px', color: 'var(--vscode-descriptionForeground)' }}>
            {t('startupTips.counter', { current: index + 1, total: STARTUP_TIP_IDS.length })}
          </span>
          <strong style={{ fontSize: '14px' }}>{t(`startupTips.tips.${id}.title`)}</strong>
          <p style={{ margin: 0, fontSize: '13px', lineHeight: 1.5, whiteSpace: 'pre-line' }}>
            {t(`startupTips.tips.${id}.body`)}
          </p>
        </div>

        <div className="vscode-modal-footer" style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <label style={{ flex: 1, display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12px', cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={showAtStartup}
              onChange={e => toggleShowAtStartup(e.target.checked)}
            />
            {t('startupTips.showAtStartup')}
          </label>
          <button
            type="button"
            className="vscode-button-secondary"
            onClick={() => setIndex(i => stepTip(i, -1))}
            aria-label={t('startupTips.previous')}
            title={t('startupTips.previous')}
          >
            <ChevronLeft size={14} />
          </button>
          <button
            type="button"
            className="vscode-button-secondary"
            onClick={() => setIndex(i => stepTip(i, 1))}
            aria-label={t('startupTips.next')}
            title={t('startupTips.next')}
          >
            <ChevronRight size={14} />
          </button>
          <button type="button" className="vscode-button" onClick={close} autoFocus>
            {t('common.close', 'Close')}
          </button>
        </div>
      </div>
    </div>,
    document.querySelector('.vscode-app') || document.body,
  );
}
