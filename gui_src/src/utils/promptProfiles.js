// A catalog model's prompt (opalatex/prompt_profiles.py): its features say what
// the main agent can do, its profile how much it is told about it -- the full
// guidance of each feature (detailed) or one line (concise). The feature
// groups, their costs and the defaults come from the backend
// (`prompt_features`, read by ModelCatalogProvider), so they are not restated
// here beyond the fallbacks used before the catalog has loaded.
export const PROMPT_PROFILES = ['detailed', 'concise'];

export const DEFAULT_PROMPT_PROFILE = 'detailed';

// What a new model starts with: talk, search the web, run commands, compile
// LaTeX and ask the user (prompt_profiles.DEFAULT_FEATURES).
export const DEFAULT_PROMPT_FEATURES = ['web', 'commands', 'latex', 'ask'];

export function normalizePromptProfile(profile) {
  const value = String(profile || '').trim().toLowerCase();
  return PROMPT_PROFILES.includes(value) ? value : DEFAULT_PROMPT_PROFILE;
}

/** The features a new model starts with, as the backend states them. */
export function defaultPromptFeatures(featureCatalog) {
  const fromCatalog = featureCatalog && featureCatalog.default_features;
  return Array.isArray(fromCatalog) ? [...fromCatalog] : [...DEFAULT_PROMPT_FEATURES];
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

/** What one feature group adds to every request under *profile*. */
export function featureGroupTokens(group, profile) {
  const value = normalizePromptProfile(profile) === 'detailed' ? group.detailed_tokens : group.tokens;
  return Number(value) || 0;
}

function perProfile(value, profile) {
  if (value && typeof value === 'object') return Number(value[normalizePromptProfile(profile)]) || 0;
  return Number(value) || 0;
}

/**
 * Estimated tokens of the request's fixed part for *profile* and *features*,
 * the same sum as prompt_profiles.estimated_tokens. `null` without a catalog.
 */
export function estimatedFeatureTokens(features, featureCatalog, profile) {
  if (!featureCatalog || !Array.isArray(featureCatalog.groups)) return null;
  const selected = new Set(normalizePromptFeatures(features, featureCatalog));
  let total = perProfile(featureCatalog.base_tokens, profile);
  for (const group of featureCatalog.groups) {
    if (selected.has(group.id)) total += featureGroupTokens(group, profile);
  }
  if (selected.size > 0) total += perProfile(featureCatalog.tool_contract_tokens, profile);
  return total;
}

/**
 * The minimum context window of *profile* with *features*, as in
 * prompt_profiles.min_context_tokens: the smallest window of the ladder whose
 * baseline share holds the estimated request, never below the floor. `null`
 * without a catalog.
 */
export function profileMinimumContext({ profile, features, featureCatalog }) {
  const estimated = estimatedFeatureTokens(features, featureCatalog, profile);
  const ladder = (featureCatalog && featureCatalog.context_ladder) || [];
  const share = Number(featureCatalog && featureCatalog.baseline_share);
  if (estimated === null || !ladder.length || !(share > 0)) return null;
  const floor = Number(featureCatalog.min_context_floor) || 0;
  const needed = estimated / share;
  const fit = ladder.find(window => window >= needed && window >= floor);
  return fit || ladder[ladder.length - 1];
}

/**
 * `{ window, minimum }` when the window is known and below the minimum of the
 * profile and features, else `null`. An unknown window or minimum is not a
 * warning: there is nothing to compare.
 */
export function contextBelowProfileMinimum({
  numCtx, autoNumCtx, profile, features, featureCatalog,
}) {
  const minimum = Number(profileMinimumContext({ profile, features, featureCatalog }));
  if (!Number.isFinite(minimum) || minimum <= 0) return null;
  const window = effectiveContextWindow(numCtx, autoNumCtx);
  if (window === null || window >= minimum) return null;
  return { window, minimum };
}
