/**
 * HTML and URL helpers shared by the web tools: page text, links, entities,
 * and the URL forms the desktop uses (`opalatex/llm_web_search.py`:
 * `canonicalize_url`, `source_label_for_url`).
 *
 * Regular expressions rather than a DOM: the agent's tests run in Node, which
 * has no DOMParser, and these pages are read for their text, not rendered.
 */

const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', ndash: '–', mdash: '—', hellip: '…', laquo: '«', raquo: '»', copy: '©', reg: '®' };

export function decodeEntities(text) {
  return String(text ?? '').replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (match, name) => {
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

/** The text of an HTML fragment on one line: tags dropped, entities decoded, spaces collapsed. */
export function inlineText(html) {
  return decodeEntities(String(html ?? '').replace(/<[^>]+>/g, ' ')).replace(/\s+/g, ' ').trim();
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

/** A URL normalised for deduplication: lower-case scheme and host, no fragment. */
export function canonicalizeUrl(url) {
  try {
    const parsed = new URL(String(url ?? '').trim());
    parsed.hash = '';
    return parsed.href;
  } catch {
    return String(url ?? '').trim();
  }
}

/** A short label for a source: the outlet when known, else the host without `www.`. */
export function sourceLabel(url, source = '') {
  const explicit = String(source ?? '').replace(/\s+/g, ' ').trim();
  if (explicit) return explicit.slice(0, 40);
  try {
    return new URL(String(url ?? '').trim()).hostname.toLowerCase().replace(/^www\./, '') || 'source';
  } catch {
    return 'source';
  }
}

/** The value of one attribute in a tag's text, entities decoded. */
export function attribute(tag, name) {
  const match = new RegExp(`\\s${name}\\s*=\\s*("([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i').exec(tag);
  if (!match) return '';
  return decodeEntities(match[2] ?? match[3] ?? match[4] ?? '');
}

/**
 * The page's outgoing http(s) links, resolved against `baseUrl`, without
 * fragments, first occurrence of each, with their text. Links inside scripts
 * and styles are not links.
 */
export function extractLinks(html, baseUrl, limit = Infinity) {
  const cleaned = String(html ?? '').replace(/<(script|style|noscript|svg|template)\b[\s\S]*?<\/\1\s*>/gi, ' ');
  const seen = new Set();
  const links = [];
  for (const match of cleaned.matchAll(/<a\b([^>]*)>([\s\S]*?)<\/a\s*>/gi)) {
    const href = attribute(` ${match[1]}`, 'href').trim();
    if (!href || href.startsWith('#')) continue;
    let resolved;
    try {
      resolved = new URL(href, baseUrl);
    } catch {
      continue;
    }
    if (resolved.protocol !== 'http:' && resolved.protocol !== 'https:') continue;
    const url = canonicalizeUrl(resolved.href);
    if (seen.has(url)) continue;
    seen.add(url);
    links.push({ url, text: inlineText(match[2]) });
    if (links.length >= limit) break;
  }
  return links;
}
