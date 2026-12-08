import test from 'node:test';
import assert from 'node:assert/strict';
import { runAgentTurn } from '../loop.js';
import { createAgentTools } from '../toolset.js';
import { buildSystemPrompt } from '../context.js';
import { MAX_PAGE_CHARS, createWebTools } from '../web.js';
import { htmlToText } from '../html.js';

/** A transport answering each request from `routes(request)`, recording what was asked. */
function fakeTransport(routes) {
  const requests = [];
  const transport = async (request) => {
    requests.push({ ...request, json: request.body ? JSON.parse(request.body) : null });
    const { status = 200, headers = {}, text = '' } = routes(request);
    async function* body() {
      for (let index = 0; index < text.length; index += 1000) yield text.slice(index, index + 1000);
    }
    return { status, headers, body: body(), text: async () => text };
  };
  transport.requests = requests;
  return transport;
}

const tool = (tools, name) => tools.find((candidate) => candidate.name === name);

test('every model gets the same tools: project files, edits and the web', () => {
  const names = createAgentTools({ workspace: {}, transport: async () => {}, getSearch: async () => null }).map((t) => t.name);
  assert.deepEqual(names, ['list_files', 'read_file', 'search_files', 'edit_file', 'create_file', 'web_search', 'fetch_page']);
  const prompt = buildSystemPrompt({ projectName: 'alpha', today: '2026-12-08' });
  assert.match(prompt, /web_search/);
  assert.match(prompt, /fetch_page/);
  assert.match(prompt, /cannot compile LaTeX or run commands/);
});

test('Brave results come back as title, URL and snippet', async () => {
  const transport = fakeTransport(() => ({
    text: JSON.stringify({ web: { results: [{ title: 'KaTeX', url: 'https://katex.org/', description: 'Fast   math\ntypesetting' }] } }),
  }));
  const tools = createWebTools({ transport, getSearch: async () => ({ provider: 'brave', apiKey: 'k1' }) });
  const result = await tool(tools, 'web_search').run({ query: 'katex macros', max_results: 50 });
  assert.equal(result, 'Web search results for: katex macros\n\n**KaTeX** — [katex.org](https://katex.org/)\nFast math typesetting');
  const [request] = transport.requests;
  assert.equal(request.method, 'GET');
  assert.match(request.url, /^https:\/\/api\.search\.brave\.com\/res\/v1\/web\/search\?q=katex%20macros&count=10$/);
  assert.equal(request.headers['X-Subscription-Token'], 'k1');
});

test('Tavily and Ollama are asked with a bearer key and a JSON body', async () => {
  for (const [provider, url] of [['tavily', 'https://api.tavily.com/search'], ['ollama', 'https://ollama.com/api/web_search']]) {
    const transport = fakeTransport(() => ({ text: JSON.stringify({ results: [{ title: 'T', url: 'https://x.org', content: 'body' }] }) }));
    const tools = createWebTools({ transport, getSearch: async () => ({ provider, apiKey: 'secret' }) });
    const result = await tool(tools, 'web_search').run({ query: 'q' });
    assert.match(result, /https:\/\/x\.org/);
    const [request] = transport.requests;
    assert.equal(request.url, url);
    assert.equal(request.method, 'POST');
    assert.equal(request.headers.Authorization, 'Bearer secret');
    assert.equal(request.json.query, 'q');
    assert.equal(request.json.max_results, 5);
  }
});

test('a search that is off, or an API without its key, says so and asks nothing of any service', async () => {
  const transport = fakeTransport(() => { throw new Error('no request expected'); });
  const off = createWebTools({ transport, getSearch: async () => null });
  await assert.rejects(tool(off, 'web_search').run({ query: 'q' }), { name: 'WebError', message: /turned off.*Settings > Web search/ });
  const keyless = createWebTools({ transport, getSearch: async () => ({ provider: 'brave', apiKey: '' }) });
  await assert.rejects(tool(keyless, 'web_search').run({ query: 'q' }), { name: 'WebError', message: /Brave Search has no API key/ });
  assert.equal(transport.requests.length, 0);
});

