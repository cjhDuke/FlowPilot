import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from collaboration import SharedAccess
from main import create_app


INVITE = "test-invite-code-for-automated-tests"
SECRET = "test session secret with more than thirty-two chars"
PASSWORD = "test password for classroom 123"


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="flowpilot-collab-")
        db = Path(self.temp.name) / "flowpilot.sqlite3"
        self.client = TestClient(create_app(db, invite_code=INVITE, session_secret=SECRET))

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    @staticmethod
    def register(client, username, invite=INVITE):
        return client.post("/api/session", json={
            "mode": "register", "username": username,
            "password": PASSWORD, "invite_code": invite,
        })

    def test_accounts_share_one_workspace_and_expired_cookie_loses_access(self):
        self.assertEqual(self.client.get("/api/projects").status_code, 401)
        first = self.register(self.client, "同学甲")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIn("httponly", first.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", first.headers["set-cookie"].lower())

        project = self.client.post("/api/projects", json={"name": "小组评审"})
        self.assertEqual(project.status_code, 201, project.text)

        second = TestClient(self.client.app)
        try:
            joined = self.register(second, "同学乙")
            self.assertEqual(joined.status_code, 200, joined.text)
            self.assertEqual(second.get("/api/projects").json(), [project.json()])
        finally:
            second.close()

        self.assertEqual(self.client.delete("/api/session").status_code, 204)
        self.assertEqual(self.client.get("/api/projects").status_code, 401)

    def test_registration_invite_is_required(self):
        response = self.register(self.client, "StudentA", "incorrect-invite-code")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.client.get("/api/session").json()["authenticated"])

    def test_workflow_etag_prevents_overwriting_another_member(self):
        self.register(self.client, "StudentA")
        project = self.client.post("/api/projects", json={"name": "共同流程"}).json()
        path = f"/api/projects/{project['id']}/workflow"
        original = self.client.get(path)
        self.assertTrue(original.headers.get("etag"))
        workflow = {"version": 1, "nodes": [
            {"id": "read1", "tool": "read", "params": {"file_id": "sample"}, "x": 0, "y": 0},
        ], "edges": []}

        missing = self.client.put(path, json=workflow)
        self.assertEqual(missing.status_code, 428)

        saved = self.client.put(path, json=workflow, headers={"If-Match": original.headers["etag"]})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertTrue(saved.headers.get("etag"))

        stale = self.client.put(path, json=workflow, headers={"If-Match": original.headers["etag"]})
        self.assertEqual(stale.status_code, 412)

    def test_login_uses_saved_password_and_sessions_are_signed(self):
        self.register(self.client, "StudentA")
        other = TestClient(self.client.app)
        try:
            response = other.post("/api/session", json={
                "mode": "login", "username": "studenta", "password": "wrong-test-passphrase",
            })
            self.assertEqual(response.status_code, 401)
            response = other.post("/api/session", json={
                "mode": "login", "username": "studenta", "password": PASSWORD,
            })
            self.assertEqual(response.status_code, 200)
            self.assertEqual(other.get("/api/session").json()["username"], "StudentA")
            token = other.cookies.get("flowpilot_session")
            self.assertIsNotNone(SharedAccess(INVITE, SECRET).username(token))
            tampered = token[:-1] + ("x" if token[-1] != "x" else "y")
            self.assertIsNone(SharedAccess(INVITE, SECRET).username(tampered))
            unauthenticated = TestClient(self.client.app)
            try:
                response = unauthenticated.get("/api/projects", headers={"Cookie": "flowpilot_session=" + tampered})
                self.assertEqual(response.status_code, 401)
            finally:
                unauthenticated.close()
        finally:
            other.close()

    def test_local_mode_stays_open_without_collaboration_settings(self):
        local = TestClient(create_app(Path(self.temp.name) / "local.sqlite3"))
        try:
            session = local.get("/api/session").json()
            self.assertFalse(session["required"])
            self.assertEqual(local.get("/api/tools").status_code, 200)
        finally:
            local.close()


if __name__ == "__main__":
    unittest.main()

