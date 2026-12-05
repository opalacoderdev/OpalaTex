import React from 'react';
import { useTranslation } from 'react-i18next';
import { Pencil, Trash2, Check, X } from 'lucide-react';
import { useCustomDialog } from './CustomDialogProvider';

// Settings > Memory (PROJECT_DESIGN 2.36): the user's own instructions file
// (<opalatex home>/AGENTS.md, read by every project) and the user memory shared
// by the projects that opt in. The agent records memory entries only with the
// user's approval; this is where they are reviewed, corrected and removed.

const descriptionStyle = { color: 'var(--vscode-descriptionForeground)', fontSize: '12px' };

async function postJson(url, payload) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  return body;
}

function formatDate(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString();
}

export default function UserMemorySettings() {
  const { t } = useTranslation();
  const { showConfirm } = useCustomDialog();
  const [loaded, setLoaded] = React.useState(false);
  const [loadError, setLoadError] = React.useState('');
  const [entries, setEntries] = React.useState([]);
  const [usage, setUsage] = React.useState({ used_chars: 0, max_chars: 0, entry_max_chars: 0 });
  const [instructions, setInstructions] = React.useState('');
  const [savedInstructions, setSavedInstructions] = React.useState('');
  const [instructionsPath, setInstructionsPath] = React.useState('');
  const [instructionsMessage, setInstructionsMessage] = React.useState('');
  const [newEntry, setNewEntry] = React.useState('');
  const [editing, setEditing] = React.useState(null); // { id, content }
  const [entryError, setEntryError] = React.useState('');

  const applyEntries = (body) => {
    setEntries(body.entries || []);
    setUsage({
      used_chars: body.used_chars || 0,
      max_chars: body.max_chars || 0,
      entry_max_chars: body.entry_max_chars || 0,
    });
  };

  React.useEffect(() => {
    let cancelled = false;
    fetch('/api/user-memory')
      .then(async (res) => {
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((body) => {
        if (cancelled) return;
        applyEntries(body);
        const info = body.instructions || {};
        setInstructions(info.content || '');
        setSavedInstructions(info.content || '');
        setInstructionsPath(info.path || '');
        if (info.error) setInstructionsMessage(t('userMemory.instructionsReadError', { error: info.error }));
        setLoaded(true);
      })
      .catch((err) => { if (!cancelled) setLoadError(String(err.message || err)); });
    return () => { cancelled = true; };
  }, [t]);

  const saveInstructions = async () => {
    setInstructionsMessage('');
    try {
      await postJson('/api/user-memory/instructions', { content: instructions });
      setSavedInstructions(instructions);
      setInstructionsMessage(t('userMemory.instructionsSaved'));
    } catch (err) {
      setInstructionsMessage(t('userMemory.saveError', { error: err.message }));
    }
  };

  const runEntryAction = async (url, payload) => {
    setEntryError('');
    try {
      applyEntries(await postJson(url, payload));
      return true;
    } catch (err) {
      setEntryError(err.message);
      return false;
    }
  };

  const addEntry = async () => {
    if (!newEntry.trim()) return;
    if (await runEntryAction('/api/user-memory/add', { content: newEntry })) setNewEntry('');
  };

  const saveEdit = async () => {
    if (!editing) return;
    if (await runEntryAction('/api/user-memory/update', { id: editing.id, content: editing.content })) setEditing(null);
  };

  const removeEntry = async (entry) => {
    const confirmed = await showConfirm(
      t('userMemory.removeConfirm', { content: entry.content }),
      t('userMemory.removeTitle'),
      { destructive: true, okLabel: t('userMemory.remove') },
    );
    if (confirmed) await runEntryAction('/api/user-memory/remove', { id: entry.id });
  };

  if (loadError) {
    return <div style={{ color: 'var(--vscode-errorForeground)' }}>{t('userMemory.loadError', { error: loadError })}</div>;
  }
  if (!loaded) {
    return <div style={descriptionStyle}>{t('userMemory.loading')}</div>;
  }

  const source = (entry) => {
    if (entry.author === 'user' && !entry.source_project) return t('userMemory.sourceUser');
    return entry.source_project
      ? t('userMemory.sourceProject', { project: entry.source_project })
      : t('userMemory.sourceAgent');
  };

  return (
    <>
      {/* User instructions file (option 0) */}
      <div className="flex flex-col" style={{ gap: '6px' }}>
        <label className="vscode-sidebar-section-title" style={{ padding: 0 }}>
          {t('userMemory.instructionsTitle')}
        </label>
        <span style={descriptionStyle}>
          {t('userMemory.instructionsHint', { path: instructionsPath })}
        </span>
        <textarea
          value={instructions}
          onChange={(e) => { setInstructions(e.target.value); setInstructionsMessage(''); }}
          placeholder={t('userMemory.instructionsPlaceholder')}
          rows={6}
          className="vscode-settings-input"
          style={{ width: '100%', resize: 'vertical', fontFamily: 'var(--vscode-editor-font-family, monospace)' }}
        />
        <div className="flex items-center" style={{ gap: '8px' }}>
          <button
            type="button"
            className="vscode-button"
            onClick={saveInstructions}
            disabled={instructions === savedInstructions}
          >
            {t('userMemory.saveInstructions')}
          </button>
          {instructionsMessage && <span style={descriptionStyle}>{instructionsMessage}</span>}
        </div>
      </div>

      {/* User memory entries (option A) */}
      <div className="flex flex-col" style={{ gap: '6px' }}>
        <label className="vscode-sidebar-section-title" style={{ padding: 0 }}>
          {t('userMemory.memoryTitle')}
        </label>
        <span style={descriptionStyle}>{t('userMemory.memoryHint')}</span>
        <span style={descriptionStyle}>
          {t('userMemory.usage', { used: usage.used_chars, max: usage.max_chars })}
        </span>

        {entries.length === 0 && (
          <span style={{ ...descriptionStyle, fontStyle: 'italic' }}>{t('userMemory.empty')}</span>
        )}

        <div className="flex flex-col" style={{ gap: '4px' }}>
          {entries.map((entry) => (
            <div
              key={entry.id}
              className="flex items-start"
              style={{
                gap: '8px',
                padding: '6px 8px',
                border: '1px solid var(--vscode-input-border)',
                borderRadius: '4px',
              }}
            >
              <div className="flex flex-col" style={{ flex: 1, gap: '2px', minWidth: 0 }}>
                {editing?.id === entry.id ? (
                  <textarea
                    value={editing.content}
                    onChange={(e) => setEditing({ id: entry.id, content: e.target.value })}
                    maxLength={usage.entry_max_chars || undefined}
                    rows={2}
                    autoFocus
                    className="vscode-settings-input"
                    style={{ width: '100%', resize: 'vertical' }}
                  />
                ) : (
                  <span style={{ color: 'var(--vscode-text-fg)', overflowWrap: 'anywhere' }}>
                    <span style={descriptionStyle}>#{entry.id} </span>{entry.content}
                  </span>
                )}
                <span style={{ ...descriptionStyle, fontSize: '11px' }}>
                  {source(entry)} · {formatDate(entry.created_at)}
                </span>
              </div>
              {editing?.id === entry.id ? (
                <>
                  <button type="button" className="vscode-icon-button" onClick={saveEdit}
                    title={t('userMemory.save')} aria-label={t('userMemory.save')}>
                    <Check size={14} />
                  </button>
                  <button type="button" className="vscode-icon-button" onClick={() => { setEditing(null); setEntryError(''); }}
                    title={t('userMemory.cancel')} aria-label={t('userMemory.cancel')}>
                    <X size={14} />
                  </button>
                </>
              ) : (
                <>
                  <button type="button" className="vscode-icon-button"
                    onClick={() => { setEditing({ id: entry.id, content: entry.content }); setEntryError(''); }}
                    title={t('userMemory.edit')} aria-label={t('userMemory.edit')}>
                    <Pencil size={14} />
                  </button>
                  <button type="button" className="vscode-icon-button vscode-icon-button-danger" onClick={() => removeEntry(entry)}
                    title={t('userMemory.remove')} aria-label={t('userMemory.remove')}>
                    <Trash2 size={14} />
                  </button>
                </>
              )}
            </div>
          ))}
        </div>

        <div className="flex" style={{ gap: '8px' }}>
          <input
            type="text"
            value={newEntry}
            onChange={(e) => setNewEntry(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addEntry(); } }}
            maxLength={usage.entry_max_chars || undefined}
            placeholder={t('userMemory.addPlaceholder')}
            className="vscode-settings-input"
            style={{ flex: 1 }}
          />
          <button type="button" className="vscode-button" onClick={addEntry} disabled={!newEntry.trim()}>
            {t('userMemory.add')}
          </button>
        </div>
        {entryError && <span style={{ color: 'var(--vscode-errorForeground)', fontSize: '12px' }}>{entryError}</span>}
        <span style={descriptionStyle}>{t('userMemory.projectsHint')}</span>
      </div>
    </>
  );
}
