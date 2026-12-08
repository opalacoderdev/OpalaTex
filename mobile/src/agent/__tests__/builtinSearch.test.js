import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  SEEDS, builtinSearch, createSearchLimiter, metasearch, parseBing, parseDuckDuckGoLite, parseJsonResults, rankResults, rankSeeds, unwrapBingUrl,
} from '../builtinSearch.js';
import { createWebTools } from '../web.js';
import { extractLinks } from '../html.js';

// Real pages saved on 2026-12-08 for the query "teorema de Fermat".
const fixture = (name) => readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf-8');

/** A transport answering by URL prefix; records every request. */
function routes(table) {
  const requests = [];
  const transport = async (request) => {
    requests.push(request);
    const key = Object.keys(table).filter((prefix) => request.url.startsWith(prefix)).sort((a, b) => b.length - a.length)[0];
    if (!key) throw new TypeError(`no route for ${request.url}`);
    const answer = typeof table[key] === 'function' ? table[key](request) : table[key];
    const { status = 200, headers = { 'content-type': 'text/html' }, text = '' } = answer;
    async function* body() { yield text; }
    return { status, headers, body: body(), text: async () => text };
  };
  transport.requests = requests;
  return transport;
}

const noWait = createSearchLimiter({ minIntervalMs: 0 });
const wikipediaEmpty = { 'https://pt.wikipedia.org/': { text: '["q",[],[],[]]' }, 'https://en.wikipedia.org/': { text: '["q",[],[],[]]' } };

