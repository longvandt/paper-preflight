'use strict';
// Loads extension.js against a small fake of the VS Code API and runs the real `blindlint` command on a temporary
// LaTeX project. Skipped when `blindlint` is not installed.
const test = require('node:test');
const assert = require('node:assert');
const cp = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const Module = require('module');

const exe = process.env.BLINDLINT_EXE || 'blindlint';
const installed = cp.spawnSync(exe, ['--version']).status === 0;

function fakeVscode(folderPath, settings) {
  const diags = new Map();
  const saveHandlers = [];
  const commands = {};
  const messages = [];
  const Uri = {
    file: p => ({ fsPath: p, toString: () => 'file://' + p }),
    parse: s => ({ fsPath: s, toString: () => s }),
  };
  const folder = { uri: Uri.file(folderPath), name: 'paper', index: 0 };
  class Range {
    constructor(l1, c1, l2, c2) {
      Object.assign(this, { start: { line: l1, character: c1 }, end: { line: l2, character: c2 } });
    }
  }
  class Diagnostic {
    constructor(range, message, severity) {
      Object.assign(this, { range, message, severity });
    }
  }
  const api = {
    Range,
    Diagnostic,
    Uri,
    DiagnosticSeverity: { Error: 0, Warning: 1, Information: 2 },
    StatusBarAlignment: { Left: 1 },
    languages: {
      createDiagnosticCollection: () => ({
        set: (uri, list) => diags.set(uri.fsPath, list),
        delete: uri => diags.delete(uri.fsPath),
        clear: () => diags.clear(),
        forEach: fn => [...diags.keys()].forEach(k => fn(Uri.file(k))),
        dispose() {},
      }),
    },
    window: {
      createOutputChannel: () => ({ appendLine: l => messages.push(l), show() {}, dispose() {} }),
      createStatusBarItem: () => ({ show() {}, dispose() {} }),
      showErrorMessage: async m => messages.push('ERROR ' + m),
      showInformationMessage: async m => messages.push('INFO ' + m),
    },
    workspace: {
      workspaceFolders: [folder],
      getWorkspaceFolder: () => folder,
      getConfiguration: () => ({ get: k => settings[k] }),
      onDidSaveTextDocument: fn => (saveHandlers.push(fn), { dispose() {} }),
    },
    commands: {
      registerCommand: (id, fn) => ((commands[id] = fn), { dispose() {} }),
      executeCommand: () => {},
    },
    env: { openExternal() {} },
  };
  return { api, diags, saveHandlers, commands, messages };
}

function loadExtension(fake) {
  const orig = Module._load;
  Module._load = function (req, ...rest) {
    return req === 'vscode' ? fake.api : orig.call(this, req, ...rest);
  };
  try {
    delete require.cache[require.resolve('../extension')];
    return require('../extension');
  } finally {
    Module._load = orig;
  }
}

test('shows problems from blindlint in the right files and lines', { skip: !installed && 'blindlint not installed' }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pf-vscode-'));
  fs.mkdirSync(path.join(dir, 'sec'));
  fs.writeFileSync(path.join(dir, 'main.tex'), '\\documentclass{article}\n\\begin{document}\n\\input{sec/intro}\n\\end{document}\n');
  fs.writeFileSync(path.join(dir, 'sec', 'intro.tex'), 'Intro.\n\nWrite to jane@uni.edu.\n');
  const fake = fakeVscode(dir, { executable: exe, paper: '', venue: '', args: [], runOnSave: true, showNotes: false });
  const ext = loadExtension(fake);
  await ext.activate({ subscriptions: [] });

  const intro = fake.diags.get(path.join(dir, 'sec', 'intro.tex'));
  assert.ok(intro, 'no problems for sec/intro.tex: ' + fake.messages.join('\n'));
  const email = intro.find(d => d.code.value === 'ANON005');
  assert.equal(email.range.start.line, 2);
  assert.equal(email.severity, 0);
  assert.match(email.message, /jane@uni\.edu/);

  // Fixing the file and saving clears the problem.
  fs.writeFileSync(path.join(dir, 'sec', 'intro.tex'), 'Intro.\n');
  fake.saveHandlers[0]({ fileName: path.join(dir, 'sec', 'intro.tex'), uri: fake.api.Uri.file(dir) });
  await new Promise(r => setTimeout(r, 50));
  await fake.commands['blindlint.check']();
  assert.ok(!fake.diags.has(path.join(dir, 'sec', 'intro.tex')));
});

test('says how to install when blindlint is missing', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'pf-vscode-'));
  fs.writeFileSync(path.join(dir, 'main.tex'), 'x');
  const fake = fakeVscode(dir, { executable: path.join(dir, 'no-such-blindlint'), paper: '', args: [] });
  const ext = loadExtension(fake);
  await ext.activate({ subscriptions: [] });
  assert.ok(fake.messages.some(m => m.startsWith('ERROR') && m.includes('pip install')));
});
