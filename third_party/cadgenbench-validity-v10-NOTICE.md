# CADGenBench public validity helpers

Copyright 2026 Hugging Face. Apache License 2.0; the original LICENSE and source
copyright headers are retained in the installed package.

Source: https://github.com/huggingface/cadgenbench
Revision: 8ae143221935ecece1d3d4b5141f3afa4e915988, matching the leaderboard
Space Dockerfile's default CADGENBENCH_SHA when checked on 2026-10-02.

The public self-check entry point comes from
HuggingAI4Engineering/cadgenbench-data at the immutable revision and checksum
recorded in infra/cadgenbench_validity_v10.json. That dataset declares ODC-BY 1.0:
https://opendatacommons.org/licenses/by/1-0/
Dataset attribution: HuggingAI4Engineering,
https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-data

Only the public validity engine, its necessary geometry helpers and the self-check
entry point are installed. No benchmark data, private ground truth, baseline
generator, similarity scorer, interface scorer or topology scorer is installed.
The sources are unmodified. V10 invokes the self-check outside model generation,
with mesh timeouts disabled and the upstream deterministic file/triangle ceilings.
This is a local CAD-validity check; it does not establish the official CAD Score
or equivalence with server runtime limits, kernel versions or future deployments.
