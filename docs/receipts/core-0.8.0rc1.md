# Core 0.8.0rc1 input (release candidate)

MCP 0.8.0rc1 consumes Scholialang commit
`d5610e3f1f6e695e62956e63f6a7f28b576facb1` (branch `release/v0.8.0rc1`). That commit is the
j04-accepted core candidate formerly labelled 0.7.3 (`efa41c0`), plus the
README-only merge of `80762b2` and a version relabel to **0.8.0rc1**; no
behavioural source change. Its validator/package version is **0.8.0rc1** and
its language grammar is **0.7.0**, with the legacy 0.6.2 profile and fixtures
preserved. This is an unpublished pre-release input; this receipt grants no
publication or activation authority (Gate 2 is pending).

The vendored artifacts were built once from a `git archive` of that commit
and are the exact files the A3 core suite and conformance runs installed:

| Artifact | SHA256 |
| --- | --- |
| `scholialang-0.8.0rc1-py3-none-any.whl` | `5b6a6ec4c3933983c7302759db4708b7690d52dc5404263085c3bab87bbf7a15` |
| `scholialang-0.8.0rc1.tar.gz` | `8a58307f50ce5916c1fcd535b0b0df39f41c32090d82a8ea8171ec9c36e21f9f` |

`vendor/core/RECEIPT.json` binds these files to the source commit, spec commit
`97ae5f9958202e1195d134aecbc0b27534798d12`, dependency closure and rollback commit. Its
`acceptance_receipt_sha256` is `null` until the A5 review accepts this input;
`predecessor_acceptance_receipt_sha256` keeps the 0.7.3 (j04) acceptance link.
Later rebuilds of the same version have different archive hashes and are not
the inputs used here. `scripts/verify_core_input.py` checks the retained
hashes, every Python module's wheel/sdist equality, and licenses.

## Offline installation

Create a private Python 3.11+ virtual environment. With pip and the project's
build requirements (`setuptools>=77`, `wheel`) available in that environment,
run from a checkout or unpacked source distribution:

```sh
python scripts/verify_core_input.py
python -m pip install --no-index --find-links vendor/core --require-hashes -r vendor/core/requirements.txt
python -m pip install --no-deps --no-build-isolation .
python -m pip check
```

For a prebuilt MCP wheel, replace `.` in the second install with its path.
The core dependency is pinned exactly to `scholialang==0.8.0rc1`; the
hash-checked install also prevents a different same-version artifact being
substituted.

## Vendoring and dependency closure

`scripts/vendor_scholialang.py <core-checkout> <accepted-commit>` refuses an
unaccepted commit, changed artifact hashes, and any source/wheel/sdist module
difference. It copies `atoms`, `parser`, `validator`, and `serializer`, changing
only package-relative imports. Each host's `UPSTREAM.json` records the source
and rewritten hashes. Run `bash scripts/sync_plugins.sh` afterward to propagate
the canonical copy and license files. Relative to 0.7.3 only `atoms.py` and
`validator.py` changed (version constant, comments, docstrings).

The standalone server prefers an installed engine only when its version string
matches `0.8.0rc1` exactly (pre-release suffix included) and all four source
hashes match the receipt; otherwise it uses the retained snapshot.

Core is dual licensed **MIT OR Apache-2.0**. PyYAML **6.0.3** (MIT) is the only
runtime dependency; its retained artifacts are unchanged from 0.7.3. No core
artifact was uploaded or fetched from a package index.

## Parity contract

`tests/test_core080rc1_artifact_contract.py` (renamed from the 0.7.3 test)
checks retained inputs, tamper rejection, installed module bytes and origins,
and the 204-case semantic corpus against the installed engine and each
isolated host snapshot. The corpus in `tests/fixtures/scholialang-spec/v0.7.0`
is re-vendored from spec `97ae5f9958202e1195d134aecbc0b27534798d12`; versus the accepted 0.7.3 corpus
only the `package_version` metadata field changed (cases and coverage
inventory are byte-identical).

## Rollback

Revert to MCP commit `c732479` to restore the 0.7.3 candidate receipt and its
retained artifacts (recoverable from Git history); the historical
[0.7.3 integrated acceptance](mcp-0.7.3-integrated-acceptance.md) is preserved
unchanged.
