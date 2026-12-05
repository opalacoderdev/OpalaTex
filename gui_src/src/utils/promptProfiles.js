// Prompt profiles of a catalog model (opalatex/prompt_profiles.py), in the
// order the model form offers them. The minimum context window of each comes
// from the backend (`prompt_profile_min_context`, read by ModelCatalogProvider), so
// it is not restated here.
export const PROMPT_PROFILES = ['full', 'light', 'tiny'];

export function normalizePromptProfile(profile) {
  const value = String(profile || '').trim().toLowerCase();
  return PROMPT_PROFILES.includes(value) ? value : 'full';
}

/**
 * The context window a model entry will run with: its explicit num_ctx, else
 * what "Auto" resolves to. `null` when neither is known.
 */
export function effectiveContextWindow(numCtx, autoNumCtx) {
  const explicit = Number(numCtx);
  if (Number.isFinite(explicit) && explicit > 0) return explicit;
  const auto = Number(autoNumCtx);
  return Number.isFinite(auto) && auto > 0 ? auto : null;
}

/**
 * `{ window, minimum }` when the window is known and below the profile's
 * minimum, else `null`. An unknown window or minimum is not a warning: there is
 * nothing to compare.
 */
export function contextBelowProfileMinimum({ numCtx, autoNumCtx, profile, minByProfile }) {
  const minimum = Number((minByProfile || {})[normalizePromptProfile(profile)]);
  if (!Number.isFinite(minimum) || minimum <= 0) return null;
  const window = effectiveContextWindow(numCtx, autoNumCtx);
  if (window === null || window >= minimum) return null;
  return { window, minimum };
}
