from contextlib import closing
import os
from pathlib import Path
import sqlite3

from test_changes_api import API, client, decide, post, sample, wait
from test_s1_acceptance import git


def test_snapshot_tracks_checklist_and_rejects_unreviewed_content(sample):
    db, root, plan = sample
    with client(db) as c:
        draft = post(c, "/changes/preview", plan)
        url = API + f"/changes/{draft['id']}/checks/snapshot"
        assert c.get(url).status_code == 409
        task = wait(c, decide(c, draft, "attempts"), "produced")
        workspace = Path(task["workspace"])
        source = workspace / "src/app.py"
        original = source.read_bytes()
        try:
            first = c.get(url)
            assert first.status_code == 200, first.text
            initial = first.json()
            assert initial["candidate"] == task["candidate"] and initial["files"] == 1
            assert c.get(url).json() == initial
            config = API + f"/repositories/{plan['repository_id']}/checks"
            item = dict(id="manual", name="人工检查", requirement="输出 sample", kind="manual")
            assert c.put(config, json=dict(revision=0, items=[item])).status_code == 200
            updated = c.get(url).json()
            assert updated["snapshot"] != initial["snapshot"]
            assert updated["content"] == initial["content"] and updated["revision"] == 1

            # Deliberately hide a same-size edit from ordinary Git status.
            stamp = source.stat()
            git(workspace, "update-index", "--assume-unchanged", "src/app.py")
            source.write_bytes(original.replace(b"sample", b"broken"))
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            assert c.get(url).status_code == 409
            git(workspace, "update-index", "--no-assume-unchanged", "src/app.py")
            git(workspace, "add", "src/app.py")
            assert c.get(url).status_code == 409
            source.write_bytes(original)
            git(workspace, "add", "src/app.py")
            extra = workspace / "extra.txt"
            extra.write_text("test")
            assert c.get(url).status_code == 409
            extra.unlink()
            assert c.get(url).json() == updated
        finally:
            git(workspace, "update-index", "--no-assume-unchanged", "src/app.py")
            source.write_bytes(original)
            git(workspace, "add", "src/app.py")
            (workspace / "extra.txt").unlink(missing_ok=True)
            decide(c, task, "discard")


def test_pre_s3_backup_is_readable_and_only_created_once(tmp_path):
    db = tmp_path / "old.sqlite3"
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript("CREATE TABLE wb_repo(id TEXT PRIMARY KEY, root TEXT UNIQUE);"
                           "INSERT INTO wb_repo VALUES('old', 'fixture');")
    for _ in range(2):
        with client(db) as c:
            assert c.get(API + "/repositories/old/checks").json() == {"revision": 0, "items": []}
    backup, = tmp_path.glob("old.pre-s3-*.sqlite3")
    with closing(sqlite3.connect(backup)) as conn:
        assert conn.execute("SELECT root FROM wb_repo").fetchone() == ("fixture",)
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='wb_checklist'").fetchone()
