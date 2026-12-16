# Release-owned inputs

Each file records the installed package version, its Git commit, both complete directory trees and SHA-256 digests of the pending files. Each snapshot uses the producer's own deterministic change builders, with no model or network call. Run the following in a fresh clone with a synced virtual environment to reproduce in isolation. Keep existing fixtures immutable.

```sh
D=.superpowers/sdd/2026-12-16-okf-v0.3-alignment
mkdir -p tests/fixtures/okf
for rev in v0.4.0 v0.5.0 8bbe480; do
  folder="$D/build-$rev"
  mkdir -p "$folder"
  git archive "$rev" | tar -xf - -C "$folder"
  test -d "$folder/pkg/bundlewalker" || uv pip install --no-deps --target "$folder/pkg" "$folder"
  PYTHONPATH="$folder/pkg:$folder" .venv/bin/python -P - "$rev" "$(git rev-parse "$rev^{commit}")" <<'PY_CAPTURE'
import sys,json,hashlib,tempfile,uuid
from pathlib import Path
from unittest.mock import patch
from bundlewalker import __version__
try:
    from bundlewalker.domain import ReviewKind
except ImportError:
    from bundlewalker.transactions import ReviewKind
from bundlewalker.transactions import prepare_transaction
from tests.test_changes import _ingest_context, _valid_ingest, _draft, NOW
rev,commit=sys.argv[1:]
print(rev, __version__)
assert __version__=={'v0.4.0':'0.4.0','v0.5.0':'0.5.0','8bbe480':'0.6.0'}[rev]
with tempfile.TemporaryDirectory() as tmp:
    ws,source,ctx=_ingest_context(Path(tmp))
    def capture():
        return {p.relative_to(ws.root).as_posix():p.read_text() if p.is_file() else None for p in sorted(ws.root.rglob('*'))}
    data={'version':__version__,'commit':commit,'clean':capture()}
    with patch.object(uuid,'uuid4',return_value=uuid.UUID(int=42)):
        prepare_transaction(ws,_valid_ingest(source,_draft()),ctx,source,NOW,kind=ReviewKind.INGESTION)
    data['pending']=capture()
    data['sha256']={k:hashlib.sha256(v.encode()).hexdigest() for k,v in data['pending'].items() if v is not None}
    out=json.dumps(data,indent=2,ensure_ascii=False)
    assert tmp not in out
    Path(f'tests/fixtures/okf/{__version__}.json').write_text(out+'\n')
PY_CAPTURE
done
```

## Numbered 0.6.0 Syntheses

After building the 0.6.0 environment above, apply its original ingestion and capture its
numbered synthesis reviews with and without an explanatory footnote. These additional
snapshots test historical apply and equivalent refresh against the same 0.3 declaration.

```sh
D=.superpowers/sdd/2026-12-16-okf-v0.3-alignment
folder="$D/build-8bbe480"
PYTHONPATH="$folder/pkg:$folder" .venv/bin/python -P - <<'PY_CAPTURE'
import sys,json,hashlib,tempfile,uuid
from datetime import datetime,UTC
from pathlib import Path
from unittest.mock import patch
import bundlewalker
from bundlewalker.domain import Citation,CitedAnswer
from bundlewalker.transactions import apply_pending_review,get_pending_review
from bundlewalker.workflows.ask import AnsweredQuestion,prepare_synthesis
from bundlewalker.workspace import discover_workspace
assert bundlewalker.__version__=="0.6.0" and 'build-8bbe480/pkg' in bundlewalker.__file__
base=Path("tests/fixtures/okf")
data=json.loads((base/"0.6.0.json").read_bytes())
for name,body in [("synthesis","Claim [1]."),("aside","Claim [1]. More[^aside].\n\n[^aside]: Additional narrative.")]:
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        for path, value in data["pending"].items():
            if value is None: (root/path).mkdir()
            else: (root/path).write_bytes(value.encode())
        ws=discover_workspace(root)
        apply_pending_review(ws,get_pending_review(ws).review_id)
        answer=CitedAnswer(title="Query",body=body,citations=[Citation(concept_id="topics/agents",number=1)])
        with patch.object(uuid,'uuid4',return_value=uuid.UUID(int=43)):
            tx=prepare_synthesis(ws,AnsweredQuestion(answer,frozenset({"topics/agents"})),occurred_at=datetime(2026,12,16,tzinfo=UTC))
        pending={p.relative_to(root).as_posix():p.read_bytes().decode() if p.is_file() else None for p in sorted(root.rglob('*'))}
        out=json.dumps({"commit":data["commit"],"answer":body,"pending":pending,"sha256":{k:hashlib.sha256(v.encode()).hexdigest() for k,v in pending.items() if v is not None}},indent=2,ensure_ascii=False)
        assert tmp not in out
        print(name,len(out))
        target=base/f"0.6.0-{name}.json"
        assert not target.exists() or target.read_text()==out+'\n'
        target.write_text(out+'\n')
PY_CAPTURE
```
