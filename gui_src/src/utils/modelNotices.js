// Notices the backend attaches (`model_notices`) when a feature ran on a model
// taken from agents.yaml or OPALATEX_MODEL because nothing the user chose (the
// chat's model, the project's default, the catalog's global default) names one
// (PROJECT_DESIGN 2.8, "One model resolution"). They must be shown where the
// user sees them, so every caller of such an endpoint passes the response body
// here and App shows each notice as a warning in the chat activity.

export const MODEL_NOTICES_EVENT = 'opalatex:model-notices';

/** The non-empty notice strings carried by a response body. */
export function modelNoticesOf(body) {
  const notices = body && Array.isArray(body.model_notices) ? body.model_notices : [];
  return notices.filter((notice) => typeof notice === 'string' && notice.trim());
}

/**
 * Announce a response's notices to the window (App listens for
 * MODEL_NOTICES_EVENT). Returns the notices, empty when there are none.
 */
export function reportModelNotices(body, target = typeof window !== 'undefined' ? window : null) {
  const notices = modelNoticesOf(body);
  if (notices.length && target) {
    target.dispatchEvent(new CustomEvent(MODEL_NOTICES_EVENT, { detail: { notices } }));
  }
  return notices;
}
