'use strict';
// Turn `blindlint check --format json` output into editor problems. No VS Code imports, so it runs under plain Node tests.

const path = require('path');

const SEVERITIES = ['error', 'warning', 'info'];

/**
 * @param {string} stdout  JSON printed by `blindlint check --format json`
 * @param {string} target  absolute path that was checked: a project folder, a .tex file or a PDF
 * @returns {{placed: Map<string, object[]>, unplaced: object[]}}
 *   placed: absolute file -> problems with a 0-based line; unplaced: problems with no source line (PDF pages, metadata)
 */
function parseFindings(stdout, target, exists = () => true) {
  const data = JSON.parse(stdout);
  const root = /\.(tex|ltx)$/i.test(target) ? path.dirname(target) : target;
  const placed = new Map();
  const unplaced = [];
  for (const findings of Object.values(data.files || {})) {
    for (const f of findings) {
      const severity = SEVERITIES.includes(f.severity) ? f.severity : 'warning';
      const item = {
        rule: f.rule,
        severity,
        message: f.message,
        hint: f.hint || null,
        snippet: f.snippet || null,
        where: describe(f),
        line: f.line ? Math.max(0, f.line - 1) : 0,
      };
      const file = f.file && !/\.pdf$/i.test(f.file) ? path.resolve(root, f.file) : null;
      if (file && exists(file)) {
        if (!placed.has(file)) placed.set(file, []);
        placed.get(file).push(item);
      } else {
        unplaced.push(item);
      }
    }
  }
  return { placed, unplaced };
}

function describe(f) {
  const parts = [];
  if (f.page) parts.push(`page ${f.page}`);
  if (f.line) parts.push(`${f.file}:${f.line}`);
  if (f.where) parts.push(f.where);
  return parts.join(', ') || 'document';
}

function diagnosticText(item) {
  return item.hint ? `${item.message}\nHint: ${item.hint}` : item.message;
}

function counts(items) {
  const c = { error: 0, warning: 0, info: 0 };
  for (const i of items) c[i.severity] += 1;
  return c;
}

/** Arguments for `blindlint check`. */
function checkArgs(target, { venue = '', args = [], showNotes = false } = {}) {
  const out = ['check', '--format', 'json', '--fail-on', 'never'];
  if (venue) out.push('--venue', venue);
  if (showNotes) out.push('--show-info');
  return [...out, ...args, target];
}

module.exports = { parseFindings, diagnosticText, counts, checkArgs };
