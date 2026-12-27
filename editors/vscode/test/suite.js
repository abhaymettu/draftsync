'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { setTimeout: delay } = require('node:timers/promises');
const vscode = require('vscode');
const { Client } = require('../extension');
const { checkPath, capture } = require('../capture');

const { workspace, Uri, WorkspaceEdit, Range, window } = vscode;
const root = workspace.workspaceFolders[0].uri.fsPath;
const { DRAFTSYNC_CONTROL: control, DRAFTSYNC_TMP: tmp } = process.env;
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const opened = new Map();

async function edit(changes) {
  const edits = new WorkspaceEdit();
  for (const [name, text] of Object.entries(changes)) {
    const file = path.join(root, checkPath(name));
    assert.equal(fs.realpathSync(file), file);
    const doc = await workspace.openTextDocument(Uri.file(file));
    opened.set(name, doc);
    edits.replace(doc.uri, new Range(doc.positionAt(0), doc.positionAt(doc.getText().length)), text);
  }
  assert.ok(await workspace.applyEdit(edits));
  for (const [name, text] of Object.entries(changes)) {
    assert.equal(opened.get(name).getText(), text, `VS Code normalized ${name}`);
  }
}

function publish(name, data) {
  const file = path.join(control, name);
  fs.writeFileSync(file + '.tmp', JSON.stringify(data));
  fs.renameSync(file + '.tmp', file);
}

function snapshot() {
  return Object.fromEntries([...opened].map(([name, doc]) => [name, doc.getText()]));
}

async function session() {
  const marker = name => path.join(control, name);
  const deadline = Date.now() + Number(process.env.DRAFTSYNC_TEST_TIMEOUT || 300) * 1000;
  let failure;
  const client = new Client(message => {
    if (message.event === 'error') failure = new Error(message.error);
    else publish(message.event + '.json', message);
  });
  try {
    await edit(read(process.env.DRAFTSYNC_INITIAL));
    client.start(process.env.DRAFTSYNC_CONFIG);
    let number = 0;
    while (Date.now() < deadline) {
      if (failure) throw failure;
      if (fs.existsSync(marker('stop'))) return;
      if (fs.existsSync(marker('edit.json'))) {
        const changes = read(marker('edit.json'));
        fs.unlinkSync(marker('edit.json'));
        await edit(changes);
        publish('edited.json', snapshot());
        publish(`edited-${++number}.json`, snapshot());
      }
      if (fs.existsSync(marker('snapshot'))) {
        fs.unlinkSync(marker('snapshot'));
        publish('buffers.json', snapshot());
      }
      if (fs.existsSync(marker('review'))) {
        fs.unlinkSync(marker('review'));
        let result;
        try { result = { paths: await client.review() }; }
        catch (error) { result = { error: error.message }; }
        publish('reviewed.json', result);
      }
      await delay(10);
    }
    throw new Error('Timed out waiting for stop');
  } finally { await client.dispose(); }
}