test('DuckDuckGo Lite results are read from the real page, without sponsored rows', () => {
  const results = parseDuckDuckGoLite(fixture('duckduckgo-lite.html'));
  assert.ok(results.length >= 5, String(results.length));
  assert.equal(results[0].url, 'https://pt.wikipedia.org/wiki/%C3%9Altimo_teorema_de_Fermat');
  assert.match(results[0].title, /Último teorema de Fermat/);
  assert.ok(results[0].snippet.length > 20);
  assert.ok(results.every((result) => !result.url.includes('duckduckgo.com')));
  assert.ok(results.every((result) => result.title && /^https?:\/\//.test(result.url)));
});

test('Bing results are read from the real page', () => {
  const results = parseBing(fixture('bing.html'));
  assert.ok(results.length >= 3, String(results.length));
  const infoescola = results.find((result) => result.url.includes('infoescola.com'));
  assert.equal(infoescola.title, 'Último Teorema de Fermat - Matemática - InfoEscola');
  assert.match(infoescola.snippet, /Pierre de Fermat/);
});

test("Bing's redirect links are unwrapped to their target", () => {
  const target = 'https://example.org/page?a=1';
  const encoded = Buffer.from(target).toString('base64url');
  assert.equal(unwrapBingUrl(`https://www.bing.com/ck/a?!&&p=x&u=a1${encoded}&ntb=1`), target);
  assert.equal(unwrapBingUrl('https://example.org/direct'), 'https://example.org/direct');
  assert.equal(unwrapBingUrl('https://www.bing.com/ck/a?u=zz'), '');
});

test('ranking follows ddgs: Wikipedia, then title and snippet, title, snippet, neither', () => {
  const ranked = rankResults([
    { title: 'Nothing', url: 'https://a.org', snippet: 'nothing' },
    { title: 'Snippet', url: 'https://b.org', snippet: 'about fermat' },
    { title: 'Fermat title', url: 'https://c.org', snippet: 'x' },
    { title: 'Fermat both', url: 'https://d.org', snippet: 'fermat' },
    { title: 'Wiki', url: 'https://en.wikipedia.org/wiki/X', snippet: '' },
  ], 'Fermat theorem');
  assert.deepEqual(ranked.map((result) => result.url), ['https://en.wikipedia.org/wiki/X', 'https://d.org', 'https://c.org', 'https://b.org', 'https://a.org']);
});

test('the metasearch merges every engine, drops repeated URLs and names the ones that failed', async () => {
  const transport = routes({
    'https://lite.duckduckgo.com/': { text: fixture('duckduckgo-lite.html') },
    'https://www.bing.com/': { status: 429, text: 'slow down' },
    'https://pt.wikipedia.org/w/api.php?action=opensearch': { text: '["teorema",["Último teorema de Fermat"],[""],["https://pt.wikipedia.org/wiki/%C3%9Altimo_teorema_de_Fermat"]]' },
    'https://pt.wikipedia.org/w/api.php?action=query': { text: '{"query":{"pages":{"1":{"extract":"Em teoria dos números, o último teorema de Fermat..."}}}}' },
  });
  const { results, failures } = await metasearch({ query: 'teorema de Fermat', count: 5, language: 'pt-BR', transport });
  assert.equal(results.length, 5);
  assert.equal(results.filter((result) => result.url === 'https://pt.wikipedia.org/wiki/%C3%9Altimo_teorema_de_Fermat').length, 1);
  // DuckDuckGo and Wikipedia both found the article; the longer snippet is kept.
  const article = results.find((result) => result.url === 'https://pt.wikipedia.org/wiki/%C3%9Altimo_teorema_de_Fermat');
  assert.ok(article.snippet.length > 100, article.snippet);
  assert.deepEqual(failures, ['Bing: HTTP 429']);
  const ddg = transport.requests.find((request) => request.url.startsWith('https://lite.duckduckgo.com/'));
  assert.equal(ddg.method, 'POST');
  assert.match(ddg.body, /q=teorema\+de\+Fermat/);
  assert.match(ddg.body, /kl=br-pt/);
});

test('web_search uses the built-in search by default and formats like the desktop', async () => {
  const transport = routes({
    'https://lite.duckduckgo.com/': { text: fixture('duckduckgo-lite.html') },
    'https://www.bing.com/': { text: fixture('bing.html') },
    ...wikipediaEmpty,
  });
  const tools = createWebTools({ transport, getSearch: async () => ({ provider: 'builtin', apiKey: '' }), language: 'pt-BR' });
  const result = await tools.find((t) => t.name === 'web_search').run({ query: 'teorema de Fermat' });
  assert.match(result, /^Web search results for: teorema de Fermat\n\n\*\*Último teorema de Fermat/);
  assert.match(result, /— \[pt\.wikipedia\.org\]\(https:\/\/pt\.wikipedia\.org\/wiki\//);
  assert.equal(result.split('\n\n---\n\n').length, 5);
});

test('when every engine fails, the chat model searches by reading pages, and the result says so', async () => {
  const page = '<html><head><title>Fermat - Wiki</title></head><body><p>Fermat stated it in 1637.</p><a href="/wiki/Wiles">Wiles</a></body></html>';
  const transport = routes({
    'https://lite.duckduckgo.com/': { status: 202, text: 'captcha' },
    'https://www.bing.com/': { text: '<html>no results</html>' },
    ...wikipediaEmpty,
    'https://en.wikipedia.org/wiki/Fermat': { text: page },
  });
  const prompts = [];
  const replies = [
    { content: '', reasoning: '', toolCalls: [{ id: 'f1', name: 'fetch_page', arguments: '{"url":"https://en.wikipedia.org/wiki/Fermat#history"}' }] },
    { content: '```json\n[{"title":"Fermat","source":"Wikipedia","url":"https://en.wikipedia.org/wiki/Fermat","relevance":0.9,"snippet":"Stated in 1637."}]\n```', reasoning: '', toolCalls: [] },
  ];
  const complete = async (request) => { prompts.push(request.messages); return replies.shift(); };
  const result = await builtinSearch({ query: 'when did Fermat state his theorem', count: 5, language: 'en', transport, complete, limiter: noWait });
  assert.match(result, /\*\*Fermat\*\* — \[Wikipedia\]\(https:\/\/en\.wikipedia\.org\/wiki\/Fermat\)\nStated in 1637\./);
  assert.match(result, /search engines returned nothing — DuckDuckGo: HTTP 202 \(blocked\); Bing: no results; Wikipedia: no results/);
  assert.match(result, /LLM search, run on the chat's model/);
  // The model was given the seed portals and the page's text and links.
  assert.match(prompts[0][1].content, /Seed portals:\n1\. \[/);
  const toolMessage = prompts[1].find((message) => message.role === 'tool');
  assert.match(toolMessage.content, /^Title: Fermat - Wiki\nURL: https:\/\/en\.wikipedia\.org\/wiki\/Fermat\n/);
  assert.match(toolMessage.content, /Fermat stated it in 1637\./);
  assert.match(toolMessage.content, /- https:\/\/en\.wikipedia\.org\/wiki\/Wiles \(Wiles\)/);
});

test('the LLM search reads each URL once and stops at its page budget', async () => {
  const transport = routes({
    'https://lite.duckduckgo.com/': { status: 202 },
    'https://www.bing.com/': { status: 202 },
    ...wikipediaEmpty,
    'https://site.org/': (request) => ({ text: `<title>${request.url}</title><p>body</p>` }),
  });
  const calls = ['https://site.org/a', 'https://site.org/a', 'https://site.org/b', 'https://site.org/c', 'https://site.org/d', 'https://site.org/e', 'https://site.org/f'];
  const results = [];
  const complete = async (request) => {
    const last = request.messages.at(-1);
    if (last.role === 'tool') results.push(last.content);
    const next = calls.shift();
    return next
      ? { content: '', reasoning: '', toolCalls: [{ id: `c${calls.length}`, name: 'fetch_page', arguments: JSON.stringify({ url: next }) }] }
      : { content: 'no json here', reasoning: '', toolCalls: [] };
  };
  const result = await builtinSearch({ query: 'q', count: 5, language: 'en', transport, complete, limiter: noWait });
  assert.match(results[1], /Already visited https:\/\/site\.org\/a/);
  assert.match(results.at(-1), /Fetch budget exhausted \(5 pages\)/);
  assert.equal(transport.requests.filter((request) => request.url.startsWith('https://site.org/')).length, 5);
  // No JSON from the model: the pages it read are the results.
  assert.match(result, /\*\*https:\/\/site\.org\/a\*\* — \[site\.org\]/);
});

test('without a model to fall back on, a failed metasearch is reported with each engine', async () => {
  const transport = routes({ 'https://lite.duckduckgo.com/': { status: 202 }, 'https://www.bing.com/': { status: 500 }, ...wikipediaEmpty });
  await assert.rejects(
    builtinSearch({ query: 'q', count: 5, language: 'en', transport, complete: null, limiter: noWait }),
    { name: 'WebError', message: /DuckDuckGo: HTTP 202 \(blocked\); Bing: HTTP 500; Wikipedia: no results\..*throttling/ },
  );
});

test('searches run one at a time, spaced apart, and a long queue is refused', async () => {
  let clock = 0;
  const slept = [];
  const limiter = createSearchLimiter({ minIntervalMs: 2000, queueTimeoutMs: 15000, now: () => clock, sleep: async (ms) => { slept.push(ms); clock += ms; } });
  const order = [];
  const task = (name, duration) => async () => { order.push(`start ${name}`); clock += duration; order.push(`end ${name}`); return name; };
  const results = await Promise.all([limiter(task('a', 100)), limiter(task('b', 100))]);
  assert.deepEqual(results, ['a', 'b']);
  assert.deepEqual(order, ['start a', 'end a', 'start b', 'end b']);
  assert.deepEqual(slept, [2000]);
  const slow = limiter(task('slow', 20000));
  await assert.rejects(limiter(task('late', 1)), /Not run: earlier web searches were still running after 15 s/);
  await slow;
});

test('the seed portals closest to the query come first, and there are always some', () => {
  assert.ok(SEEDS.length >= 40);
  const latex = rankSeeds('LaTeX package documentation', SEEDS, 3);
  assert.ok(latex.some((seed) => seed.url === 'https://ctan.org/'), latex.map((seed) => seed.url).join(' '));
  assert.equal(rankSeeds('zzzz qqqq', SEEDS, 8).length, 8);
});

test('the model answer is read as JSON results, tolerating fences and prose', () => {
  assert.deepEqual(parseJsonResults('Here:\n```json\n[{"url":"https://a.org","relevance":3}]\n```'), [
    { title: 'https://a.org', source: '', url: 'https://a.org', relevance: 1, snippet: '' },
  ]);
  assert.deepEqual(parseJsonResults('no array'), []);
  assert.deepEqual(parseJsonResults('[{"title":"no url"}]'), []);
});

test('links are resolved, deduplicated and kept out of scripts', () => {
  const links = extractLinks('<a href="/x#a">X</a><a href="/x#b">again</a><script>"<a href=\'/js\'>"</script><a href="mailto:a@b">m</a><a href="https://o.org">O</a>', 'https://s.org/p/');
  assert.deepEqual(links, [{ url: 'https://s.org/x', text: 'X' }, { url: 'https://o.org/', text: 'O' }]);
});
