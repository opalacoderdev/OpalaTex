/**
 * The phone's web tools: `web_search` and `fetch_page`.
 *
 * The desktop searches through a metasearch scraper with an LLM + RAG engine
 * behind it; neither runs in the app. The phone instead asks a search API the
 * user chose in Settings, with a key typed on the phone and kept in the native
 * secret store like the model keys. Without one, `web_search` says so instead
 * of trying some other engine: a search the user did not set up would send
 * their questions to a service they did not pick.
 *
 * Requests go through the same transport as the model calls (native HTTP on the
 * device), so CORS does not decide which sites a page can be read from.
 */

import { WebError } from './errors.js';
import { ToolInputError } from './tools.js';

export const DEFAULT_RESULTS = 5;
export const MAX_RESULTS = 10;
export const MAX_PAGE_CHARS = 20000;
// What is read off the wire before the page is cut: enough for any article,
// bounded so a huge or endless response cannot fill the phone's memory.
export const MAX_DOWNLOAD_CHARS = 2_000_000;

/**
 * Search APIs the phone can use. `request` builds the HTTP request, `results`
 * reads `{title, url, snippet}` out of the provider's answer.
 */
export const WEB_SEARCH_PROVIDERS = {
  brave: {
    label: 'Brave Search',
    keyUrl: 'https://api-dashboard.search.brave.com/',
    request: ({ query, count, apiKey }) => ({
      url: `https://api.search.brave.com/res/v1/web/search?q=${encodeURIComponent(query)}&count=${count}`,
      method: 'GET',
      headers: { Accept: 'application/json', 'X-Subscription-Token': apiKey },
    }),
    results: (payload) => (payload?.web?.results || []).map((item) => ({
      title: item?.title, url: item?.url, snippet: item?.description,
    })),
  },
  tavily: {
    label: 'Tavily',
    keyUrl: 'https://app.tavily.com/',
    request: ({ query, count, apiKey }) => ({
      url: 'https://api.tavily.com/search',
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${apiKey}` },
      body: JSON.stringify({ query, max_results: count, search_depth: 'basic' }),
    }),
    results: (payload) => (payload?.results || []).map((item) => ({
      title: item?.title, url: item?.url, snippet: item?.content,
    })),
  },
  ollama: {
    label: 'Ollama web search',
    keyUrl: 'https://ollama.com/settings/keys',
    request: ({ query, count, apiKey }) => ({
      url: 'https://ollama.com/api/web_search',
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${apiKey}` },
      body: JSON.stringify({ query, max_results: count }),
    }),
    results: (payload) => (payload?.results || []).map((item) => ({
      title: item?.title, url: item?.url, snippet: item?.content,
    })),
  },
};

function requireString(args, name) {
  const value = args?.[name];
  if (typeof value !== 'string' || !value.trim()) throw new ToolInputError(`"${name}" must be a non-empty string.`);
  return value.trim();
}

function clip(text, limit) {
  const value = String(text ?? '').replace(/\s+/g, ' ').trim();
  return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
}

/** Read a response body as text, stopping (and cancelling) past `limit` characters. */
async function readCapped(response, limit, controller) {
  let text = '';
  for await (const chunk of response.body) {
    text += chunk;
    if (text.length > limit) {
      controller.abort();
      return { text: text.slice(0, limit), truncated: true };
    }
  }
  return { text, truncated: false };
}

function linkedSignal(signal) {
  const controller = new AbortController();
  if (signal) {
    if (signal.aborted) controller.abort();
    else signal.addEventListener('abort', () => controller.abort(), { once: true });
  }
  return controller;
}

const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', ndash: '–', mdash: '—', hellip: '…', laquo: '«', raquo: '»', copy: '©', reg: '®' };

export function decodeEntities(text) {
  return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, name) => {
    if (name[0] === '#') {
      const code = name[1].toLowerCase() === 'x' ? parseInt(name.slice(2), 16) : parseInt(name.slice(1), 10);
      try {
        return String.fromCodePoint(code);
      } catch {
        return match;
      }
    }
    return ENTITIES[name.toLowerCase()] ?? match;
  });
}

/** The readable text of an HTML page: its title, and its body without markup. */
export function htmlToText(html) {
  const titleMatch = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(html);
  const title = titleMatch ? decodeEntities(titleMatch[1]).replace(/\s+/g, ' ').trim() : '';
  const text = html
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<(script|style|noscript|svg|template|head|title|iframe)\b[\s\S]*?<\/\1\s*>/gi, ' ')
    .replace(/<(nav|footer)\b[\s\S]*?<\/\1\s*>/gi, ' ')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<li\b[^>]*>/gi, '\n• ')
    .replace(/<\/?(p|div|section|article|main|header|h[1-6]|ul|ol|li|tr|table|blockquote|pre|dl|dt|dd|figure|figcaption)\b[^>]*>/gi, '\n')
    .replace(/<[^>]+>/g, ' ');
  const body = decodeEntities(text)
    .split('\n')
    .map((line) => line.replace(/[ \t\f\v ]+/g, ' ').trim())
    .filter((line, index, lines) => line || (lines[index - 1] ?? '') !== '')
    .join('\n')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  return { title, text: body };
}

