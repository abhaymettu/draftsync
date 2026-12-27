'use strict';

const { randomUUID } = require('node:crypto');
const path = require('node:path');

function checkPath(name) {
  if (typeof name !== 'string' || !name.isWellFormed() || /[\\\0]/.test(name) ||
      name.split('/').some(part => ['', '.', '..', '.git'].includes(part))) {
    throw new Error('Expected a canonical workspace-relative path');
  }
  return name;
}

function checkText(text) {
  if (typeof text !== 'string' || !text.isWellFormed() || text.startsWith('\uFEFF') || text.includes('\0')) {
    throw new Error('Expected UTF-8 text without BOM or NUL');
  }
  return text;
}

// A TextDocument.version is local to a single open lifetime, even after undo.
const lifetimes = new WeakMap();

function capture(root, paths, documents) {
  if (!Array.isArray(paths)) throw new Error('Expected capture paths');
  const requested = new Map();
  for (const name of paths) {
    const file = path.join(root, checkPath(name));
    if (requested.has(file)) throw new Error('Duplicate capture path');
    requested.set(file, name);
  }

  const buffers = Object.create(null);
  let bytes = 0;
  for (const doc of documents) {
    const uri = doc.uri;
    if (uri.scheme !== 'file' && uri.scheme !== 'untitled') continue;
    const name = requested.get(uri.fsPath);
    if (name === undefined) continue;
    if (uri.scheme !== 'file' || uri.authority || uri.query || uri.fragment ||
        doc.isClosed || Object.hasOwn(buffers, name)) {
      throw new Error(`Ambiguous open document: ${name}`);
    }
    if (doc.encoding !== 'utf8') throw new Error(`${name} requires UTF-8 without BOM`);
    const text = checkText(doc.getText());
    bytes += Buffer.byteLength(text);
    if (bytes > 16 * 1024 * 1024) throw new Error('Open buffers exceed 16 MiB');
    if (!lifetimes.has(doc)) lifetimes.set(doc, randomUUID());
    buffers[name] = { text, version: `${lifetimes.get(doc)}:${doc.version}` };
  }
  return buffers;
}

module.exports = { capture, checkPath, checkText };
