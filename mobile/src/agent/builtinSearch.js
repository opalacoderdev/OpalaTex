/**
 * OpalaTex's own web search on the phone: no account, no key.
 *
 * It follows the desktop's (`opalatex/web_search_config.py: do_search`, with
 * `llm_web_search.py`):
 *
 * 1. A metasearch. The desktop's `ddgs` scrapes several engines at once and
 *    ranks the union; the phone asks the engines that answer a plain HTTP
 *    client — DuckDuckGo's Lite page, Bing and Wikipedia's API — through the
 *    native transport, so no CORS rule applies. Measured on 2026-12-08: the
 *    others `ddgs` uses (DuckDuckGo's HTML page, Mojeek, Brave, Startpage,
 *    Yahoo) answered such a client with a captcha, HTTP 429 or HTTP 500; `ddgs`
 *    reaches them by impersonating a browser's TLS fingerprint, which an
 *    Android HTTP client cannot do.
 * 2. When every engine fails or comes back empty — blocked and empty look the
 *    same, as on the desktop — the built-in LLM search engine: the chat's own
 *    model starts from the desktop's bundled seed portals
 *    (`opalatex/web_rag_seeds.json`) and its knowledge of authoritative sites,
 *    reads pages with a bounded fetch, and returns JSON results. The desktop
 *    also keeps a ChromaDB index of every page it fetched; the phone has no
 *    embedding model, so it ranks the seeds by the query's words instead and
 *    keeps no index.
 *
 * Searches run one at a time, a minimum interval apart, like the desktop's:
 * bursts are what trip the engines' blocks.
 */

import seedIndex from '../../../opalatex/web_rag_seeds.json' with { type: 'json' };
import { AgentLimitError, WebError } from './errors.js';
import { runAgentTurn } from './loop.js';
import { attribute, canonicalizeUrl, decodeEntities, extractLinks, htmlToText, inlineText, sourceLabel } from './html.js';

export const MIN_INTERVAL_MS = 2000;
export const QUEUE_TIMEOUT_MS = 15000;
export const SEARCH_TIMEOUT_MS = 180000;
export const LLM_MAX_PAGES = 5;
const MAX_PAGE_PROMPT_CHARS = 6000;
const MAX_OUTGOING_LINKS = 25;
const MAX_FETCH_CHARS = 512 * 1024;
const MAX_SNIPPET_CHARS = 500;

// ── Engines ──────────────────────────────────────────────────────────────────

const languageOf = (language) => (String(language || '').toLowerCase().startsWith('pt') ? 'pt' : 'en');

