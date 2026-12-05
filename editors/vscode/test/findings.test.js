'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const { parseFindings, diagnosticText, counts, checkArgs } = require('../lib/findings');

const root = path.resolve('/work/paper');
const out = JSON.stringify({
  files: {
    [root]: [
      { rule: 'ANON005', severity: 'error', message: 'Email address: a@b.org', file: 'sec/intro.tex', line: 12, hint: 'Remove it.' },
      { rule: 'NOT002', severity: 'info', message: 'Never defined: x', file: 'main.tex', line: null },
      { rule: 'ANON001', severity: 'error', message: 'PDF metadata Author', file: '/work/paper/paper.pdf', where: 'PDF metadata' },
      { rule: 'NOT001', severity: 'warning', message: 'Used before defined', file: 'gone.tex', line: 3 },
    ],
  },
});

test('maps findings to files and 0-based lines', () => {
  const { placed, unplaced } = parseFindings(out, root, f => !f.endsWith('gone.tex'));
  const intro = placed.get(path.join(root, 'sec/intro.tex'));
  assert.equal(intro[0].line, 11);
  assert.equal(intro[0].rule, 'ANON005');
  assert.equal(placed.get(path.join(root, 'main.tex'))[0].line, 0);
  assert.deepEqual(unplaced.map(u => u.rule), ['ANON001', 'NOT001']);
  assert.equal(unplaced[0].where, 'PDF metadata');
});

test('a .tex target resolves names next to it', () => {
  const { placed } = parseFindings(out, path.join(root, 'main.tex'));
  assert.ok(placed.has(path.join(root, 'sec/intro.tex')));
});

test('text, counts and arguments', () => {
  const { placed, unplaced } = parseFindings(out, root);
  const items = [...unplaced, ...[...placed.values()].flat()];
  assert.deepEqual(counts(items), { error: 2, warning: 1, info: 1 });
  assert.equal(diagnosticText(items.find(i => i.rule === 'ANON005')), 'Email address: a@b.org\nHint: Remove it.');
  assert.deepEqual(checkArgs('/p', { venue: 'iclr', args: ['--ignore', 'NUM005'], showNotes: true }), [
    'check', '--format', 'json', '--fail-on', 'never', '--venue', 'iclr', '--show-info', '--ignore', 'NUM005', '/p',
  ]);
});

test('bad output throws', () => {
  assert.throws(() => parseFindings('blindlint: oops', root));
});
