# Contributing

Start with the [V11 setup guide](docs/SETUP_V11.md) and the
[harness architecture](docs/HARNESS_V11.md).

```bash
./infra/bootstrap_v10.sh
./infra/bootstrap.sh
.venv_v10/bin/python -m pytest tests/ -q
```

The second bootstrap vendors the legacy MCP runtime for the V7 and V9 tests.
Install FreeCAD 1.x to run the FreeCAD integration tests.

For a bug report, include the driver, reproduction steps, and whether you used
a dry run or a live model. Prefer an authored drawing or solid when adding a
test. Keep fixture downloads, credentials, and run outputs out of Git.
