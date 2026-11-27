# CADGenBench public input attribution

The v10 input installer downloads declared benchmark inputs from
[HuggingAI4Engineering/cadgenbench-data](https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-data)
at revision `f76f965585817c621d6ea0d150d745adf670e66e`.
The dataset's [README at that revision](https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-data/blob/f76f965585817c621d6ea0d150d745adf670e66e/README.md)
declares Open Data Commons Attribution License 1.0 (ODC-BY 1.0) and attributes
the CAD geometry to the Mecado research dataset.

`infra/cadgenbench_inputs_v10.json` preserves the source revision, declared
input order, byte sizes and official Git blob or LFS content hashes. The
downloaded input bytes remain unchanged in the ignored `data/bench/` directory.
This allowlist contains public task descriptions, drawings and starting STEP
files. It does not contain benchmark target geometry or scoring code. Benchmark
inputs are used for evaluation and are not a training corpus.
