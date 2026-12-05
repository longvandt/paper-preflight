'use strict';
// Runs inside VS Code. Opens a .tex file, waits for the extension's problems, then fixes the file and saves.
const assert = require('assert');
const path = require('path');
const vscode = require('vscode');

async function waitFor(fn, ms = 60000) {
  const end = Date.now() + ms;
  for (;;) {
    const v = fn();
    if (v) return v;
    if (Date.now() > end) throw new Error('timed out');
    await new Promise(r => setTimeout(r, 200));
  }
}

exports.run = async function () {
  const root = vscode.workspace.workspaceFolders[0].uri.fsPath;
  const intro = vscode.Uri.file(path.join(root, 'sec', 'intro.tex'));
  const doc = await vscode.workspace.openTextDocument(intro);
  await vscode.window.showTextDocument(doc);

  const diags = await waitFor(() => {
    const d = vscode.languages.getDiagnostics(intro).filter(x => x.source === 'blindlint');
    return d.length ? d : null;
  });
  const email = diags.find(d => d.code.value === 'ANON005');
  assert.ok(email, 'ANON005 not shown: ' + JSON.stringify(diags));
  assert.strictEqual(email.range.start.line, 2);
  assert.strictEqual(email.severity, vscode.DiagnosticSeverity.Error);

  const edit = new vscode.WorkspaceEdit();
  edit.replace(intro, new vscode.Range(0, 0, doc.lineCount, 0), 'Intro.\n');
  await vscode.workspace.applyEdit(edit);
  await doc.save();
  await waitFor(() => vscode.languages.getDiagnostics(intro).filter(x => x.source === 'blindlint').length === 0);
  console.log('e2e: problems appear and clear on save');
};
