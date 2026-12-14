"""Run only against a reviewed checkout containing the S2 history filter."""
from pathlib import Path
import sys
import tempfile

from fastapi.testclient import TestClient


def check(checkout):
    sys.path.insert(0, str(checkout / "backend"))
    import main
    assert Path(main.__file__).resolve() == checkout / "backend/main.py"
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "history.sqlite3"
        app = main.create_app(db)
        with app.state.connect() as conn:
            conn.executemany("INSERT INTO project(id,name,flow) VALUES(?,?,?)",
                             [("a", "A", "{}"), ("b", "B", "{}")])
            data = [("a1", "a", "SUCCESS"), ("b1", "b", "SUCCESS"),
                    ("a2", "a", "FAILED"), ("a3", "a", "SUCCESS")]
            conn.executemany("INSERT INTO run(id,project,status,snapshot) VALUES(?,?,?,'{}')", data)
            before = list(map(tuple, conn.execute("SELECT * FROM run ORDER BY rowid")))
        for instance in [app, main.create_app(db)]:
            with TestClient(instance) as client:
                def ids(project, **params):
                    response = client.get(f"/api/projects/{project}/runs", params=params)
                    assert response.status_code == 200
                    rows = response.json()
                    assert all(set(row) == {"id", "created", "status"} for row in rows)
                    return [row["id"] for row in rows]

                assert ids("a") == ["a3", "a2", "a1"]
                assert ids("a", status="SUCCESS") == ["a3", "a1"]
                assert ids("b", status="SUCCESS") == ["b1"]
                assert ids("a", status="FAILED") == ["a2"]
                assert ids("a", status="success") == []
                assert ids("a", status="") == []
                assert ids("a", status="unknown") == []
                assert client.get("/api/projects/missing/runs?status=SUCCESS").status_code == 404
            with instance.state.connect() as conn:
                assert list(map(tuple, conn.execute("SELECT * FROM run ORDER BY rowid"))) == before
    print("PASS: project scope, exact status, ordering, old clients, missing project, reopen, unchanged rows")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