/** DuckDuckGo Lite: a table whose result rows carry `result-link` and `result-snippet`. */
export function parseDuckDuckGoLite(html) {
  const tokens = [];
  for (const match of html.matchAll(/<a\b([^>]*class=['"][^'"]*\bresult-link\b[^'"]*['"][^>]*)>([\s\S]*?)<\/a>/gi)) {
    tokens.push({ at: match.index, kind: 'link', url: attribute(` ${match[1]}`, 'href'), title: inlineText(match[2]) });
  }
  for (const match of html.matchAll(/<td\b[^>]*class=['"][^'"]*\bresult-snippet\b[^'"]*['"][^>]*>([\s\S]*?)<\/td>/gi)) {
    tokens.push({ at: match.index, kind: 'snippet', text: inlineText(match[1]) });
  }
  tokens.sort((a, b) => a.at - b.at);
  const results = [];
  for (const token of tokens) {
    if (token.kind === 'link') results.push({ title: token.title, url: token.url, snippet: '' });
    else if (results.length && !results.at(-1).snippet) results.at(-1).snippet = token.text;
  }
  // Sponsored rows link through duckduckgo.com/y.js; their "more info" links
  // point at DuckDuckGo's help pages. Neither is a result.
  return results.filter((result) => {
    try {
      return !new URL(result.url).hostname.endsWith('duckduckgo.com');
    } catch {
      return false;
    }
  });
}

/** Bing's own redirect (`/ck/a?…&u=a1<base64url>`) hides the target; unwrap it. */
export function unwrapBingUrl(url) {
  try {
    const parsed = new URL(url, 'https://www.bing.com/');
    if (!parsed.hostname.endsWith('bing.com') || !parsed.pathname.startsWith('/ck/')) return parsed.href;
    const encoded = parsed.searchParams.get('u') || '';
    if (!encoded.startsWith('a1')) return '';
    const base64 = encoded.slice(2).replace(/-/g, '+').replace(/_/g, '/');
    const bytes = Uint8Array.from(atob(base64 + '='.repeat((4 - (base64.length % 4)) % 4)), (c) => c.charCodeAt(0));
    return new TextDecoder().decode(bytes);
  } catch {
    return '';
  }
}

/** Bing: each organic result is an `li.b_algo` with an `h2` link and a caption paragraph. */
export function parseBing(html) {
  const results = [];
  const starts = [...html.matchAll(/<li\b[^>]*class=["'][^"']*\bb_algo\b[^"']*["'][^>]*>/gi)].map((match) => match.index);
  starts.forEach((start, index) => {
    const block = html.slice(start, starts[index + 1] ?? html.length);
    const heading = /<h2\b[^>]*>([\s\S]*?)<\/h2>/i.exec(block);
    if (!heading) return;
    // The link either wraps the h2 or sits inside it.
    const before = block.slice(0, heading.index);
    const wrapping = [...before.matchAll(/<a\b([^>]*)>/gi)].at(-1);
    const inner = /<a\b([^>]*)>/i.exec(heading[1]);
    const anchor = inner?.[1] ?? wrapping?.[1] ?? '';
    const url = unwrapBingUrl(attribute(` ${anchor}`, 'href'));
    const caption = /<p\b[^>]*>([\s\S]*?)<\/p>/i.exec(block.slice(heading.index));
    if (!/^https?:\/\//i.test(url)) return;
    results.push({ title: inlineText(heading[1]), url, snippet: caption ? inlineText(caption[1]) : '' });
  });
  return results;
}

async function readText(transport, request) {
  const response = await transport(request);
  const text = await response.text();
  return { status: response.status, text };
}

/** Each engine: `search({query, count, language, transport, signal}) → results`, or throws. */
export const ENGINES = {
  duckduckgo: {
    label: 'DuckDuckGo',
    async search({ query, language, transport, signal }) {
      const form = new URLSearchParams({ q: query, kl: languageOf(language) === 'pt' ? 'br-pt' : 'us-en' });
      const { status, text } = await readText(transport, {
        url: 'https://lite.duckduckgo.com/lite/',
        method: 'POST',
        headers: { 'Content-Type': 'application/x-www-form-urlencoded', Accept: 'text/html' },
        body: form.toString(),
        signal,
      });
      // DuckDuckGo answers a client it is blocking with HTTP 202 and a captcha page.
      if (status === 202) throw new WebError('HTTP 202 (blocked)');
      if (status < 200 || status >= 300) throw new WebError(`HTTP ${status}`);
      return parseDuckDuckGoLite(text);
    },
  },
  bing: {
    label: 'Bing',
    async search({ query, language, transport, signal }) {
      const params = new URLSearchParams({ q: query, setlang: languageOf(language) === 'pt' ? 'pt-BR' : 'en-US' });
      const { status, text } = await readText(transport, {
        url: `https://www.bing.com/search?${params}`,
        method: 'GET',
        headers: { Accept: 'text/html' },
        signal,
      });
      if (status < 200 || status >= 300) throw new WebError(`HTTP ${status}`);
      return parseBing(text);
    },
  },
  wikipedia: {
    label: 'Wikipedia',
    // As ddgs does: the best-matching article, with its introduction.
    async search({ query, language, transport, signal }) {
      const host = `https://${languageOf(language)}.wikipedia.org/w/api.php`;
      const found = await readText(transport, {
        url: `${host}?action=opensearch&profile=fuzzy&limit=1&format=json&search=${encodeURIComponent(query)}`,
        method: 'GET',
        headers: { Accept: 'application/json' },
        signal,
      });
      if (found.status < 200 || found.status >= 300) throw new WebError(`HTTP ${found.status}`);
      const [, titles = [], , urls = []] = JSON.parse(found.text);
      if (!titles[0] || !urls[0]) return [];
      const extract = await readText(transport, {
        url: `${host}?action=query&format=json&prop=extracts&exintro=1&explaintext=1&redirects=1&titles=${encodeURIComponent(titles[0])}`,
        method: 'GET',
        headers: { Accept: 'application/json' },
        signal,
      });
      let snippet = '';
      try {
        const pages = JSON.parse(extract.text)?.query?.pages || {};
        snippet = String(Object.values(pages)[0]?.extract || '');
      } catch {
        snippet = '';
      }
      // A disambiguation page answers nothing.
      if (/may refer to:|pode referir-se a:/i.test(snippet)) return [];
      return [{ title: titles[0], url: urls[0], snippet }];
    },
  },
};

/**
 * `ddgs`' SimpleFilterRanker: Wikipedia first, then results whose title and
 * snippet both contain a query word (3+ letters), title only, snippet only,
 * neither.
 */
export function rankResults(results, query) {
  const tokens = new Set(String(query).toLowerCase().split(/[^\p{L}\p{N}_]+/u).filter((token) => token.length >= 3));
  const has = (text) => [...tokens].some((token) => String(text || '').toLowerCase().includes(token));
  const buckets = [[], [], [], [], []];
  for (const result of results) {
    if (result.title?.includes('Category:') && result.title?.includes('Wikimedia')) continue;
    if (String(result.url).includes('wikipedia.org')) { buckets[0].push(result); continue; }
    const title = has(result.title);
    const body = has(result.snippet);
    buckets[title && body ? 1 : title ? 2 : body ? 3 : 4].push(result);
  }
  return buckets.flat();
}

/** Ask every engine at once; the union without repeated URLs, ranked. */
export async function metasearch({ query, count, language, transport, signal, engines = ENGINES }) {
  const outcomes = await Promise.allSettled(
    Object.entries(engines).map(async ([name, engine]) => ({ name, results: await engine.search({ query, count, language, transport, signal }) })),
  );
  signal?.throwIfAborted?.();
  // One entry per URL; when engines repeat one, the longer snippet is kept.
  const byUrl = new Map();
  const failures = [];
  outcomes.forEach((outcome, index) => {
    const name = Object.keys(engines)[index];
    if (outcome.status === 'rejected') {
      if (outcome.reason?.name === 'AbortError') throw outcome.reason;
      failures.push(`${engines[name].label}: ${outcome.reason?.message || outcome.reason}`);
      return;
    }
    if (!outcome.value.results.length) failures.push(`${engines[name].label}: no results`);
    for (const result of outcome.value.results) {
      if (!result.url) continue;
      const key = canonicalizeUrl(result.url).replace(/\/$/, '');
      const kept = byUrl.get(key);
      if (!kept) byUrl.set(key, result);
      else if (String(result.snippet || '').length > String(kept.snippet || '').length) byUrl.set(key, { ...kept, snippet: result.snippet });
    }
  });
  return { results: rankResults([...byUrl.values()], query).slice(0, count), failures };
}

// ── One search at a time ─────────────────────────────────────────────────────

/**
 * Serializes searches and spaces them `minIntervalMs` apart; a search that
 * would wait longer than `queueTimeoutMs` for earlier ones is refused with a
 * reason instead.
 */
export function createSearchLimiter({
  minIntervalMs = MIN_INTERVAL_MS, queueTimeoutMs = QUEUE_TIMEOUT_MS, now = () => Date.now(), sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
} = {}) {
  let tail = Promise.resolve();
  let lastFinished = -Infinity;
  let queued = 0;
  return async function run(task) {
    const enqueuedAt = now();
    const previous = tail;
    let release;
    tail = new Promise((resolve) => { release = resolve; });
    queued += 1;
    try {
      await previous;
      if (now() - enqueuedAt > queueTimeoutMs) {
        throw new WebError(
          `Not run: earlier web searches were still running after ${queueTimeoutMs / 1000} s. Searches run one at a time, `
          + `at least ${minIntervalMs / 1000} s apart, so the search engines do not block them; issue web searches one after another rather than in parallel.`,
        );
      }
      const wait = minIntervalMs - (now() - lastFinished);
      if (wait > 0) await sleep(wait);
      try {
        return await task();
      } finally {
        lastFinished = now();
      }
    } finally {
      queued -= 1;
      release();
    }
  };
}

const sharedLimiter = createSearchLimiter();

// ── The LLM search engine ────────────────────────────────────────────────────

export const SEEDS = Array.isArray(seedIndex?.entries) ? seedIndex.entries : [];

/** The seed portals closest to the query by shared words; always some, as the desktop's top-k. */
export function rankSeeds(query, seeds = SEEDS, limit = 8) {
  const tokens = String(query).toLowerCase().split(/[^\p{L}\p{N}_]+/u).filter((token) => token.length >= 3);
  const scored = seeds.map((seed, index) => {
    const haystack = `${seed.title} ${seed.summary} ${seed.category} ${seed.source}`.toLowerCase();
    return { seed, index, score: tokens.filter((token) => haystack.includes(token)).length };
  });
  scored.sort((a, b) => b.score - a.score || a.index - b.index);
  return scored.slice(0, limit).map((entry) => entry.seed);
}

const SYSTEM_PROMPT =
  'You are an embedded LLM web search engine. You have NO external search API. '
  + 'You discover and verify answers by combining seed portals, your own knowledge of authoritative URLs, '
  + 'and step-by-step HTTP navigation via fetch_page(url). Always output a JSON array of results '
  + 'with title, url, relevance, and snippet.';

function searchPrompt(query, count, seeds) {
  const seedLines = seeds.length
    ? seeds.map((seed, index) => `${index + 1}. [${seed.title}](${seed.url}) — ${seed.source || sourceLabel(seed.url)}\n   ${seed.summary || ''}`).join('\n')
    : '(No seed portals.)';
  return [
    `User search query: ${query}`,
    `Maximum results to return: ${count}`,
    '',
    `Seed portals:\n${seedLines}`,
    '',
    'Instructions:',
    '1. Pick the seed portals that can lead to the answer.',
    '2. Complement them with likely authoritative URLs from your own knowledge (e.g., official docs, Wikipedia, PyPI, GitHub, arXiv).',
    '3. Use fetch_page(url) to read candidate pages and follow promising outgoing links. Never call fetch_page on the same URL twice.',
    `4. Return ONLY a JSON array of up to ${count} result objects sorted by relevance descending, each with keys: `
      + '"title" (string), "source" (short outlet or site name, e.g. "Reuters" or "g1.globo.com"), '
      + '"url" (string), "relevance" (float 0.0-1.0), and "snippet" (string).',
  ].join('\n');
}

/** The JSON array of results in a model's answer, cleaned; [] when there is none. */
export function parseJsonResults(raw) {
  let text = String(raw || '').trim();
  const fence = /```(?:json)?\s*([\s\S]*?)```/.exec(text);
  if (fence) text = fence[1].trim();
  const start = text.indexOf('[');
  const end = text.lastIndexOf(']');
  if (start < 0 || end <= start) return [];
  let parsed;
  try {
    parsed = JSON.parse(text.slice(start, end + 1));
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];
  return parsed
    .filter((item) => item && typeof item === 'object' && String(item.url || '').trim())
    .map((item) => {
      const relevance = Number(item.relevance);
      return {
        title: String(item.title || item.url).trim(),
        source: String(item.source || '').trim(),
        url: String(item.url).trim(),
        relevance: Number.isFinite(relevance) ? Math.max(0, Math.min(1, relevance)) : 0.5,
        snippet: String(item.snippet || '').trim(),
      };
    });
}

/** The page reader the search model uses: one visit per URL, a page budget, text and links. */
function createSearchFetch({ transport, signal, maxPages }) {
  const visited = new Set();
  const pages = [];
  const tool = {
    name: 'fetch_page',
    description: 'Fetch an HTTP(S) web page and return its clean text and outgoing links. Never call twice on the same URL.',
    parameters: { type: 'object', properties: { url: { type: 'string' } }, required: ['url'] },
    async run(args) {
      let url;
      try {
        url = new URL(String(args?.url || '').trim());
        if (url.protocol !== 'http:' && url.protocol !== 'https:') throw new Error('scheme');
      } catch {
        return `[fetch_page] Invalid URL: only http:// and https:// URLs are supported (got: ${JSON.stringify(args?.url ?? '')}).`;
      }
      const canonical = canonicalizeUrl(url.href);
      if (visited.has(canonical)) return `[fetch_page] Already visited ${canonical}. Do not re-fetch the same URL; choose another link or return your final results.`;
      if (pages.length >= maxPages) return `[fetch_page] Fetch budget exhausted (${maxPages} pages). Synthesize and return your final results now.`;
      visited.add(canonical);
      let response;
      let body = '';
      try {
        response = await transport({ url: canonical, method: 'GET', headers: { Accept: 'text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5' }, signal });
        for await (const chunk of response.body) {
          body += chunk;
          if (body.length > MAX_FETCH_CHARS) break;
        }
      } catch (error) {
        if (error?.name === 'AbortError') throw error;
        pages.push(null);
        return `[fetch_page] Failed to fetch ${canonical}: ${error?.message || error}`;
      }
      if (response.status < 200 || response.status >= 300) {
        pages.push(null);
        return `[fetch_page] HTTP error ${response.status} fetching ${canonical}`;
      }
      const html = /html/i.test(response.headers?.['content-type'] || '') || /^\s*<(!doctype|html)/i.test(body);
      const { title, text } = html ? htmlToText(body) : { title: '', text: decodeEntities(body).trim() };
      const links = html ? extractLinks(body, canonical, MAX_OUTGOING_LINKS) : [];
      pages.push({ title: title || canonical, url: canonical, snippet: text.slice(0, 400).trim(), relevance: 0.75 });
      const excerpt = text.length > MAX_PAGE_PROMPT_CHARS ? `${text.slice(0, MAX_PAGE_PROMPT_CHARS)}\n...[page content truncated]` : text;
      const linkLines = links.map((link) => `- ${link.url}${link.text ? ` (${link.text})` : ''}`).join('\n') || '(none)';
      return `Title: ${title || canonical}\nURL: ${canonical}\n\nContent:\n${excerpt}\n\nOutgoing links:\n${linkLines}`;
    },
  };
  return { tool, pages: () => pages.filter(Boolean) };
}

/** The built-in LLM search engine, on the chat's model. Returns result objects. */
export async function llmWebSearch({ query, count, complete, transport, signal, maxPages = LLM_MAX_PAGES, seeds = rankSeeds(query, SEEDS, Math.max(8, count * 2)) }) {
  const reader = createSearchFetch({ transport, signal, maxPages });
  let content = '';
  try {
    const result = await runAgentTurn({
      complete,
      messages: [{ role: 'system', content: SYSTEM_PROMPT }, { role: 'user', content: searchPrompt(query, count, seeds) }],
      tools: [reader.tool],
      approve: async () => false,
      signal,
      maxSteps: maxPages + 5,
    });
    content = result.content;
  } catch (error) {
    // Out of steps: what was read still answers, as the desktop's return_last.
    if (!(error instanceof AgentLimitError)) throw error;
  }
  const parsed = parseJsonResults(content);
  if (parsed.length) return parsed.sort((a, b) => b.relevance - a.relevance).slice(0, count);
  // The model gave no usable JSON: the pages it read, else the seeds.
  const read = reader.pages();
  if (read.length) return read.slice(0, count);
  return seeds.slice(0, count).map((seed) => ({ title: seed.title, url: seed.url, source: seed.source, snippet: seed.summary || '', relevance: 0.5 }));
}

// ── The search ───────────────────────────────────────────────────────────────

/** Results as the desktop formats them: title, a compact source link, the snippet. */
export function formatResults(query, results) {
  const blocks = results.map((result) => {
    const label = sourceLabel(result.url, result.source);
    const snippet = String(result.snippet || '').replace(/\s+/g, ' ').trim();
    const clipped = snippet.length > MAX_SNIPPET_CHARS ? `${snippet.slice(0, MAX_SNIPPET_CHARS - 1)}…` : snippet;
    const header = `**${result.title || result.url}** — [${label}](${result.url})`;
    return clipped ? `${header}\n${clipped}` : header;
  });
  return `Web search results for: ${query}\n\n${blocks.join('\n\n---\n\n')}`;
}

/**
 * The built-in search: the metasearch, and the LLM engine when it finds
 * nothing. `complete` is the chat's model; without one the fallback cannot
 * run and the engines' failures are reported instead.
 */
export async function builtinSearch({
  query, count, language, transport, complete, signal, limiter = sharedLimiter, engines = ENGINES, timeoutMs = SEARCH_TIMEOUT_MS,
}) {
  const controller = new AbortController();
  const onAbort = () => controller.abort(signal.reason);
  if (signal?.aborted) controller.abort(signal.reason);
  else signal?.addEventListener('abort', onAbort, { once: true });
  const timer = setTimeout(() => controller.abort(new WebError(`The web search did not finish within ${timeoutMs / 1000} s.`)), timeoutMs);
  try {
    const found = await limiter(() => metasearch({ query, count, language, transport, signal: controller.signal, engines }));
    if (found.results.length) return formatResults(query, found.results);
    if (!complete) {
      throw new WebError(`No results for "${query}". ${found.failures.join('; ')}. Blocked and empty answers look the same, so this may be the engines throttling: waiting helps.`);
    }
    const results = await llmWebSearch({ query, count, complete, transport, signal: controller.signal });
    // Said in the result, so neither the model nor the user takes these for
    // the engines' own answers.
    const note = `(The search engines returned nothing — ${found.failures.join('; ')}. `
      + 'These results come from OpalaTex\'s LLM search, run on the chat\'s model.)';
    if (!results.length) return `No results for "${query}". ${note}`;
    return `${formatResults(query, results)}\n\n${note}`;
  } catch (error) {
    if (controller.signal.aborted && !signal?.aborted && controller.signal.reason instanceof WebError) throw controller.signal.reason;
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener?.('abort', onAbort);
  }
}
