"""Versioned, repository-scoped checklist configuration."""
import json
import change_files
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator


SCHEMA = """
CREATE TABLE IF NOT EXISTS wb_checklist(
 repo_id TEXT NOT NULL REFERENCES wb_repo(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL CHECK(revision > 0),
 items TEXT NOT NULL,
 PRIMARY KEY(repo_id, revision)
);
"""


class ChecklistItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: StrictStr = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: StrictStr = Field(min_length=1, max_length=100)
    requirement: StrictStr = Field(min_length=1, max_length=500)
    kind: Literal["test", "build", "manual"]
    required: StrictBool = True
    argv: list[StrictStr] = Field(default_factory=list, max_length=256)
    cwd: StrictStr = Field(default='.', max_length=512)
    timeout: StrictInt = 60

    @model_validator(mode="after")
    def valid_item(self):
        if not self.name.strip() or not self.requirement.strip():
            raise ValueError("name 和 requirement 不能为空白")
        if self.kind == "manual":
            if self.argv:
                raise ValueError("manual 的 argv 必须为空")
        elif (not self.argv or not self.argv[0].strip() or sum(map(len, self.argv)) > 30000
              or any(not arg or "\x00" in arg for arg in self.argv)):
            raise ValueError("test/build 的 argv 必须包含有效程序参数")
        if not 1 <= self.timeout <= 600:
            raise ValueError("timeout 必须为 1 到 600 秒")
        if self.cwd != ".":
            change_files._path(self.cwd)
        return self


class Checklist(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: StrictInt
    items: list[ChecklistItem] = Field(max_length=20)

    @model_validator(mode="after")
    def valid_revision_and_ids(self):
        if self.revision < 0:
            raise ValueError("revision 不能小于 0")
        ids = [item.id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("清单 id 不能重复")
        return self


def load(conn, repo_id):
    row = conn.execute(
        "SELECT items FROM wb_checklist WHERE repo_id=? ORDER BY revision DESC LIMIT 1", (repo_id,)
    ).fetchone()
    return json.loads(row[0]) if row else {"revision": 0, "items": []}


def register(router, connect):
    with connect() as conn:
        conn.executescript(SCHEMA)

    @router.get("/repositories/{repo_id}/checks")
    def get_checks(repo_id: str):
        with connect() as conn:
            if not conn.execute("SELECT 1 FROM wb_repo WHERE id=?", (repo_id,)).fetchone():
                raise HTTPException(404, "仓库未绑定")
            return load(conn, repo_id)

    @router.put("/repositories/{repo_id}/checks")
    def put_checks(repo_id: str, body: Checklist):
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM wb_repo WHERE id=?", (repo_id,)).fetchone():
                raise HTTPException(404, "仓库未绑定")
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='wb_change'").fetchone() and conn.execute(
                    "SELECT 1 FROM wb_change WHERE repository_id=? AND status='delivering'", (repo_id,)).fetchone():
                raise HTTPException(409, "正在交付，请稍后更新清单。")
            current = load(conn, repo_id)
            if body.revision != current["revision"]:
                raise HTTPException(409, "清单版本已变化，请重新读取")
            result = {"revision": current["revision"] + 1,
                      "items": [item.model_dump() for item in body.items]}
            conn.execute("INSERT INTO wb_checklist(repo_id,revision,items) VALUES(?,?,?)",
                         (repo_id, result["revision"], json.dumps(result, ensure_ascii=False)))
            return result
