# NOTICE

`vendor_v10/build123d_mcp/` is sourced from build123d-mcp **v0.3.90** by Paul Fremantle,
https://github.com/pzfreo/build123d-mcp, licensed Apache 2.0 (see `LICENSE`).

Bootstrap copies the source at tag `v0.3.90`, then applies the following CAD AI
modifications through `scripts/patch_mcp_v10.py`, per Apache 2.0 section 4(b):

- `session.py`: mark the local deadline capability; when `exec_timeout=0`, skip
  the Unix execution alarm rather than arming a one-second alarm. Positive
  limits keep their upstream behavior.
- `session.py`: with execution deadlines disabled, in-namespace isolated
  read-only analysis uses its independent operation budget rather than a zero
  or negative remaining execution budget.
- `tools/recognizers/countersink.py`: replace the upstream heuristic and its
  obsolete limits with an attributed thin adapter to CAD AI's native reader in
  `src/cadai/v10/countersinks.py`. The `CADAI_NATIVE_COUNTERSINKS` marker identifies
  this delegation. The session compatibility function raises on unknown
  recognition; the tool retains the original count/records fields and reports
  status, unknowns and limits. Incomplete reports include an error so the
  existing `verify_spec` checker marks them UNVERIFIED, including zero counts.

Before modifying either file, the patch verifies both exact upstream SHA-256
digests, rejects symlinked package/source paths, and compiles both transformed
programs. The pinned original digests are:

- `session.py`: `34ab9e3dd57c5181692f0df2887b98df35f092d8b7a1b7d8cdb5354edfd6b3c6`
- `tools/recognizers/countersink.py`: `5cf880124c1ae217eda45962343387aa08cc02b522357c0ab047a0179a9fc691`

The patch checks that the originals still match after preflight, replaces each
file atomically and restores prior replacements if a later write fails.
AST checks, restricted builtins, geometry checks and import policy are retained.
The upstream LICENSE is included with the vendored package. No competitor
benchmark driver, submission or geometry is copied by this patch.

Vendored 2026-08-22 at v0.3.81; updated 2026-09-12 to v0.3.84.
The default bootstrap target changed 2026-10-01 to v0.3.90, matching the
installed `build123d-mcp==0.3.90` distribution and its runtime dependencies:

    git clone https://github.com/pzfreo/build123d-mcp.git
    git -C build123d-mcp checkout v0.3.90
    cp -R build123d-mcp/src/build123d_mcp vendor_v10/
