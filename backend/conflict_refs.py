"""Read-only remote Git refs used to pin conflict-resolution inputs."""
import time

import conflict_recovery
import git_tree


_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"}


def remote_refs(workspace, *refs):
    for attempt in range(2):
        try:
            result = git_tree._run(
                workspace["path"],
                ["ls-remote", "--refs", workspace["base"]["git_url"], *refs],
                timeout=25,
                env=_GIT_ENV,
            )
            break
        except git_tree.GitError as exc:
            detail = str(exc)
            if attempt or not (
                getattr(exc, "timed_out", False)
                or conflict_recovery.transient(detail)
            ):
                raise
            time.sleep(1)
    return {
        name: oid
        for oid, name in (
            line.split("\t", 1) for line in git_tree._text(result).splitlines()
        )
    }


def current(workspace, ref):
    return remote_refs(workspace, ref).get(ref, "")
