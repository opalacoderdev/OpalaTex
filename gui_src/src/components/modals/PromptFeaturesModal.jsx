import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  defaultPromptFeatures,
  estimatedFeatureTokens,
  featureGroupTokens,
  normalizePromptFeatures,
  profileMinimumContext,
} from '../../utils/promptProfiles';

/**
 * "Features": picks the feature groups the main agent holds; with none it is a
 * plain chat (opalatex/prompt_profiles.py: PROMPT_FEATURES). Each group lists
 * its tools and what it adds to every request under the model's *profile*, and
 * the footer the total and the minimum context window of the selection.
 *
 * Rendered in a portal on top of the model dialog it is opened from. The
 * portal targets `.vscode-app`, not `document.body`: the interface scale
 * (`zoom`) and the zoom-corrected `--ui-vh`/`--ui-vw` the modal's max-height is
 * written in exist only inside it. Under `body` that max-height was invalid, so
 * the dialog grew past the screen with its header and footer out of reach.
 * Nothing is saved here: Done hands the selection back to the model form,
 * which saves it with the model.
 */
export default function PromptFeaturesModal({
  selected,
  featureCatalog,
  profile,
  onApply,
  onClose,
}) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState(() => normalizePromptFeatures(selected, featureCatalog));

  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  const groups = (featureCatalog && featureCatalog.groups) || [];
  const toggle = (id) => setDraft(current => normalizePromptFeatures(
    current.includes(id) ? current.filter(f => f !== id) : [...current, id],
    featureCatalog,
  ));

  const total = estimatedFeatureTokens(draft, featureCatalog, profile);
  const minimum = profileMinimumContext({ profile, features: draft, featureCatalog });

  return createPortal(
    <div
      className="vscode-modal-overlay"
      style={{ zIndex: 110 }}
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div
        className="vscode-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('promptFeatures.title')}
        style={{
          width: '640px',
          display: 'flex',
          flexDirection: 'column',
          // The list scrolls, so the header and the footer stay in view.
          overflow: 'hidden',
        }}
        onClick={e => e.stopPropagation()}
      >
        <div className="vscode-modal-header">
          <h3 style={{ margin: 0, fontSize: '14px' }}>{t('promptFeatures.title')}</h3>
          <button type="button" onClick={onClose} className="vscode-modal-close" aria-label={t('common.close', 'Close')}>
            <X size={16} />
          </button>
        </div>

        <div
          className="vscode-modal-content"
          style={{ display: 'flex', flexDirection: 'column', gap: '10px', flex: '1 1 auto', minHeight: 0, overflowY: 'auto' }}
        >
          <span style={{ fontSize: '12px', color: 'var(--vscode-descriptionForeground)' }}>
            {t('promptFeatures.intro')}
          </span>
          {groups.length === 0 && (
            <span style={{ fontSize: '12px', color: 'var(--vscode-errorForeground)' }}>
              {t('promptFeatures.unavailable')}
            </span>
          )}
          {groups.map(group => {
            const checked = draft.includes(group.id);
            const tokens = featureGroupTokens(group, profile);
            return (
              <label
                key={group.id}
                style={{
                  display: 'flex', gap: '10px', alignItems: 'flex-start', cursor: 'pointer',
                  padding: '8px', borderRadius: '4px',
                  border: `1px solid ${checked ? 'var(--vscode-focusBorder)' : 'var(--vscode-widget-border)'}`,
                }}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggle(group.id)}
                  style={{ marginTop: '2px' }}
                />
                <div style={{ display: 'flex', flexDirection: 'column', gap: '2px', flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: '8px' }}>
                    <span style={{ fontWeight: 600 }}>{t(`promptFeatures.groups.${group.id}.label`, group.id)}</span>
                    <span style={{ fontSize: '11px', color: 'var(--vscode-descriptionForeground)', whiteSpace: 'nowrap' }}>
                      {group.dynamic_tools
                        ? t('promptFeatures.tokensDynamic', { value: tokens.toLocaleString() })
                        : t('promptFeatures.tokens', { value: tokens.toLocaleString() })}
                    </span>
                  </div>
                  <span style={{ fontSize: '12px', color: 'var(--vscode-descriptionForeground)' }}>
                    {t(`promptFeatures.groups.${group.id}.description`, '')}
                  </span>
                  {group.tools.length > 0 && (
                    <code style={{ fontSize: '11px', opacity: 0.8, wordBreak: 'break-word' }}>
                      {group.tools.join(', ')}
                    </code>
                  )}
                </div>
              </label>
            );
          })}
        </div>

        <div className="vscode-modal-footer" style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <span style={{ flex: 1, fontSize: '12px', color: 'var(--vscode-descriptionForeground)' }}>
            {draft.length === 0
              ? t('promptFeatures.summaryNone')
              : t('promptFeatures.summary', {
                count: draft.length,
                tokens: (total || 0).toLocaleString(),
                minimum: (minimum || 0).toLocaleString(),
              })}
          </span>
          <button
            type="button"
            className="vscode-button-secondary"
            onClick={() => setDraft(normalizePromptFeatures(defaultPromptFeatures(featureCatalog), featureCatalog))}
          >
            {t('promptFeatures.defaults')}
          </button>
          <button type="button" className="vscode-button-secondary" onClick={() => setDraft([])} disabled={draft.length === 0}>
            {t('promptFeatures.clear')}
          </button>
          <button type="button" className="vscode-button-secondary" onClick={onClose}>
            {t('common.cancel', 'Cancel')}
          </button>
          <button type="button" className="vscode-button" onClick={() => { onApply(draft); onClose(); }}>
            {t('promptFeatures.apply')}
          </button>
        </div>
      </div>
    </div>,
    document.querySelector('.vscode-app') || document.body,
  );
}
