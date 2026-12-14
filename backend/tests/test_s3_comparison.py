"""Repeat the S0 task categories in local S3, without a provider or user repository."""
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest

from test_changes_api import API, client, decide, manual_approval, post, wait
from test_s1_acceptance import make_repo, git


@pytest.mark.parametrize("case", ["policy", "elapsed", "review"])
def test_s0_paired_tasks(tmp_path, case, monkeypatch):
    root = tmp_path / "paired"
    make_repo(root)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    (root / "AGENTS.md").write_text("Configure the model.\n")
    (root / "history.js").write_text("exports.elapsed = ms => String(ms)\n")
    (root / "quote.js").write_text("exports.normal = s => s.replaceAll('.', '')\n")
    (root / "elapsed.test.js").write_text(
        "const {test}=require('node:test'), assert=require('node:assert/strict');\n"
        "const {elapsed}=require('./history');\n"
        "test('elapsed seconds',()=>{assert.equal(elapsed(1500),'1.50 s');"
        "assert.equal(elapsed(0),'0.00 s');assert.equal(elapsed(null),'')})\n")
    (root / "quote.test.js").write_text(
        "const {test}=require('node:test'), assert=require('node:assert/strict');\n"
        "const {normal}=require('./quote');\n"
        "test('decimal point',()=>assert.notEqual(normal('1.50'),normal('150')))\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "paired baseline")
    path, replacement = {
        "policy": ("AGENTS.md", "Keep secrets in the local key store.\n"),
        "elapsed": ("history.js", "exports.elapsed = ms => ms == null ? '' : (ms/1000).toFixed(2)+' s'\n"),
        "review": ("quote.js", "exports.normal = s => s.trim().replaceAll('.', '')\n"),
    }[case]
    with client(tmp_path / "paired.sqlite3") as c:
        repo = post(c, "/repositories", dict(path=str(root)))
        draft = post(c, "/changes/preview", dict(repository_id=repo["id"], goal=case, acceptance=case,
                     ops=[dict(kind="modify", path=path, content=replacement)]))
        task = wait(c, decide(c, draft, "attempts"), "produced")
        url = f"/changes/{task['id']}/checks"
        try:
            diff = c.get(API + f"/changes/{task['id']}/diff").json()["files"]
            assert len(diff) == 1 and replacement.strip() in diff[0]["patch"]
            if case == "policy":
                assert manual_approval(c, task)
                return
            test = "elapsed.test.js" if case == "elapsed" else "quote.test.js"
            item = dict(id=case, name=case, requirement=case, kind="test", argv=["node", "--test", test])
            assert c.put(API + f"/repositories/{repo['id']}/checks",
                         json=dict(revision=0, items=[item])).status_code == 200
            scope = post(c, url + "/preview", dict(check_id=case))
            request = dict(check_id=case, confirmation=scope["confirmation"],
                           request_id=str(uuid4()), confirmed=True)
            run = post(c, url + "/runs", request)
            assert post(c, url + "/runs", request)["id"] == run["id"]
            deadline = monotonic() + 90
            while monotonic() < deadline:
                result = c.get(API + url).json()
                if not result["running"]:
                    break
                sleep(.3)
            record, = result["history"]
            assert record["baseline"]["status"] == "failed", record
            assert record["candidate"]["status"] == ("passed" if case == "elapsed" else "failed"), record
            assert result["eligible"] == (case == "elapsed")
            if case == "review":
                assert "原有失败" in record["classification"], record
                decide(c, task, "accept", 409)
        finally:
            decide(c, task, "discard")
        assert (root / path).read_text() != replacement
