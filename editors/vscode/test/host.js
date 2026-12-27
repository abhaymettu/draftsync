#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const { createInterface } = require('node:readline');
const { setTimeout: delay } = require('node:timers/promises');

async function run() {
  const [, , command, config] = process.argv;
  const { root, initial, names, saved } = JSON.parse(fs.readFileSync(config, 'utf8'));
  assert.equal(command, 'host');
  assert.equal(process.env.DRAFTSYNC_EDITOR, 'vscode');
  assert.equal(process.cwd(), root);
  const marker = name => path.join(path.dirname(config), name);
  const send = message => console.log(JSON.stringify(message));
  const lines = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
  const request = async (id, paths) => {
    send({ id, op: 'capture', paths });
    const reply = JSON.parse((await lines.next()).value);
    assert.equal(reply.id, id);
    return reply;
  };
  send({ event: 'ready', socket: 'test.sock', editor: 'vscode' });
  const paths = [...names, 'clean.txt', 'closed.txt'];
  const { buffers } = await request('first', paths);
  assert.deepEqual(Object.keys(buffers).sort(), [...names, 'clean.txt'].sort());
  for (const name of Object.keys(buffers)) {
    assert.equal(buffers[name].text, initial[name] ?? saved[name]);
    assert.ok(buffers[name].version);
  }
  assert.deepEqual((await request('check', paths)).buffers, buffers);
  assert.match((await request(3, ['bom.txt'])).error, /UTF-8/);
  assert.match((await request(4, ['../unsafe'])).error, /relative/);
  assert.match((await request(5, [names[0], names[0]])).error, /Duplicate/);
  fs.writeFileSync(marker('captured'), '');
  while (!fs.existsSync(marker('continue'))) await delay(10);
  const changed = (await request(6, paths)).buffers;
  const name = names[1];
  assert.notEqual(changed[name].version, buffers[name].version);
  assert.equal(changed[name].text, initial[name].replace('VS-X', 'VS-X2'));
  assert.deepEqual(changed[names[0]], buffers[names[0]]);
  // Simulate an obsolete reply arriving after Stop closes stdin.
  process.stdin.on('end', () => send({ event: 'ready', socket: 'obsolete.sock' }));
  process.on('SIGTERM', () => {
    fs.writeFileSync(marker('stopped'), '');
    process.exit(0);
  });
  const changes = names.slice(1).map(path => ({
    path, text: changed[path].text.replace('VS-', '🌙-'), version: changed[path].version,
  }));
  send({ event: 'proposal', changes, token: 'multi' });
  while (!fs.existsSync(marker('recapture'))) await delay(10);
  const after = (await request(7, paths)).buffers;
  assert.notEqual(after[names[0]].version, changed[names[0]].version);
  for (const target of names.slice(1)) assert.deepEqual(after[target], changed[target]);
  fs.writeFileSync(marker('recaptured'), '');
  while (!fs.existsSync(marker('single'))) await delay(10);
  send({ event: 'proposal', path: name, text: initial[name].replace('VS-X', 'VS-Z'),
    version: buffers[name].version, token: 'stale' });
  await delay(30000);
  throw new Error('Host was not stopped');
}
run().catch(error => { console.error(error); process.exit(1); });
