const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

const appPath = path.join(__dirname, '..', 'static', 'app.js');

class Element {
  constructor() {
    this._innerHTML = '';
    this.nodes = new Map();
    this.textContent = '';
    this.hidden = false;
    this.style = {};
    this.scrollTop = 0;
    this.value = '';
    this.dataset = {};
  }
  set innerHTML(value) { this._innerHTML = value; this.nodes.clear(); }
  get innerHTML() { return this._innerHTML; }
  querySelector(selector) {
    if (!this.nodes.has(selector)) this.nodes.set(selector, new Element());
    return this.nodes.get(selector);
  }
  querySelectorAll() { return []; }
  replaceChildren() { this.innerHTML = ''; }
  classList = { add() {}, remove() {} };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

function response(body, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() { return body; },
    async text() { return String(body); },
  };
}

function harness(fetchImpl = async () => response({})) {
  const elements = new Map();
  const document = {
    querySelector(selector) {
      if (!elements.has(selector)) elements.set(selector, new Element());
      return elements.get(selector);
    },
  };
  const context = {
    document,
    fetch: fetchImpl,
    console: { warn() {}, log() {}, error() {} },
    setTimeout,
    clearTimeout,
    AbortController,
    Date,
    Promise,
    Math,
    JSON,
    String,
    encodeURIComponent,
    devicePixelRatio: 1,
    ResizeObserver: class { observe() {} disconnect() {} },
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    sessionStorage: { getItem() { return null; }, setItem() {} },
    navigator: { clipboard: { writeText() {} } },
  };
  vm.createContext(context);
  let source = fs.readFileSync(appPath, 'utf8');
  source = source.replace('const POLL_INTERVAL=2000,REQUEST_TIMEOUT=15000;', 'const POLL_INTERVAL=20,REQUEST_TIMEOUT=200;');
  source = source.replace(/\nstartThree\(\);pollingLoop\(\);\s*$/, '');
  source += `
    globalThis.__inspectorTest = {
      state, poll, pollingLoop, stopPolling, switchRun, selectObject, refreshRoom, loadModel,
      setThree(three, loader, view) { THREE=three; GLTFLoader=loader; roomView=view; }
    };
  `;
  vm.runInContext(source, context, { filename: appPath });
  return { api: context.__inspectorTest, elements, element: selector => document.querySelector(selector) };
}

function wait(ms) { return new Promise(resolve => setTimeout(resolve, ms)); }

async function waitFor(predicate, message) {
  const end = Date.now() + 1000;
  while (Date.now() < end) {
    if (predicate()) return;
    await wait(5);
  }
  assert.fail(message);
}

const runs = [{ id: 'run', label: 'Run', outcome: 'running' }];
const runSignature = JSON.stringify(runs.map(run => [run.id, run.label, run.outcome]));

function snapshot(scan = 'Scan', objects = []) {
  return {
    scan,
    run: { id: 'run', outcome: 'running' },
    stages: {},
    seedValidation: 'unknown',
    counts: { objects: objects.length, references: 0, assets3d: 0, confirmed: 0 },
    objects,
    room: null,
    refreshedAt: new Date().toISOString(),
  };
}

function objectRow(id, options = {}) {
  return {
    id,
    category: 'chair',
    route: 'unknown',
    shared: [],
    stages: { dino: 'unknown', reconstruction: 'unknown', authoring: 'unknown', validation: 'unknown' },
    availability: { crops: false, prompt: !!options.prompt, reference: false, glb: false, glbCurrent: false, code: false },
    thumbnail: null,
    sourceImages: [],
    crops: [],
    dinoMeta: [],
    modelMetadata: [],
    references: [],
    prompts: options.prompt ? [{ id: `prompt-${id}`, revision: 'same' }] : [],
    glbs: [],
    code: [],
    previews: [],
    artifacts: options.artifacts || [],
    metadata: {},
  };
}