test('a refused search is reported to the model with the status, not as results', async () => {
  const transport = fakeTransport(() => ({ status: 401, text: '{"error":"invalid key"}' }));
  const tools = createWebTools({ transport, getSearch: async () => ({ provider: 'tavily', apiKey: 'bad' }) });
  const complete = (() => {
    const replies = [
      { content: '', reasoning: '', toolCalls: [{ id: 'c1', name: 'web_search', arguments: '{"query":"q"}' }] },
      { content: 'Search failed.', reasoning: '', toolCalls: [] },
    ];
    const seen = [];
    const fn = async (request) => { seen.push(request.messages); return replies.shift(); };
    fn.seen = seen;
    return fn;
  })();
  await runAgentTurn({ complete, messages: [], tools, approve: async () => true });
  const toolMessage = complete.seen[1].find((message) => message.role === 'tool');
  assert.match(toolMessage.content, /^Error: Tavily answered HTTP 401: \{"error":"invalid key"\}/);
});

test('a page is read as text without scripts, styles or markup', async () => {
  const html = `<!doctype html><html><head><title>Fermat &amp; primes</title><style>p{}</style></head>
    <body><nav>Menu</nav><script>alert(1)</script><h1>Little theorem</h1><p>If <i>p</i> is prime,&nbsp;a<sup>p</sup> &#8801; a.</p>
    <ul><li>one</li><li>two</li></ul></body></html>`;
  const transport = fakeTransport(() => ({ headers: { 'content-type': 'text/html; charset=utf-8' }, text: html }));
  const result = await tool(createWebTools({ transport, getSearch: async () => null }), 'fetch_page').run({ url: 'https://example.org/fermat' });
  assert.match(result, /^Fermat & primes\nhttps:\/\/example\.org\/fermat\n/);
  assert.match(result, /Little theorem/);
  assert.match(result, /If p is prime, a p ≡ a\./);
  assert.match(result, /• one\n\n?• two/);
  assert.doesNotMatch(result, /alert|Menu|p\{\}/);
});

test('a long page is cut, and its next part is read from an offset', async () => {
  const text = 'x'.repeat(MAX_PAGE_CHARS + 500);
  const transport = fakeTransport(() => ({ headers: { 'content-type': 'text/plain' }, text }));
  const fetchPage = tool(createWebTools({ transport, getSearch: async () => null }), 'fetch_page');
  const first = await fetchPage.run({ url: 'https://example.org/a.txt' });
  assert.match(first, new RegExp(`call fetch_page with offset ${MAX_PAGE_CHARS} for more`));
  const second = await fetchPage.run({ url: 'https://example.org/a.txt', offset: MAX_PAGE_CHARS });
  assert.match(second, new RegExp(`\\(from character ${MAX_PAGE_CHARS}\\)\\n${'x'.repeat(500)}$`));
});

test('pages that are not text, other schemes and failed requests are refused with a reason', async () => {
  const transport = fakeTransport(({ url }) => (url.endsWith('.pdf')
    ? { headers: { 'content-type': 'application/pdf' }, text: '%PDF' }
    : { status: 404, text: 'missing' }));
  const fetchPage = tool(createWebTools({ transport, getSearch: async () => null }), 'fetch_page');
  await assert.rejects(fetchPage.run({ url: 'https://example.org/paper.pdf' }), { name: 'WebError', message: /application\/pdf/ });
  await assert.rejects(fetchPage.run({ url: 'https://example.org/gone' }), { name: 'WebError', message: /HTTP 404/ });
  await assert.rejects(fetchPage.run({ url: 'file:///etc/passwd' }), { name: 'Error', message: /Only http and https/ });
  await assert.rejects(fetchPage.run({ url: 'not a url' }), /is not a URL/);
});

test('htmlToText decodes entities and keeps paragraphs apart', () => {
  const { title, text } = htmlToText('<title>A &lt;b&gt;</title><p>one&#x2014;two</p><p>three<br>four</p>');
  assert.equal(title, 'A <b>');
  assert.equal(text, 'one—two\n\nthree\nfour');
});