function isReadableType(contentType) {
  const type = String(contentType || '').split(';')[0].trim().toLowerCase();
  if (!type) return true;
  return type.startsWith('text/') || type === 'application/xhtml+xml' || type === 'application/json' || type.endsWith('+xml') || type === 'application/xml';
}

/**
 * @param {object} options
 * @param {Function} options.transport  see platform/transport.js
 * @param {() => Promise<{provider: string, apiKey: string} | null>} options.getSearch
 *        the search API the user set up, read when a search runs so a key saved
 *        mid-conversation is used at once; null when none is set up
 */
export function createWebTools({ transport, getSearch }) {
  return [
    {
      name: 'web_search',
      description:
        'Search the web. Returns titles, URLs and snippets; read a result in full with fetch_page. ' +
        'Use it for current facts, references and anything not in the project.',
      parameters: {
        type: 'object',
        properties: {
          query: { type: 'string' },
          max_results: { type: 'integer', minimum: 1, maximum: MAX_RESULTS, description: `Default ${DEFAULT_RESULTS}.` },
        },
        required: ['query'],
      },
      async run(args, { signal } = {}) {
        const query = requireString(args, 'query');
        const requested = Number(args.max_results);
        const count = Number.isInteger(requested) ? Math.min(MAX_RESULTS, Math.max(1, requested)) : DEFAULT_RESULTS;
        const search = await getSearch();
        if (!search?.provider) {
          throw new WebError('Web search is not set up on this phone. Tell the user to choose a search provider and enter its API key in Settings > Web search.');
        }
        const provider = WEB_SEARCH_PROVIDERS[search.provider];
        if (!provider) throw new WebError(`The web search provider "${search.provider}" is not known to this version of the app.`);
        if (!search.apiKey) {
          throw new WebError(`${provider.label} has no API key on this phone. Tell the user to enter it in Settings > Web search.`);
        }
        const response = await transport({ ...provider.request({ query, count, apiKey: search.apiKey }), signal });
        const text = await response.text();
        if (response.status < 200 || response.status >= 300) {
          throw new WebError(`${provider.label} answered HTTP ${response.status}: ${clip(text, 300)}`);
        }
        let payload;
        try {
          payload = JSON.parse(text);
        } catch {
          throw new WebError(`${provider.label} did not return search results.`);
        }
        const results = provider.results(payload).filter((item) => item.url).slice(0, count);
        if (!results.length) return `No results for "${query}".`;
        return results
          .map((item, index) => `${index + 1}. ${clip(item.title || item.url, 200)}\n   ${item.url}\n   ${clip(item.snippet, 500)}`)
          .join('\n\n');
      },
    },
    {
      name: 'fetch_page',
      description: 'Read a web page (http or https) as plain text. Long pages are cut; ask for a later part with offset.',
      parameters: {
        type: 'object',
        properties: {
          url: { type: 'string' },
          offset: { type: 'integer', minimum: 0, description: 'Character to start from, to continue a page that was cut.' },
        },
        required: ['url'],
      },
      async run(args, { signal } = {}) {
        const raw = requireString(args, 'url');
        let url;
        try {
          url = new URL(raw);
        } catch {
          throw new ToolInputError(`"${raw}" is not a URL.`);
        }
        if (url.protocol !== 'https:' && url.protocol !== 'http:') throw new ToolInputError('Only http and https pages can be read.');
        const offset = Math.max(0, Number.isInteger(Number(args.offset)) ? Number(args.offset) : 0);
        const controller = linkedSignal(signal);
        const response = await transport({
          url: url.href,
          method: 'GET',
          headers: { Accept: 'text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5' },
          signal: controller.signal,
        });
        const contentType = response.headers?.['content-type'] || '';
        if (response.status < 200 || response.status >= 300) {
          controller.abort();
          throw new WebError(`${url.href} answered HTTP ${response.status}.`);
        }
        if (!isReadableType(contentType)) {
          controller.abort();
          throw new WebError(`${url.href} is ${contentType.split(';')[0]}, not a page that can be read as text.`);
        }
        const { text: body, truncated: cutOnDownload } = await readCapped(response, MAX_DOWNLOAD_CHARS, controller);
        const html = /html|xml/i.test(contentType) || /^\s*<(!doctype|html)/i.test(body);
        const { title, text } = html ? htmlToText(body) : { title: '', text: body.trim() };
        const part = text.slice(offset, offset + MAX_PAGE_CHARS);
        const end = offset + part.length;
        const lines = [`${title ? `${title}\n` : ''}${url.href}`];
        if (offset) lines.push(`(from character ${offset})`);
        lines.push(part || (offset ? 'Nothing more on this page.' : 'The page has no readable text.'));
        if (end < text.length) lines.push(`… cut at character ${end} of ${text.length}; call fetch_page with offset ${end} for more.`);
        else if (cutOnDownload) lines.push('… the page was too large to read in full.');
        return lines.join('\n');
      },
    },
  ];
}
