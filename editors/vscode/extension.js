'use strict';

const vscode = require('vscode');
const { workspace, window, commands } = vscode;
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { createInterface } = require('node:readline');
const { capture, checkPath, checkText } = require('./capture');

function outside(root, filename) {
  const relative = path.relative(root, filename);
  return relative === '..' || relative.startsWith('../');
}

function launch(config) {
  const folders = workspace.workspaceFolders;
  if (!workspace.isTrusted || folders?.length !== 1 || folders[0].uri.scheme !== 'file' ||
      process.platform === 'win32') {
    throw new Error('Open one trusted local POSIX workspace folder');
  }
  const root = folders[0].uri.fsPath;
  const realRoot = fs.realpathSync(root);
  if (root !== realRoot) throw new Error('Open the workspace through its real path');
  if (!path.isAbsolute(config) || !outside(root, config) ||
      !outside(root, fs.realpathSync(config)) || !fs.statSync(config).isFile()) {
    throw new Error('Choose an absolute config file outside the workspace');
  }

  // Resolve PATH before changing cwd. Never load an executable from the project.
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (!path.isAbsolute(dir)) continue;
    const candidate = path.join(dir, 'draftsync');
    let real;
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      if (!fs.statSync(candidate).isFile()) continue;
      real = fs.realpathSync(candidate);
    } catch { continue; }
    if (!outside(root, candidate) || !outside(root, real)) {
      throw new Error('Move the draftsync executable outside the workspace');
    }
    const child = spawn(candidate, ['host', config], {
      cwd: root, env: { ...process.env, DRAFTSYNC_EDITOR: 'vscode' }, stdio: 'pipe',
    });
    return { child, root };
  }
  throw new Error('Install draftsync on PATH and restart VS Code');
}

class Client {
  constructor(notify) {
    this.notify = notify;
    this.views = new Map();
    this.provider = workspace.registerTextDocumentContentProvider('draftsync', {
      provideTextDocumentContent: uri => this.views.get(uri.toString()),
    });
    this.close = workspace.onDidCloseTextDocument(doc => this.views.delete(doc.uri.toString()));
  }

  start(config) {
    if (this.child) throw new Error('A host is already running');
    const { child, root } = launch(config);
    this.root = root;
    this.child = child;
    let diagnostic = '';
    child.stderr.setEncoding('utf8').on('data', chunk => {
      diagnostic = (diagnostic + chunk).slice(-1024);
    });
    const fail = error => {
      if (this.child !== child) return;
      this.stop();
      this.notify({ event: 'error', error: error.message });
    };
    child.on('error', fail);
    child.stdin.on('error', fail);
    child.on('close', code => fail(new Error(`Host exited (${code}) ${diagnostic.trim()}`)));
    const lines = createInterface({ input: child.stdout, crlfDelay: Infinity });
    lines.on('error', fail);
    lines.on('line', line => {
      if (this.child !== child) return;
      try {
        const message = JSON.parse(line);
        if (message.event === 'ready' && typeof message.socket === 'string') {
          this.socket = message.socket;
          this.notify(message);
        } else if (message.event === 'proposal') {
          this.stage(message);
        } else {
          if (message.event === 'error') throw new Error(message.error);
          const { id, op, paths } = message;
          let response;
          try {
            if (op !== 'capture') throw new Error('Unsupported editor operation');
            response = { id, buffers: capture(root, paths, workspace.textDocuments) };
            const versions = new Map(paths.map(name => [name, response.buffers[name]?.version]));
            this.lastCapture = { paths, versions };
          } catch (error) {
            response = { id, error: error.message };
          }
          child.stdin.write(JSON.stringify(response) + '\n');
        }
      } catch (error) { fail(error); }
    });
  }

  stage(message) {
    if (!this.lastCapture || typeof message.token !== 'string' || !message.token) {
      throw new Error('Unexpected proposal');
    }
    const { changes } = message;
    if (changes !== undefined && (!Array.isArray(changes) || !changes.length ||
        'path' in message || 'text' in message || 'version' in message)) {
      throw new Error('Invalid proposal change list');
    }
    const seen = new Set();
    for (const change of changes || [message]) {
      const name = checkPath(change.path);
      checkText(change.text);
      if (!this.lastCapture.versions.get(name) || seen.has(name) ||
          typeof change.version !== 'string' || !change.version) {
        throw new Error(`Unexpected proposal target: ${name}`);
      }
      seen.add(name);
    }
    this.baseline = this.lastCapture;
    this.proposal = message;
    this.notify(message);
  }

