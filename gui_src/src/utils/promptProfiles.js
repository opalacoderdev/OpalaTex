// Prompt profiles of a catalog model (opalatex/prompt_profiles.py), in the
// order the model form offers them. The minimum context window of each comes
// from the backend (`prompt_profile_min_context`, read by ModelCatalogProvider), so
// it is not restated here.
export const PROMPT_PROFILES = ['full', 'light', 'tiny', 'alacarte'];

// The profile whose prompt is a bare chat plus the feature groups chosen for
// the model ("Add features"; prompt_profiles.PROMPT_FEATURES).
export const ALACARTE_PROFILE = 'alacarte';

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
 * The known feature ids of *features*, deduplicated, in the order of the
 * catalog's groups (`featureCatalog.groups`, from the catalog endpoint via ModelCatalogProvider).
 */
export function normalizePromptFeatures(features, featureCatalog) {
  const wanted = new Set((Array.isArray(features) ? features : [])
    .map(f => String(f || '').trim().toLowerCase()));
  return ((featureCatalog && featureCatalog.groups) || [])
    .map(group => group.id)
    .filter(id => wanted.has(id));
}

/**
 * Estimated tokens of the alacarte request's fixed part for *features*, the
 * same sum as prompt_profiles.alacarte_estimated_tokens. `null` without a
 * catalog.
 */
export function estimatedFeatureTokens(features, featureCatalog) {
  if (!featureCatalog || !Array.isArray(featureCatalog.groups)) return null;
  const selected = new Set(normalizePromptFeatures(features, featureCatalog));
  let total = Number(featureCatalog.base_tokens) || 0;
  for (const group of featureCatalog.groups) {
    if (selected.has(group.id)) total += Number(group.tokens) || 0;
  }
  if (selected.size > 0) total += Number(featureCatalog.tool_contract_tokens) || 0;
  return total;
}

/**
 * The minimum context window of *profile*. For alacarte it depends on the
 * selected *features*, as in prompt_profiles.min_context_tokens: the smallest
 * window of the ladder whose baseline share holds their estimated request.
 */
export function profileMinimumContext({ profile, features, minByProfile, featureCatalog }) {
  const normalized = normalizePromptProfile(profile);
  const floor = Number((minByProfile || {})[normalized]);
  if (normalized !== ALACARTE_PROFILE) return Number.isFinite(floor) && floor > 0 ? floor : null;
  const estimated = estimatedFeatureTokens(features, featureCatalog);
  const ladder = (featureCatalog && featureCatalog.context_ladder) || [];
  const share = Number(featureCatalog && featureCatalog.baseline_share);
  if (estimated === null || !ladder.length || !(share > 0)) {
    return Number.isFinite(floor) && floor > 0 ? floor : null;
  }
  const needed = estimated / share;
  const fit = ladder.find(window => window >= needed && (!(floor > 0) || window >= floor));
  return fit || ladder[ladder.length - 1];
}

/**
 * `{ window, minimum }` when the window is known and below the profile's
 * minimum, else `null`. An unknown window or minimum is not a warning: there is
 * nothing to compare.
 */
export function contextBelowProfileMinimum({
  numCtx, autoNumCtx, profile, minByProfile, features, featureCatalog,
}) {
  const minimum = Number(profileMinimumContext({ profile, features, minByProfile, featureCatalog }));
  if (!Number.isFinite(minimum) || minimum <= 0) return null;
  const window = effectiveContextWindow(numCtx, autoNumCtx);
  if (window === null || window >= minimum) return null;
  return { window, minimum };
}
