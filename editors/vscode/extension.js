'use strict';
// blindlint for VS Code: runs `blindlint check` on the paper and shows what it finds as problems in the editor.

const vscode = require('vscode');
const cp = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { parseFindings, diagnosticText, counts, checkArgs } = require('./lib/findings');

const README = 'https://github.com/longvandt/blindlint#checks';
const INSTALL = 'https://github.com/longvandt/blindlint/blob/main/docs/INTEGRATIONS.md#vs-code';
const WATCHED = /\.(tex|ltx|bib|sty|cls)$|(^|[\\/])\.?blindlint\.toml$/i;

let diagnostics;
let output;
let status;
const running = new Map(); // workspace folder -> {again: boolean}

function activate(context) {
  diagnostics = vscode.languages.createDiagnosticCollection('blindlint');
  output = vscode.window.createOutputChannel('blindlint');
  status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 10);
  status.command = 'blindlint.check';
  status.text = '$(checklist) blindlint';
  status.tooltip = 'Check the paper with blindlint';
  status.show();

  context.subscriptions.push(
    diagnostics,
    output,
    status,
    vscode.commands.registerCommand('blindlint.check', () => checkAll(true)),
    vscode.commands.registerCommand('blindlint.clear', () => {
      diagnostics.clear();
      setStatus(null);
    }),
    vscode.commands.registerCommand('blindlint.showOutput', () => output.show()),
    vscode.workspace.onDidSaveTextDocument(doc => {
      if (!WATCHED.test(doc.fileName)) return;
      const folder = vscode.workspace.getWorkspaceFolder(doc.uri);
      if (folder && config(folder).get('runOnSave')) check(folder, false);
    }),
  );
  return checkAll(false);
}

function deactivate() {}

function config(folder) {
  return vscode.workspace.getConfiguration('blindlint', folder.uri);
}

function checkAll(manual) {
  const folders = vscode.workspace.workspaceFolders || [];
  if (!folders.length && manual) {
    vscode.window.showInformationMessage('blindlint: open the folder that holds your paper first.');
  }
  return Promise.all(folders.map(f => check(f, manual)));
}

function expandHome(p) {
  return p && p.startsWith('~') ? path.join(os.homedir(), p.slice(1)) : p;
}

/** Run one check for a workspace folder. A save during a run queues exactly one more run; callers wait for it. */
function check(folder, manual) {
  const key = folder.uri.toString();
  const busy = running.get(key);
  if (busy) {
    busy.again = true;
    busy.manual = busy.manual || manual;
    return busy.done;
  }
  const state = { again: false, manual };
  running.set(key, state);
  state.done = (async () => {
    try {
      do {
        state.again = false;
        await runOnce(folder, state.manual);
      } while (state.again);
    } finally {
      running.delete(key);
    }
  })();
  return state.done;
}

function runOnce(folder, manual) {
  const cfg = config(folder);
  const root = folder.uri.fsPath;
  const paper = cfg.get('paper') || '';
  const target = paper ? path.resolve(root, expandHome(paper)) : root;
  if (!paper && !manual && !hasTex(root)) return Promise.resolve(); // not a LaTeX workspace: stay quiet
  const exe = expandHome(cfg.get('executable') || 'blindlint');
  const args = checkArgs(target, { venue: cfg.get('venue'), args: cfg.get('args') || [], showNotes: cfg.get('showNotes') });

  setStatus('running');
  output.appendLine(`[${new Date().toLocaleTimeString()}] ${exe} ${args.join(' ')}`);
  return new Promise(resolve => {
    cp.execFile(exe, args, { cwd: root, maxBuffer: 64 * 1024 * 1024, timeout: 300000 }, (err, stdout, stderr) => {
      if (stderr) output.appendLine(stderr.trim());
      if (err && err.code === 'ENOENT') {
        setStatus('missing');
        notInstalled(exe);
        return resolve();
      }
      let parsed;
      try {
        parsed = parseFindings(stdout, target, f => fs.existsSync(f));
      } catch (e) {
        setStatus('failed');
        const msg = (stderr || '').trim().split('\n').pop() || String(e.message || e);
        output.appendLine(`could not read the output: ${msg}`);
        if (manual) vscode.window.showErrorMessage(`blindlint: ${msg}`);
        return resolve();
      }
      publish(folder, parsed);
      resolve();
    });
  });
}