  async review() {
    const proposal = this.proposal;
    if (!proposal) throw new Error('No staged proposal');
    const id = randomUUID();
    const snapshot = (name, side, text) => {
      const uri = vscode.Uri.from({ scheme: 'draftsync', path: '/' + name, query: `${id}-${side}` });
      this.views.set(uri.toString(), text);
      return uri;
    };
    if (proposal.changes) {
      const { paths, versions } = this.baseline;
      const checkedCapture = () => {
        if (proposal !== this.proposal) throw new Error('Proposal expired');
        const buffers = capture(this.root, paths, workspace.textDocuments);
        for (const { path, version } of proposal.changes) {
          if (buffers[path]?.version !== version) throw new Error(`${path} changed, request a new proposal`);
        }
        for (const name of paths) {
          if (buffers[name]?.version !== versions.get(name)) {
            throw new Error(`${name} changed, request a new proposal`);
          }
        }
        return buffers;
      };
      const buffers = checkedCapture();
      // Use only virtual documents, including the resource for each file
      // header. Opening a header must never switch to a writable target.
      const resources = proposal.changes.map(({ path, text }) => {
        const original = snapshot(path, 'current', buffers[path].text);
        const modified = snapshot(path, 'proposed', text);
        return [modified, original, modified];
      });
      const count = resources.length === 1 ? '1 file' : `${resources.length} files`;
      await commands.executeCommand('vscode.changes', `Draftsync · ${count} · Read-only snapshot`, resources);
      checkedCapture(); // Typing or a newer proposal may race the asynchronous command.
      return proposal.changes.map(change => change.path);
    }
    const name = proposal.path;
    const current = capture(this.root, [name], workspace.textDocuments)[name];
    if (!current) throw new Error(`Open ${name} before reviewing this proposal`);
    const label = current.version === proposal.version ? 'Buffer snapshot' : 'Changed buffer snapshot';
    await commands.executeCommand('vscode.diff', snapshot(name, 'current', current.text),
      snapshot(name, 'proposed', proposal.text), `${name} · ${label} ↔ Staged proposal`);
    return [name];
  }

  stop() {
    const child = this.child;
    this.child = this.socket = undefined;
    this.proposal = this.baseline = this.lastCapture = undefined;
    if (child && child.exitCode === null && child.signalCode === null) {
      // EOF lets the Python host cancel work and remove its socket.
      child.stdin.end();
      const terminate = setTimeout(() => child.kill(), 1000);
      const kill = setTimeout(() => child.kill('SIGKILL'), 3000);
      terminate.unref();
      kill.unref();
      return new Promise(resolve => child.once('close', () => {
        clearTimeout(terminate);
        clearTimeout(kill);
        resolve();
      }));
    }
  }

  dispose() {
    const stopped = this.stop();
    this.close.dispose();
    this.provider.dispose();
    this.views.clear();
    return stopped;
  }
}

function activate(context) {
  const status = window.createStatusBarItem(vscode.StatusBarAlignment.Left);
  status.command = 'draftsync.copySocket';
  status.text = 'Draftsync';
  const client = new Client(message => {
    if (message.event === 'ready') {
      status.tooltip = `Copy Draftsync socket — ${message.socket}`;
      status.show();
    } else if (message.event === 'proposal') {
      const targets = message.changes?.map(change => change.path).join(', ') || message.path;
      window.showInformationMessage(`Draftsync staged ${targets}. Use Draftsync: Review Staged Proposal.`);
    } else {
      status.hide();
      window.showErrorMessage(`Draftsync — ${message.error}`);
    }
  });
  context.subscriptions.push(client, status);
  function command(name, handler) {
    context.subscriptions.push(commands.registerCommand('draftsync.' + name, async () => {
      try { await handler(); }
      catch (error) { window.showErrorMessage(`Draftsync — ${error.message}`); }
    }));
  }
  command('start', async () => {
    const config = await window.showInputBox({
      title: 'Start Draftsync', prompt: 'Absolute path to a trusted config outside this folder',
    });
    if (config) client.start(config);
  });
  command('stop', () => { status.hide(); return client.stop(); });
  command('copySocket', () => {
    if (!client.socket) throw new Error('Start Draftsync first');
    return vscode.env.clipboard.writeText(client.socket);
  });
  command('review', () => client.review());
}

module.exports = { activate, Client };
