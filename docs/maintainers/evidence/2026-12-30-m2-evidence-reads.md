# M2 evidence reads, 30 December 2026

The [offline probe](../../../benchmarks/interactions.py) read a twelve-page
chain and eight branches sharing a managed original. Both checks used the
Trusted preset. The probe verifies the returned paths before reporting a
sample. Search and Apply in this probe use ordinary unrestricted requests.

## Local comparison

Both checkouts used Git base `578e9a4c453cd55f5eac233d9812152d78150021`
with local edits. M1 contains the first milestone. M2 includes M1 and the
[evidence and review changes](../../superpowers/specs/2026-12-30-m2-evidence-and-review-records.md).
Each M2 human verification includes a supporting digest. The two evidence
responses each grew by 103 bytes because they include the verified Markdown.
The probe ran on macOS arm64 with CPython 3.13.5 and the locked dependencies.

Five pairs of fresh processes ran M1 then M2 on synthetic Smoke workspaces
with 50 documents. Times are medians in milliseconds. Each in-process
measurement used one repository scan. The separate startup process is excluded
from scan counts. The last column is a single M2 Large run with 5,000 documents.

| Operation | M1 Smoke | M2 Smoke | M2 Large |
| --- | ---: | ---: | ---: |
| Startup | 325.34 | 293.82 | 1,204.39 |
| Cold search | 21.83 | 22.90 | 3,080.48 |
| Warm search | 10.25 | 8.86 | 2,928.45 |
| One edit | 9.36 | 9.21 | 2,013.34 |
| Ten edits | 12.05 | 10.96 | 2,990.16 |
| After apply | 10.77 | 12.73 | 1,086.86 |
| Deep evidence | 35.99 | 35.65 | 1,122.90 |
| Branching evidence | 20.48 | 21.74 | 1,056.48 |

Machine load varied substantially while tests were running. In an earlier
five-run M2 Smoke series the deep and branching medians were 113.64 and
59.15 ms. Use the paired series to inspect the effect of this change. The
samples cannot establish a latency budget or update the
[reviewed capacity](../../performance-and-capacity.md#reviewed-envelope).
See the [original baseline](2026-12-30-interaction-baseline.md) for the
fixture sizes and cache procedure.

The [review scan test](../../../tests/test_transaction_passes.py) measures
a separate current-only Synthesis. Display reads live documents once for
draft and evidence checks together. Apply checks them again after lint to
catch expiry or lost originals before acceptance. The scan budget covers
repository scans only. Digest passes are counted separately.

## Reproduction

From the M2 checkout, use the same probe with each milestone's source tree.
Set the two paths to the corresponding checkout directories. Python must
import each package from the selected source directory. The JSON revision
reports the probe checkout's HEAD, so retain the source identity separately.

```bash
uv sync --locked
mkdir -p benchmark-results/m2
for sample in 1 2 3 4 5
do
  for stage in m1 m2
  do
    PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="../modernization-$stage/src" \
      .venv/bin/python -m benchmarks.interactions --profile smoke \
      > "benchmark-results/m2/paired-$stage-$sample.json"
  done
done
uv run --offline --locked python -m benchmarks.interactions --profile large \
  > benchmark-results/m2/large-1.json
uv run --offline --locked pytest tests/test_transaction_passes.py -q
```