test('poll loop waits for slow responses and never overlaps refresh requests', async () => {
  const gate = deferred();
  let runsCalls = 0, active = 0, maxActive = 0;
  const fetchImpl = async url => {
    active++;
    maxActive = Math.max(maxActive, active);
    let result;
    if (url === '/api/runs') {
      runsCalls++;
      result = runsCalls === 1 ? await gate.promise : response({ runs, default: 'run' });
    } else result = response(snapshot());
    active--;
    return result;
  };
  const { api } = harness(fetchImpl);
  api.state.runId = 'run';
  api.state.runSignature = runSignature;
  const loop = api.pollingLoop();
  await wait(5);
  assert.equal(runsCalls, 1);
  await wait(35);
  assert.equal(runsCalls, 1, 'a slow request should not be overlapped by the interval');
  gate.resolve(response({ runs, default: 'run' }));
  await waitFor(() => runsCalls >= 2, 'automatic polling did not resume after the slow request');
  assert.equal(maxActive, 1);
  api.stopPolling();
  await loop;
});

test('switching runs discards a late response from the previously selected run', async () => {
  const stateStarted = deferred(), releaseState = deferred();
  const fetchImpl = async url => {
    if (url === '/api/runs') return response({ runs: [{ id: 'old', label: 'Old', outcome: 'running' }], default: 'old' });
    stateStarted.resolve();
    return releaseState.promise; // deliberately ignores AbortSignal
  };
  const { api, elements } = harness(fetchImpl);
  api.state.runId = 'old';
  api.state.runSignature = JSON.stringify([['old', 'Old', 'running']]);
  const pending = api.poll();
  await stateStarted.promise;
  api.switchRun('new');
  releaseState.resolve(response(snapshot('stale old run')));
  await pending;
  assert.equal(api.state.data, null);
  assert.equal(elements.get('#scan-name').textContent, 'Loading selected run…');
});

test('API failures preserve the last snapshot and automatic refresh recovers', async () => {
  let calls = 0;
  const fetchImpl = async url => {
    if (url === '/api/runs') {
      calls++;
      if (calls === 1) return response({ error: 'temporarily offline' }, 503);
      return response({ runs, default: 'run' });
    }
    return response(snapshot('Recovered'));
  };
  const { api, element } = harness(fetchImpl);
  api.state.runId = 'run';
  api.state.runSignature = runSignature;
  const previous = snapshot('Last good snapshot');
  api.state.data = previous;
  element('#scan-name').textContent = 'Last good snapshot · running';
  const loop = api.pollingLoop();
  await waitFor(() => element('#refresh-time').textContent === 'Refresh failed', 'failure was not shown');
  assert.equal(api.state.data, previous);
  assert.equal(element('#scan-name').textContent, 'Last good snapshot · running');
  await waitFor(() => api.state.data?.scan === 'Recovered', 'polling did not recover automatically');
  assert.ok(calls >= 2);
  api.stopPolling();
  await loop;
});

test('rapid object selection cannot insert an outdated prompt and stage metadata refreshes', async () => {
  const promptA = deferred(), promptB = deferred();
  const fetchImpl = async url => url.includes('prompt-Chair0') ? promptA.promise : promptB.promise;
  const { api, elements } = harness(fetchImpl);
  api.state.runId = 'run';
  api.state.data = snapshot('Scan', [objectRow('Chair0', { prompt: true }), objectRow('Chair1', { prompt: true })]);
  const first = api.selectObject('Chair0');
  const second = api.selectObject('Chair1');
  promptB.resolve(response('Chair1 current prompt'));
  await second;
  promptA.resolve(response('Chair0 stale prompt'));
  await first;
  const detail = elements.get('#detail-content');
  assert.match(detail.innerHTML, /<h2>Chair1<\/h2>/);
  assert.match(detail.querySelector('#prompt-slot').innerHTML, /Chair1 current prompt/);
  assert.doesNotMatch(detail.querySelector('#prompt-slot').innerHTML, /Chair0 stale prompt/);

  const changing = objectRow('Table0', { artifacts: [{ id: 'fixed', revision: 'same' }] });
  api.state.data = snapshot('Scan', [changing]);
  await api.selectObject('Table0');
  changing.stages.reconstruction = 'failed';
  changing.metadata.status = 'failed';
  await api.selectObject('Table0');
  assert.match(detail.innerHTML, /failed/);
  const unchanged = detail.innerHTML;
  await api.selectObject('Table0');
  assert.equal(detail.innerHTML, unchanged, 'unchanged object data should not rebuild the detail panel');
});

