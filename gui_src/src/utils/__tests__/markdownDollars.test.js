// Currency dollars must not pair up into inline math.
//
// remark-math pairs any two single `$` in a paragraph, so a model reply that
// wrote "o teto de R$ 56 bi ... até R$ 56 bilhões" lost both dollar signs and
// rendered the words between them as KaTeX identifiers. escapeNonMathDollars
// applies Pandoc's tex_math_dollars rule before remark-math sees the text.
import test from 'node:test';
import assert from 'node:assert/strict';
import { escapeNonMathDollars } from '../markdownDollars.js';

for (const [name, input, expected] of [
  ['currency followed by a space', 'teto de R$ 56 bi e até R$ 56 bilhões', 'teto de R\\$ 56 bi e até R\\$ 56 bilhões'],
  ['amounts glued to digits', '$20,000 and $30,000', '\\$20,000 and \\$30,000'],
  ['a lone dollar at the end', 'custa 5 US$', 'custa 5 US\\$'],
  ['a dollar alone in a paragraph', 'antes $x\n\ndepois y$', 'antes \\$x\n\ndepois y\\$'],
]) {
  test(`escapes ${name}`, () => {
    assert.equal(escapeNonMathDollars(input), expected);
  });
}

for (const [name, input] of [
  ['inline math', 'seja $x^2 + y$ o valor'],
  ['math followed by punctuation', 'onde $a$, $b$ e $c$.'],
  ['math across a line break', 'seja $a +\nb$ aqui'],
  ['display math', '$$\na $ b\n$$'],
  ['inline double-dollar math', 'Inline $$x^2$$ here'],
  ['an escaped dollar', 'preço \\$ 5 e $x$'],
  ['inline code', 'rode `echo $HOME` agora'],
  ['fenced code', '```sh\necho $PATH and R$ 5\n```'],
  ['tilde fenced code', '~~~\ncost: $ 5\n~~~'],
]) {
  test(`leaves ${name} untouched`, () => {
    assert.equal(escapeNonMathDollars(input), input);
  });
}

test('currency and math in the same paragraph', () => {
  assert.equal(
    escapeNonMathDollars('Com R$ 10 compra-se $n$ itens.'),
    'Com R\\$ 10 compra-se $n$ itens.',
  );
});

test('a closer followed by a digit is not a closer', () => {
  assert.equal(escapeNonMathDollars('de $5 a R$30'), 'de \\$5 a R\\$30');
});

test('a lone dollar inside a math span is escaped so the pairing agrees', () => {
  assert.equal(escapeNonMathDollars('$a $b$'), '$a \\$b$');
});

test('non-string input', () => {
  assert.equal(escapeNonMathDollars(undefined), '');
  assert.equal(escapeNonMathDollars(null), '');
});
