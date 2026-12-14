from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from threading import RLock
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from config import AppConfig
    from core.db.central import CentralDB
    from core.events import EventBus


class Decision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    INHERIT = "inherit"


class RoleConflict(Exception):
    pass


def default_roles() -> dict[str, dict[str, Decision]]:
    return {"user": {}, "root": {}, "disable": {}}


def validate_role_name(name: str) -> None:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Empty role name")


def parse_roles(raw: object) -> dict[str, dict[str, Decision]]:
    if not isinstance(raw, dict) or not default_roles().keys() <= raw.keys():
        raise ValueError("roles must include user, root and disable")
    result = {}
    for name, overrides in raw.items():
        validate_role_name(name)
        if not isinstance(overrides, dict):
            raise TypeError(f"Expected a mapping for roles.{name}")
        if any(not isinstance(key, str) or not key.strip() for key in overrides):
            raise ValueError(f"Invalid permission key for role {name!r}")
        result[name] = {key: Decision(value) for key, value in overrides.items()}
    return result


def serialize_roles(roles: dict[str, dict[str, Decision]]) -> dict[str, dict[str, str]]:
    return {
        role: {key: value.value for key, value in row.items()}
        for role, row in roles.items()
    }


@dataclass(frozen=True, slots=True)
class PermissionSpec:
    name: str
    label: str
    user: Decision = Decision.INHERIT

    def initial(self, role: str) -> Decision:
        if role == "user":
            return self.user
        if role == "root":
            return Decision.ALLOW
        if role == "disable":
            return Decision.DENY
        return Decision.INHERIT


@dataclass(frozen=True, slots=True)
class PermissionResult:
    allowed: bool
    allowed_by: tuple[str, ...]
    denied_by: tuple[str, ...]


_CORE = (
    PermissionSpec("account.login", "登录", Decision.ALLOW),
    PermissionSpec("account.quota.read", "查看个人余额", Decision.ALLOW),
    PermissionSpec("scheduler.state.read", "查看任务进度", Decision.ALLOW),
    PermissionSpec("scheduler.queue.reorder", "调整队列顺序", Decision.ALLOW),
    PermissionSpec("scheduler.phase.cancel", "取消阶段", Decision.ALLOW),
    PermissionSpec("scheduler.output.clear", "清除阶段输出", Decision.ALLOW),
    PermissionSpec("admin.panel.open", "打开全站管理"),
    PermissionSpec("admin.settings.read", "查看服务端配置"),
    PermissionSpec("admin.settings.write", "修改服务端配置"),
    PermissionSpec("admin.llm.read", "查看平台模型"),
    PermissionSpec("admin.llm.write", "修改平台模型"),
    PermissionSpec("admin.users.read", "查看用户"),
    PermissionSpec("admin.credits.adjust", "调整额度"),
    PermissionSpec("admin.ledger.read", "查看额度明细"),
    PermissionSpec("admin.roles.read", "查看角色权限"),
    PermissionSpec("admin.roles.write", "编辑角色权限"),
    PermissionSpec("admin.roles.assign", "分配角色"),
)


class PermissionService:
    def __init__(
        self,
        config: AppConfig | None = None,
        db: CentralDB | None = None,
        bus: EventBus | None = None,
    ):
        self.lock = RLock()
        self.config = config
        self.db = db
        self.bus = bus
        self.roles = config.roles if config else default_roles()
        if db is not None and (missing := db.assigned_roles() - self.roles.keys()):
            raise ValueError(f"Undefined roles: {sorted(missing)}")
        self._specs = {s.name: s for s in _CORE}
        self._owners: dict[str, tuple[PermissionSpec, ...]] = {}

        self.revision = 0

    def notify(self, user_id: str | None = None) -> None:
        with self.lock:
            self.revision += 1
            if self.bus is not None:
                self.bus.emit("access.updated", user_id=user_id)

    def register(self, owner: str, specs: tuple[PermissionSpec, ...]) -> None:
        if not specs:
            return
        with self.lock:
            namespace = owner.replace("-", "_")
            if owner in self._owners:
                raise ValueError(f"{owner}: permissions already registered")
            names = set(self._specs)
            for spec in specs:
                if (
                    namespace in {"admin", "account", "scheduler"}
                    or not isinstance(spec.name, str)
                    or spec.name.partition(".")[0] != namespace
                    or not spec.name.partition(".")[2]
                    or not isinstance(spec.user, Decision)
                    or spec.name in names
                ):
                    raise ValueError(
                        f"{owner}: invalid or duplicate permission {spec.name}"
                    )
                names.add(spec.name)
            self._owners[owner] = specs
            self._specs.update((spec.name, spec) for spec in specs)
            self.notify()

    def unregister(self, owner: str) -> None:
        with self.lock:
            if specs := self._owners.pop(owner, ()):
                for spec in specs:
                    del self._specs[spec.name]
                self.notify()

    def resolve(self, roles: frozenset[str], name: str) -> PermissionResult:
        allowed = []
        denied = []
        with self.lock:
            if spec := self._specs.get(name):
                for role in sorted(roles):
                    if role not in self.roles:
                        continue
                    decision = self.roles[role].get(name, spec.initial(role))
                    if decision == Decision.DENY:
                        denied.append(role)
                    elif decision == Decision.ALLOW:
                        allowed.append(role)
        return PermissionResult(
            bool(allowed) and not denied, tuple(allowed), tuple(denied)
        )

    def granted(self, roles: frozenset[str]) -> frozenset[str]:
        with self.lock:
            return frozenset(
                name for name in self._specs if self.resolve(roles, name).allowed
            )

    def can(self, user_id: str, name: str) -> bool:
        with self.lock:
            user = self.db.get_user(user_id) if self.db and user_id else None
            return (
                user is not None
                and self.resolve(frozenset(user["roles"]), name).allowed
            )

    def require(self, user_id: str, name: str) -> None:
        if not self.can(user_id, name):
            raise PermissionError(name)

    def explain(self, user: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            roles = frozenset(user["roles"])
            return {
                "user_id": user["id"],
                "roles": sorted(roles),
                "permissions": [
                    {
                        "name": name,
                        "label": self._specs[name].label,
                        **asdict(self.resolve(roles, name)),
                    }
                    for name in sorted(self._specs)
                ],
            }

    def matrix(self) -> dict[str, Any]:
        with self.lock:
            specs = [self._specs[n] for n in sorted(self._specs)]
            return {
                "permissions": [asdict(s) for s in specs],
                "roles": {
                    r: {s.name: cells.get(s.name, s.initial(r)) for s in specs}
                    for r, cells in self.roles.items()
                },
            }

    def update(
        self,
        before: dict[str, dict[str, Decision]],
        roles: dict[str, dict[str, Decision]],
    ) -> dict[str, Any]:
        with self.lock:
            if before != self.matrix()["roles"]:
                raise RoleConflict
            if before.keys() - roles.keys():
                raise ValueError("Missing role")
            updated = {}
            for role, cells in roles.items():
                validate_role_name(role)
                if cells.keys() != self._specs.keys():
                    raise ValueError("Incomplete permission matrix")
                overrides = self.roles.get(role, {}).copy()
                for name, value in cells.items():
                    value = Decision(value)
                    if value == before.get(role, {}).get(name):
                        continue
                    if value == self._specs[name].initial(role):
                        overrides.pop(name, None)
                    else:
                        overrides[name] = value
                updated[role] = overrides
            if self.config is not None:
                self.config.save_roles(updated)
            self.roles = updated
            self.notify()
            return self.matrix()