test('polling refreshes stage metadata when artifact revisions stay unchanged', async () => {
  const initialRow = objectRow('Table0', { artifacts: [{ id: 'fixed', revision: 'same' }] });
  const changedRow = { ...initialRow, stages: { ...initialRow.stages, reconstruction: 'failed' } };
  const fetchImpl = async url => url === '/api/runs'
    ? response({ runs, default: 'run' })
    : response(snapshot('Scan', [changedRow]));
  const { api, elements } = harness(fetchImpl);
  api.state.runId = 'run';
  api.state.runSignature = runSignature;
  api.state.data = snapshot('Scan', [initialRow]);
  await api.selectObject('Table0');
  const before = api.state.detailSig;
  await api.poll();
  await Promise.resolve();
  assert.notEqual(api.state.detailSig, before);
  assert.match(elements.get('#detail-content').innerHTML, /reconstruction <b class="failed-text">failed<\/b>/);
});

function fakeThree() {
  class Vector3 {
    set(x, y, z) { this.x = x; this.y = y; this.z = z; return this; }
  }
  class Box3 {
    setFromObject() { return this; }
    getSize(vector) { return vector.set(1, 1, 1); }
    getCenter(vector) { return vector.set(0, 0, 0); }
  }
  return { Vector3, Box3 };
}

function fakeModel(name) {
  const model = {
    name,
    children: [{}],
    position: { sub() {} },
    disposed: false,
    traverse(callback) { callback({ geometry: { dispose: () => { model.disposed = true; } } }); },
  };
  return model;
}

function fakeView() {
  const added = [], removed = [];
  const view = {
    model: null,
    disposed: false,
    scene: { add: model => added.push(model), remove: model => removed.push(model) },
    camera: { position: { set() {} }, updateProjectionMatrix() {} },
    controls: { target: { set() {} }, update() {} },
  };
  return { view, added, removed };
}

test('stale object model callbacks are ignored and failed replacements keep the prior model', () => {
  const callbacks = [];
  class Loader { load(url, success, _progress, failure) { callbacks.push({ url, success, failure }); } }
  const { api } = harness();
  const { view, added } = fakeView();
  const previous = fakeModel('previous');
  view.model = previous;
  const artifact = { id: 'new-model', revision: '1' };
  api.setThree(fakeThree(), Loader, null);
  let current = true;
  api.loadModel(view, artifact, false, () => current);
  current = false;
  callbacks[0].success({ scene: fakeModel('stale') });
  assert.equal(view.model, previous);
  assert.deepEqual(added, []);

  api.loadModel(view, { id: 'replacement', revision: '2' }, false, () => true);
  callbacks[1].failure(new Error('temporary network failure'));
  assert.equal(view.model, previous);
});

test('room metadata updates without a reload and late models from the previous run are discarded', () => {
  const callbacks = [];
  class Loader { load(url, success, _progress, failure) { callbacks.push({ url, success, failure }); } }
  const { api, elements } = harness();
  const { view, added } = fakeView();
  api.setThree(fakeThree(), Loader, view);
  api.state.runId = 'run-a';
  const roomA = { id: 'room-a', revision: '1', name: 'Room.glb', path: 'a/Room.glb', mtime: 1e6, validation: 'unknown' };
  api.refreshRoom({ room: roomA });
  api.refreshRoom({ room: { ...roomA, validation: 'stale' } });
  assert.equal(callbacks.length, 1, 'metadata changes should not reload an unchanged model');
  assert.match(elements.get('#room-label').textContent, /seed stale/);

  api.switchRun('run-b');
  const roomB = { id: 'room-b', revision: '2', name: 'Room.glb', path: 'b/Room.glb', mtime: 2e6, validation: 'validated' };
  api.refreshRoom({ room: roomB });
  assert.equal(callbacks.length, 2);
  const stale = fakeModel('old run');
  const current = fakeModel('new run');
  callbacks[0].success({ scene: stale });
  callbacks[1].success({ scene: current });
  assert.deepEqual(added, [current]);
  assert.equal(stale.disposed, true);
  assert.equal(view.model, current);
});
