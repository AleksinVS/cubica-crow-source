import assert from 'node:assert/strict';
import {mkdtemp, rm, writeFile} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {PythonCrowRunner} from '../source/packages/product-context/src/crow-runner.ts';

const pythonExecutable = process.env.CROW_PROOF_PYTHON;
assert.ok(pythonExecutable?.startsWith('/'), 'CROW_PROOF_PYTHON must be absolute');
const bundle = await mkdtemp(path.join(os.tmpdir(), 'crow-literal-proof-'));
try {
  await writeFile(path.join(bundle, 'lesson.md'), [
    '---',
    'type: Note',
    'id: synthetic-crow-runner-proof',
    'title: Synthetic CROW wrapper proof',
    'description: Neutral offline literal search fixture.',
    '---',
    '',
    'CROW_LITERAL_PROBE_20261201 confirms the TS wrapper reaches the local engine.',
    ''
  ].join('\n'));
  const runner = new PythonCrowRunner({pythonExecutable, timeoutMs: 15000});
  let callbackCalls = 0;
  const result = await runner.run({
    version: 1,
    kind: 'request',
    id: 'synthetic-crow-ts-wrapper-proof',
    bundle,
    space_id: 'synthetic-crow-ts-wrapper-proof',
    revision: 'synthetic-revision-1',
    operation: 'search',
    args: {question: 'CROW_LITERAL_PROBE_20261201', mode: 'literal', limit: 5}
  }, async () => {
    callbackCalls += 1;
    throw new Error('literal search must not call a model callback');
  });
  assert.equal(result.ok, true);
  assert.equal(result.operation, 'search');
  assert.equal(callbackCalls, 0);
  assert.ok(result.data?.hits?.some(hit => hit.path === 'lesson.md' && hit.title === 'Synthetic CROW wrapper proof'));
  console.log(JSON.stringify({ok: true, operation: result.operation, syntheticHit: true, modelCallbacks: callbackCalls}));
} finally {
  await rm(bundle, {recursive: true, force: true});
}
