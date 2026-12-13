// Escapes every single `$` in Markdown that does not delimit inline math under
// Pandoc's `tex_math_dollars` rule, so remark-math reads it as a literal.
//
// remark-math pairs any two single dollars in a paragraph. Prose that uses `$`
// as a currency sign ("o teto de R$ 56 bi ... até R$ 56 bilhões") therefore
// became one inline formula: both dollar signs vanished and KaTeX rendered the
// words between them as italic math identifiers, one per line when copied.
//
// Pandoc's rule tells the two apart:
//   - an opening `$` has a non-space character immediately to its right;
//   - a closing `$` has a non-space character immediately to its left and is
//     not immediately followed by a digit.
// So `$x^2$` and `$a + b$` stay math, while `R$ 56`, `$20,000 and $30,000`
// and `US$ 5` are text. An inline span never crosses a blank line.
//
// Left untouched: fenced code (``` and ~~~), inline code spans, backslash
// escapes, and runs of two or more dollars (`$$...$$` display math, whose
// content is skipped as a whole). A lone dollar that falls inside a span
// already identified as math (`$a $b$`) is escaped as well, so remark-math
// pairs the same delimiters as this scan; KaTeX renders `\$` as a dollar sign.

const isSpace = (ch) => ch === undefined || /\s/.test(ch);
const isDigit = (ch) => ch !== undefined && ch >= '0' && ch <= '9';

function dollarRunLength(text, i) {
  let j = i;
  while (text[j] === '$') j += 1;
  return j - i;
}

// Index of the blank line that ends the paragraph containing `from`.
function paragraphEnd(text, from) {
  const match = /\n[ \t]*\n/g;
  match.lastIndex = from;
  const found = match.exec(text);
  return found ? found.index : text.length;
}

// Index of the next unescaped run of exactly `length` dollars at or after
// `from`, or -1.
function findRun(text, from, length, end = text.length) {
  for (let i = from; i < end; i += 1) {
    if (text[i] === '\\') { i += 1; continue; }
    if (text[i] !== '$') continue;
    const run = dollarRunLength(text, i);
    if (run === length) return i;
    i += run - 1;
  }
  return -1;
}

function escapeProse(text) {
  const escapeAt = new Set();
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === '\\') { i += 2; continue; }
    if (ch !== '$') { i += 1; continue; }

    const run = dollarRunLength(text, i);
    if (run >= 2) {
      const close = findRun(text, i + run, run);
      i = close === -1 ? i + run : close + run;
      continue;
    }

    // A single `$`: math only if it opens and a valid closer follows it in
    // the same paragraph.
    let closer = -1;
    const lonelyInside = [];
    if (!isSpace(text[i + 1])) {
      const end = paragraphEnd(text, i);
      for (let j = i + 1; j < end; j += 1) {
        if (text[j] === '\\') { j += 1; continue; }
        if (text[j] !== '$') continue;
        const innerRun = dollarRunLength(text, j);
        if (innerRun === 1 && !isSpace(text[j - 1]) && !isDigit(text[j + 1])) {
          closer = j;
          break;
        }
        if (innerRun === 1) lonelyInside.push(j);
        j += innerRun - 1;
      }
    }

    if (closer === -1) {
      escapeAt.add(i);
      i += 1;
    } else {
      lonelyInside.forEach((j) => escapeAt.add(j));
      i = closer + 1;
    }
  }

  if (escapeAt.size === 0) return text;
  let out = '';
  for (let k = 0; k < text.length; k += 1) {
    if (escapeAt.has(k)) out += '\\';
    out += text[k];
  }
  return out;
}

function escapeOutsideInlineCode(segment) {
  return segment
    .split(/(`[^`]*`)/g)
    .map((part) => (part.startsWith('`') && part.endsWith('`') ? part : escapeProse(part)))
    .join('');
}

export function escapeNonMathDollars(markdown) {
  return String(markdown ?? '')
    .split(/(```[\s\S]*?```|~~~[\s\S]*?~~~)/g)
    .map((part) => (part.startsWith('```') || part.startsWith('~~~') ? part : escapeOutsideInlineCode(part)))
    .join('');
}
