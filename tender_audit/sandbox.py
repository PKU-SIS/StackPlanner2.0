"""Configured native sandbox provider, scoped to one case; graph is untouched."""

import threading
from pathlib import Path

from deerflow.config.paths import get_paths
from deerflow.sandbox.local.local_sandbox import LocalSandbox, PathMapping
from deerflow.sandbox.sandbox_provider import SandboxProvider


class CaseSandbox(LocalSandbox):
    def _resolve_path_with_mapping(self, path):
        result = super()._resolve_path_with_mapping(path)
        resolved = Path(result.path).resolve()
        if not any(
            resolved.is_relative_to(Path(m.local_path).resolve())
            for m in self.path_mappings
        ):
            raise PermissionError(
                "Only this case user-data and configured read-only skills are accessible"
            )
        return result

    def execute_command(self, command, env=None, timeout=None):
        raise PermissionError("Shell execution is disabled for tender audit")


class CaseSandboxProvider(SandboxProvider):
    uses_thread_data_mounts = True
    needs_upload_permission_adjustment = False

    def __init__(self):
        self.items = {}
        self.lock = threading.RLock()

    def acquire(self, thread_id=None, *, user_id=None):
        from deerflow.config import get_app_config
        from deerflow.runtime.user_context import get_effective_user_id

        assert thread_id, "A per-case thread is required"
        user_id = user_id or get_effective_user_id()
        identity = f"case:{user_id}:{thread_id}"
        with self.lock:
            if identity not in self.items:
                get_paths().ensure_thread_dirs(thread_id, user_id=user_id)
                mappings = [
                    PathMapping(
                        "/mnt/user-data",
                        str(
                            get_paths().sandbox_user_data_dir(
                                thread_id, user_id=user_id
                            )
                        ),
                    )
                ]
                skills = get_app_config().skills
                mappings.append(
                    PathMapping(
                        skills.container_path,
                        str(skills.get_skills_path()),
                        read_only=True,
                    )
                )
                self.items[identity] = CaseSandbox(identity, path_mappings=mappings)
        return identity

    def get(self, sandbox_id):
        return self.items.get(sandbox_id)

    def release(self, sandbox_id):
        pass

    def reset(self):
        self.items.clear()
