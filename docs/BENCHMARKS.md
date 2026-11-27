# CADGenBench results

[CADGenBench](https://github.com/huggingface/cadgenbench) evaluates STEP solids
for two tasks. Generation starts from an engineering drawing. Editing starts
from a STEP model and a requested change. The score combines geometry, interface,
and topology checks after CAD validity.

| Public submission | Overall | Generation | Editing | CAD-valid outputs |
| --- | ---: | ---: | ---: | ---: |
| `nik6-harness-c-v3` | 0.6581 | 0.5941 | 0.7561 | 81 / 81 |
| `nik6-harness-v9-claude-opus-5-5-high-eff` | 0.7617 | 0.7680 | 0.7520 | 81 / 81 |
| `cad-ai-v11-all-81-complete-opus-5-5` | 0.8069 | 0.8354 | 0.7633 | 81 / 81 |
| `cad-ai-v11-4` | **0.8315** | **0.8633** | **0.7828** | **81 / 81** |

Source: [CADGenBench submission records](https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-submissions/blob/main/results.jsonl). Each of the rows shown is scored and carries the leaderboard's `unvalidated` status. The cohort has 49 generation tasks and 32 editing tasks.

The V3 entry selected per-task results from two earlier submissions. The V9
entry reran 34 tasks after two harness fixes. The V11 entries continued saved
checkpoints across source revisions. The V11.4 run notes describe a higher
budget and say drawing fidelity stayed unverified internally. The results
describe those historical submissions. A clean run using this checkout and its
strict saved verification path has no published score.

## Part gallery

The README gallery renders submitted STEP files for tasks **132** and **147**
(generation) and **205** (editing). See the [original score record](https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-submissions/blob/main/results.jsonl)
and [submitted V11.4 archive](https://huggingface.co/datasets/HuggingAI4Engineering/cadgenbench-submissions/resolve/main/submissions/nik6_cad-ai-v11-4_20261014-200204.zip).
CADGenBench task inputs are published by Hugging AI4Engineering. The underlying
CAD geometry is sourced from Mecado. [Input attribution](../third_party/cadgenbench-inputs-v10-NOTICE.md)

## Run the harness locally

Use the [V11 setup guide](SETUP_V11.md). The pinned input installer downloads
public benchmark inputs separately and verifies their hashes. The driver
uses only the declared task inputs. The harness policy excludes fixture
training, self-grading, and competitor outputs.
