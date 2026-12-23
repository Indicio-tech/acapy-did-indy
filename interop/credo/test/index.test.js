// Unit tests for index.ts: start the real agent and drive it over its JSON-RPC socket.
const test = require('node:test');
const assert = require('node:assert');
const net = require('node:net');

const RPC_PORT = 3910;
const MESSAGE_PORT = 3911;
process.env.AFJ_HOST = '127.0.0.1';
process.env.AFJ_PORT = String(RPC_PORT);
process.env.AFJ_MESSAGE_PORT = String(MESSAGE_PORT);
process.env.AFJ_ENDPOINT = `http://127.0.0.1:${MESSAGE_PORT}`;

require('ts-node').register({ transpileOnly: true });
require('../index.ts');

let socket;
let nextId = 0;
let buffer = Buffer.alloc(0);
const pending = new Map();
const notifications = [];

function onData(data) {
  buffer = Buffer.concat([buffer, data]);
  for (;;) {
    const end = buffer.indexOf('\n\n');
    if (end === -1) return;
    const length = Number(/^Content-Length: (\d+)/.exec(buffer.subarray(0, end).toString())[1]);
    if (buffer.length < end + 2 + length) return;
    const message = JSON.parse(buffer.subarray(end + 2, end + 2 + length).toString());
    buffer = buffer.subarray(end + 2 + length);
    if (message.method) notifications.push(message);
    else pending.get(message.id)?.(message);
  }
}

function call(method, params = {}) {
  const id = ++nextId;
  const body = Buffer.from(JSON.stringify({ jsonrpc: '2.0', id, method, params }));
  socket.write(`Content-Length: ${body.length}\n\n`);
  socket.write(body);
  return new Promise((resolve) => pending.set(id, resolve));
}

async function waitFor(predicate, ms = 20000) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    const found = notifications.find(predicate);
    if (found) return found;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error('timed out waiting for notification');
}

test.before(async () => {
  socket = net.connect(RPC_PORT, '127.0.0.1');
  socket.on('data', onData);
  await new Promise((resolve, reject) => socket.once('connect', resolve).once('error', reject));
});

test.after(() => socket.destroy());

test('methods that need an agent fail before initialize', async () => {
  const response = await call('createInvitation');
  assert.match(JSON.stringify(response.error), /Agent not initialized/);
});

test('initialize is idempotent', async () => {
  assert.deepStrictEqual((await call('initialize')).result, {});
  assert.deepStrictEqual((await call('initialize')).result, {});
});

test('an invitation connects and connection events are forwarded', async () => {
  const created = (await call('createInvitation')).result;
  const invitation = created.outOfBandInvitation;
  assert.ok(invitation);
  const url = `${process.env.AFJ_ENDPOINT}?oob=${Buffer.from(JSON.stringify(invitation)).toString('base64url')}`;
  const received = await call('receiveInvitation', { invitation: url });
  assert.ok(received.result, JSON.stringify(received.error));
  const event = await waitFor(
    (n) => n.method === 'event.ConnectionStateChanged' &&
      n.params.payload.connectionRecord.state === 'completed'
  );
  assert.ok(event);
});

test('resolve returns a DID document', async () => {
  const did = 'did:peer:2.Vz6MkqRYqQiSgvZQdnBytw86Qbs2ZWUkGv22od935YF4s8M7V';
  const response = await call('resolve', { did });
  assert.strictEqual(response.result?.id, did, JSON.stringify(response));
});

test('accepting an unknown credential offer or proof request is an error', async () => {
  const offer = await call('credentials.acceptOffer', { credentialRecordId: 'missing' });
  assert.match(JSON.stringify(offer.error), /not found/);
  const proof = await call('proofs.acceptRequest', { proofRecordId: 'missing' });
  assert.match(JSON.stringify(proof.error), /not found/);
});

test('presentation definitions are validated', async () => {
  const valid = {
    id: 'pd',
    input_descriptors: [{ id: 'one', constraints: { fields: [{ path: ['$.type'] }] } }],
  };
  assert.strictEqual((await call('validatePresentationDefinition', { definition: valid })).result, true);
  const invalid = { presentation_definition: {} };
  assert.strictEqual((await call('validatePresentationDefinition', { definition: invalid })).result, false);
});
