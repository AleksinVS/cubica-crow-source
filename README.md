# CROW integration for Cubica Portal

This repository contains the CROW source and Cubica integration used by the
Portal assistant. The included upstream archive pins CROW (`llmwiki2`) 1.0.5.
The checksums identify the exact source files independently of how the archive
is packaged. License texts and third-party notices are in
`source/packages/knowledge-engine/notices/` and in the pinned upstream archive.

## Reproduce the wrapper check

Use CPython 3.12 on Linux x86_64 and Node 22.22.0. The Python lock files
identify the exact public upstream source and dependency hashes. The
TypeScript wrapper requires Ajv 8.20.0. Install dependencies in the extracted
directory using the public registries.

```bash
sha256sum --strict -c SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install -r source/packages/knowledge-engine/requirements-build.lock
.venv/bin/python -m pip install --no-build-isolation -r source/packages/knowledge-engine/requirements.lock
npm install --prefix source/packages/product-context --ignore-scripts --no-audit --no-fund --save-exact ajv@8.20.0
CROW_PROOF_PYTHON="${PWD}/.venv/bin/python" node --experimental-transform-types reproduce/run-proof.ts
```

The check runs offline after dependencies are installed. It creates a temporary
one-note fixture, checks an exact literal match through the TypeScript launcher
and Python engine, requires zero model callbacks, and removes the fixture.
The launcher resolves its Python source relative to the extracted tree.
Node 22 reports a warning for its experimental TypeScript transformer.

## Technical contents

- `source/`: the Cubica Python adapter, TypeScript launcher, protocol schema,
  dependency locks and notices.
- `third-party/llm-wiki-v2-3333c714.tar.gz`: unchanged public upstream archive
  at revision `3333c71485bf271a89544090647a91abe25c70ca`; SHA-256
  `9990720fd1b995b533d51704b6f03fdfc1627182ac9ec51a2d5a1c6c37db74c6`.
- `reproduce/run-proof.ts`: temporary-fixture offline wrapper check.

`SHA256SUMS` lists every file in this release other than the checksum list
itself. No working corpus, production settings, keys, private build output or
installed dependency directory is included.
