# V11 setup

V11 shares the pinned V10 CAD runtime. Install it with `./infra/bootstrap_v10.sh`.
Python 3.12, Git, and [uv](https://docs.astral.sh/uv/) are required. See
[the runtime setup](SETUP_V10.md) for dependency details. FreeCAD 1.x is needed
for the optional FreeCAD recipe path and its tests.

## Try an engineering drawing

```bash
.venv_v10/bin/python scripts/run_v11_openai.py \
  --input-png examples/bore-block.png --dry-run
```

The dry run launches the tool server, converts tool schemas, and probes a tool
without calling a model. Use a new output directory for each real run. For
example, with `OPENAI_API_KEY` in your environment and access to your chosen
model:

```bash
.venv_v10/bin/python scripts/run_v11_openai.py \
  --model YOUR_MODEL_ID --input-png /path/to/drawing.png --out results/my-drawing
```

Use `scripts/run_v11_anthropic.py` and `ANTHROPIC_API_KEY` for Anthropic.
Real runs incur provider charges. Use trusted inputs and run in an isolated
environment when evaluating unfamiliar drawings or generated CAD code.

Use `--bench /path/to/tasks --fixture TASK_ID` for a task folder containing
`description.yaml` and its declared drawing or starting STEP files. The
[scripted tests](../tests/test_v11_native_api_e2e.py) contain a self-contained
example of both generation and editing inputs.

## CADGenBench

Install the separately distributed benchmark inputs with
`scripts/install_inputs_v11.py`. For a no-call board check:

```bash
.venv_v10/bin/python scripts/board_run_v11.py \
  --tag v11_preflight --dry-run --provider anthropic
```

The Mac-specific `scripts/overnight_v11.py --check` also checks host power,
pinned inputs, native runtime, provider SDK construction, and tool schemas.
The shared driver and board runner target macOS and Linux.

The strict V11 packager requires saved geometry and matching source, runtime,
and provider evidence for every task. Local checks exercise the implementation.
The benchmark computes the CAD Score separately.