function hasTex(root) {
  try {
    const stack = [[root, 0]];
    while (stack.length) {
      const [dir, depth] = stack.pop();
      for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        if (e.isFile() && /\.tex$/i.test(e.name)) return true;
        if (e.isDirectory() && depth < 3 && !e.name.startsWith('.') && e.name !== 'node_modules') {
          stack.push([path.join(dir, e.name), depth + 1]);
        }
      }
    }
  } catch (_) {
    // unreadable folder: treat as not LaTeX
  }
  return false;
}

const SEVERITY = () => ({
  error: vscode.DiagnosticSeverity.Error,
  warning: vscode.DiagnosticSeverity.Warning,
  info: vscode.DiagnosticSeverity.Information,
});

function publish(folder, { placed, unplaced }) {
  // Clear what this folder showed before; other workspace folders keep theirs.
  const prefix = folder.uri.fsPath + path.sep;
  diagnostics.forEach(uri => {
    if (uri.fsPath.startsWith(prefix)) diagnostics.delete(uri);
  });
  const sev = SEVERITY();
  const all = [...unplaced];
  for (const [file, items] of placed) {
    all.push(...items);
    const list = items.map(item => {
      const range = new vscode.Range(item.line, 0, item.line, Number.MAX_SAFE_INTEGER);
      const d = new vscode.Diagnostic(range, diagnosticText(item), sev[item.severity]);
      d.source = 'blindlint';
      d.code = { value: item.rule, target: vscode.Uri.parse(README) };
      return d;
    });
    diagnostics.set(vscode.Uri.file(file), list);
  }
  for (const item of unplaced) {
    output.appendLine(`${item.severity.padEnd(7)} ${item.rule}  ${item.where}  ${item.message}`);
    if (item.hint) output.appendLine(`        hint: ${item.hint}`);
  }
  setStatus(counts(all), unplaced.length);
}

function setStatus(state, unplaced = 0) {
  if (state === null) {
    status.text = '$(checklist) blindlint';
    status.tooltip = 'Check the paper with blindlint';
  } else if (state === 'running') {
    status.text = '$(sync~spin) blindlint';
    status.tooltip = 'Checking the paper…';
  } else if (state === 'missing') {
    status.text = '$(warning) blindlint not installed';
    status.tooltip = 'Install blindlint, then click to check';
  } else if (state === 'failed') {
    status.text = '$(warning) blindlint failed';
    status.tooltip = 'See blindlint in the Output panel';
  } else {
    const c = state;
    status.text = c.error || c.warning ? `$(error) ${c.error} $(warning) ${c.warning}` : '$(check) blindlint';
    status.tooltip =
      `blindlint: ${c.error} error(s), ${c.warning} warning(s)` +
      (unplaced ? `; ${unplaced} about the PDF or the whole paper are listed in the Output panel` : '') +
      '. Click to check again.';
  }
}

async function notInstalled(exe) {
  const pick = await vscode.window.showErrorMessage(
    `blindlint could not run "${exe}". Install it with: pip install git+https://github.com/longvandt/blindlint, ` +
      'or set blindlint.executable to its full path.',
    'How to install',
    'Open settings',
  );
  if (pick === 'How to install') vscode.env.openExternal(vscode.Uri.parse(INSTALL));
  if (pick === 'Open settings') vscode.commands.executeCommand('workbench.action.openSettings', 'blindlint.executable');
}

module.exports = { activate, deactivate };