async function selfTest() {
  const names = ['multi_test.go', 'testdata/tmpl1.tmpl', 'testdata/tmpl2.tmpl'];
  const [go, one, two] = names;
  const initial = {
    [go]: 'package template\nconst want = "VS-Y VS-X"\n',
    [one]: '{{define "x"}}VS-X{{end}}\r\n{{template "y"}}\r\n',
    [two]: '{{define "y"}}VS-Y{{end}}\n{{template "x"}}',
    'private.txt': 'never shared',
  };
  const saved = {
    [go]: 'package template\n',
    [one]: 'x\r\n',
    [two]: 'y\n',
    'private.txt': 'private\n',
    'clean.txt': 'read me 🦊\n',
    'closed.txt': 'disk only',
    'bom.txt': '\uFEFFbom',
  };
  for (const [name, text] of Object.entries(saved)) fs.writeFileSync(path.join(root, name), text);
  const open = name => workspace.openTextDocument(Uri.file(path.join(root, name)));
  await vscode.commands.executeCommand('vscode.open', Uri.file(path.join(root, 'clean.txt')));
  const clean = window.activeTextEditor.document;
  assert.equal(clean.isDirty, false);
  const version = doc => capture(root, ['clean.txt'], [doc])['clean.txt'].version;
  let failure;
  const before = version(clean);
  await vscode.commands.executeCommand('workbench.action.closeActiveEditor');
  await until(() => clean.isClosed);
  const again = await open('clean.txt');
  assert.notEqual(version(again), before);
  assert.throws(() => capture(root, ['clean.txt'], [again, again]), /Ambiguous/);
  assert.throws(() => capture(root, ['clean.txt'], [{...again, getText: () => '\uD800'}]), /UTF-8/);
  await open('bom.txt');
  await edit(initial);
  await window.showTextDocument(opened.get(go));
  assert.ok(names.every(name => opened.get(name).isDirty));
  assert.ok(!window.visibleTextEditors.some(e => e.document === opened.get(one)));
  let proposal;
  const client = new Client(message => {
    if (message.event === 'error') failure = new Error(message.error);
    if (message.event === 'proposal') proposal = message;
  });
  async function until(predicate) {
    for (let i = 0; i < 500; i++) {
      if (failure) throw failure;
      if (predicate()) return;
      await delay(20);
    }
    throw new Error('Timed out waiting for ' + predicate);
  }
  const config = path.join(tmp, 'explicit config.json');
  fs.writeFileSync(config, JSON.stringify({ root, initial, names, saved }));
  fs.symlinkSync(path.join(root, go), path.join(tmp, 'link'));
  try {
    for (const invalid of ['relative', path.join(root, go), path.join(tmp, 'link')]) {
      assert.throws(() => client.start(invalid), /outside/);
    }
    client.start(config);
    await until(() => client.socket === 'test.sock' && fs.existsSync(path.join(tmp, 'captured')));
    const changed = initial[one].replace('VS-X', 'VS-X2');
    await edit({ [one]: changed });
    fs.writeFileSync(path.join(tmp, 'continue'), '');
    await until(() => proposal?.token === 'multi');
    assert.deepEqual(await client.review(), [one, two]);
    const virtual = () => workspace.textDocuments.filter(doc => doc.uri.scheme === 'draftsync');
    await until(() => virtual().length === 4);
    for (const change of proposal.changes) {
      const panes = virtual().filter(doc => doc.uri.path === '/' + change.path);
      const source = opened.get(change.path);
      assert.deepEqual(panes.map(doc => doc.getText()).sort(), [source.getText(), change.text].sort());
      assert.ok(panes.every(doc => !doc.isDirty));
    }
    const reviewed = snapshot();
    assert.deepEqual(reviewed, { ...initial, [one]: changed });
    await vscode.commands.executeCommand('workbench.action.closeActiveEditor');
    await until(() => virtual().length === 0);
    // A newer proposal can arrive while the native Changes view is opening.
    const pending = client.review();
    client.stage({ ...proposal, token: 'superseding' });
    await assert.rejects(pending, /expired/);
    await until(() => virtual().length === 4);
    await edit({ [go]: '// new input\n' + initial[go] });
    fs.writeFileSync(path.join(tmp, 'recapture'), '');
    await until(() => fs.existsSync(path.join(tmp, 'recaptured')));
    await assert.rejects(client.review(), /multi_test.go changed/);
    await edit({ [two]: 'typed' });
    await assert.rejects(client.review(), /tmpl2.tmpl changed/);
    assert.equal(opened.get(two).getText(), 'typed');
    await edit({ [two]: initial[two] });
    await assert.rejects(client.review(), /tmpl2.tmpl changed/);
    assert.equal(virtual().length, 4);
    await vscode.commands.executeCommand('workbench.action.closeActiveEditor');
    await until(() => virtual().length === 0);
    fs.writeFileSync(path.join(tmp, 'single'), '');
    await until(() => proposal.token === 'stale');
    assert.equal(proposal.path, one);
    assert.equal(opened.get(one).getText(), changed);
    await client.review();
    await until(() => workspace.textDocuments.filter(doc => doc.uri.scheme === 'draftsync').length === 2);
    const diff = workspace.textDocuments.filter(doc => doc.uri.scheme === 'draftsync');
    assert.deepEqual(diff.map(doc => doc.getText()).sort(), [changed, proposal.text].sort());
    assert.equal(opened.get(one).getText(), changed);
    await client.stop();
    await until(() => fs.existsSync(path.join(tmp, 'stopped')));
    assert.equal(client.socket, undefined);
    assert.equal(client.proposal, undefined);
    for (const [name, text] of Object.entries(saved)) {
      assert.equal(fs.readFileSync(path.join(root, name), 'utf8'), text);
    }
  } finally { await client.dispose(); }

  // Exercise the installed manifest and activation path in the actual host.
  await vscode.commands.executeCommand('draftsync.stop');
  assert.ok(vscode.extensions.getExtension('draftsync.draftsync').isActive);
  const registered = await vscode.commands.getCommands();
  for (const name of ['start', 'stop', 'copySocket', 'review']) {
    assert.ok(registered.includes('draftsync.' + name));
  }
}

exports.run = async () => {
  try {
    if (control) await session();
    else await selfTest();
    fs.writeFileSync(path.join(tmp, 'passed'), '');
  } catch (error) {
    if (control) fs.writeFileSync(path.join(control, 'error.txt'), error.stack);
    throw error;
  }
};
