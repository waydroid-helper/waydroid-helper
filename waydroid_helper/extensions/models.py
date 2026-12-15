"""Typed data models for the Waydroid Helper v2 extension system."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from enum import Enum, IntEnum
from typing import Any

from waydroid_helper.extensions.settings import EnumSetting, minimum_version, parse_settings


class ExtensionManagerState(IntEnum):
    UNINITIALIZED = 0
    LOADING = 1
    READY = 2
    ERROR = 3


class OperationKind(str, Enum):
    INSTALL = "install"
    UPGRADE = "upgrade"
    DOWNGRADE = "downgrade"
    REINSTALL = "reinstall"
    SWITCH_VARIANT = "switch_variant"
    UNINSTALL = "uninstall"


HOOK_PHASES = (
    "pre_install",
    "post_install",
    "pre_upgrade",
    "post_upgrade",
    "pre_remove",
    "post_remove",
)


@dataclass(frozen=True)
class Category:
    id: str
    name: str
    description: str = ""
    icon: str = "addon-symbolic"
    order: int = 999

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Category:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description") or ""),
            icon=str(data.get("icon") or "addon-symbolic"),
            order=int(data.get("order", 999)),
        )


@dataclass(frozen=True)
class Variant:
    id: str
    name: str
    description: str = ""
    recommended: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Variant:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            description=str(data.get("description") or ""),
            recommended=bool(data.get("recommended", False)),
        )


@dataclass(frozen=True)
class SourceSpec:
    filename: str
    url: str
    sha256: str | None = None
    md5: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceSpec:
        return cls(
            filename=str(data["filename"]),
            url=str(data["url"]),
            sha256=str(data["sha256"]) if data.get("sha256") else None,
            md5=str(data["md5"]) if data.get("md5") else None,
        )


@dataclass(frozen=True)
class SystemdUserHooks:
    link: tuple[str, ...] = ()
    enable: tuple[str, ...] = ()

    @property
    def paths(self) -> tuple[str, ...]:
        return self.link + self.enable

    @classmethod
    def from_dict(cls, raw: Any) -> SystemdUserHooks:
        if not isinstance(raw, dict) or raw.keys() - {"link", "enable"}:
            raise ValueError("systemd_user expects link and enable lists")
        units = []
        for action in ("link", "enable"):
            paths = raw.get(action, [])
            if not isinstance(paths, list) or not all(
                isinstance(path, str) and re.fullmatch(r"host/[A-Za-z0-9_.-]+\.(service|socket)", path)
                for path in paths
            ):
                raise ValueError(f"systemd_user.{action} expects paths to service or socket units under host/")
            units.append(tuple(paths))
        hooks = cls(*units)
        if len(hooks.paths) != len(set(hooks.paths)):
            raise ValueError("systemd_user unit paths must be unique")
        return hooks


@dataclass(frozen=True)
class HooksSpec:
    props: dict[str, str] = field(default_factory=dict)
    pre_install: list[dict[str, Any]] = field(default_factory=list)
    post_install: list[dict[str, Any]] = field(default_factory=list)
    pre_upgrade: list[dict[str, Any]] = field(default_factory=list)
    post_upgrade: list[dict[str, Any]] = field(default_factory=list)
    pre_remove: list[dict[str, Any]] = field(default_factory=list)
    post_remove: list[dict[str, Any]] = field(default_factory=list)
    notices: dict[str, str] = field(default_factory=dict)
    seccomp_allow: tuple[str, ...] = ()
    systemd_user: SystemdUserHooks = field(default_factory=SystemdUserHooks)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> HooksSpec:
        raw = data or {}
        syscalls = raw.get("seccomp_allow", [])
        if not isinstance(syscalls, list) or not all(isinstance(name, str) for name in syscalls):
            raise ValueError("seccomp_allow expects a list of syscall names")
        return cls(
            props={str(k): str(v) for k, v in (raw.get("props") or {}).items()},
            pre_install=list(raw.get("pre_install") or []),
            post_install=list(raw.get("post_install") or []),
            pre_upgrade=list(raw.get("pre_upgrade") or []),
            post_upgrade=list(raw.get("post_upgrade") or []),
            pre_remove=list(raw.get("pre_remove") or []),
            post_remove=list(raw.get("post_remove") or []),
            notices={str(k): str(v) for k, v in (raw.get("notices") or {}).items()},
            seccomp_allow=tuple(syscalls),
            systemd_user=SystemdUserHooks.from_dict(raw.get("systemd_user", {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "props": dict(self.props),
            "pre_install": list(self.pre_install),
            "post_install": list(self.post_install),
            "pre_upgrade": list(self.pre_upgrade),
            "post_upgrade": list(self.post_upgrade),
            "pre_remove": list(self.pre_remove),
            "post_remove": list(self.post_remove),
            "notices": dict(self.notices),
            "seccomp_allow": list(self.seccomp_allow),
            "systemd_user": {
                "link": list(self.systemd_user.link),
                "enable": list(self.systemd_user.enable),
            },
        }

    def phase_steps(self, phase: str) -> list[dict[str, Any]]:
        return list(getattr(self, phase, []))

    def active_phases(self) -> list[str]:
        return [phase for phase in HOOK_PHASES if self.phase_steps(phase)]


@dataclass(frozen=True)
class Release:
    id: str
    package_name: str
    version: str
    variant: str | None
    path: str
    description: str = ""
    android_versions: tuple[str, ...] = ()
    arch: tuple[str, ...] = ()
    created_at: int = 0
    files: tuple[str, ...] = ()
    sources: dict[str, list[SourceSpec]] = field(default_factory=dict)
    hooks: HooksSpec = field(default_factory=HooksSpec)
    release_notes: str = ""
    min_helper: str = ""
    settings: tuple[EnumSetting, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Release:
        sources_map: dict[str, list[SourceSpec]] = {}
        for arch_key, items in (data.get("sources") or {}).items():
            sources_map[str(arch_key)] = [SourceSpec.from_dict(item) for item in items]

        minimum = minimum_version(data)
        hooks = HooksSpec.from_dict(data.get("hooks"))
        return cls(
            id=str(data["id"]),
            package_name=str(data.get("package_name") or data["id"]),
            version=str(data["version"]),
            variant=str(data["variant"]) if data.get("variant") else None,
            path=str(data["path"]),
            description=str(data.get("description") or ""),
            android_versions=tuple(str(v) for v in (data.get("android_versions") or [])),
            arch=tuple(str(a) for a in (data.get("arch") or [])),
            created_at=int(data.get("created_at") or 0),
            files=tuple(str(f) for f in (data.get("files") or [])),
            sources=sources_map,
            hooks=hooks,
            min_helper=minimum,
            settings=parse_settings(data, minimum, hooks.props),
            release_notes=str(data.get("release_notes") or ""),
        )

    def sources_for_arch(self, host_arch: str) -> list[SourceSpec]:
        if host_arch in self.sources:
            return list(self.sources[host_arch])
        return list(self.sources.get("any", []))

    @property
    def safe_cache_key(self) -> str:
        return self.id.replace("/", "--")


@dataclass(frozen=True)
class Extension:
    id: str
    name: str
    category: str
    summary: str = ""
    description: str = ""
    homepage: str = ""
    tags: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    legacy_names: tuple[str, ...] = ()
    legacy_variant_map: dict[str, str] = field(default_factory=dict)
    variants: tuple[Variant, ...] = ()
    releases: tuple[Release, ...] = ()
    gpu_driver: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Extension:
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            category=str(data["category"]),
            summary=str(data.get("summary") or ""),
            description=str(data.get("description") or data.get("summary") or ""),
            homepage=str(data.get("homepage") or ""),
            gpu_driver=str(data.get("gpu_driver") or ""),
            tags=tuple(str(t) for t in (data.get("tags") or [])),
            provides=tuple(str(p) for p in (data.get("provides") or [])),
            conflicts=tuple(str(c) for c in (data.get("conflicts") or [])),
            legacy_names=tuple(str(n) for n in (data.get("legacy_names") or [])),
            legacy_variant_map={
                str(k): str(v) for k, v in (data.get("legacy_variant_map") or {}).items()
            },
            variants=tuple(Variant.from_dict(v) for v in (data.get("variants") or [])),
            releases=tuple(Release.from_dict(r) for r in (data.get("releases") or [])),
        )

    @property
    def has_variants(self) -> bool:
        return len(self.variants) > 0

    def get_variant(self, variant_id: str | None) -> Variant | None:
        if variant_id is None:
            return None
        for variant in self.variants:
            if variant.id == variant_id:
                return variant
        return None

    def get_release(self, release_id: str) -> Release | None:
        for release in self.releases:
            if release.id == release_id:
                return release
        return None

    def releases_for_variant(self, variant_id: str | None = None) -> list[Release]:
        if variant_id is None:
            return list(self.releases)
        return [r for r in self.releases if r.variant == variant_id]

    def match_query(self, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            return True
        haystack = " ".join(
            [
                self.id,
                self.name,
                self.summary,
                self.description,
                self.category,
                *self.tags,
                *self.provides,
                *(v.name for v in self.variants),
                *(v.description for v in self.variants),
            ]
        ).lower()
        return all(term in haystack for term in q.split())


@dataclass
class Catalog:
    schema_version: int
    generated_at: str
    categories: list[Category]
    extensions: list[Extension]

    def __post_init__(self) -> None:
        self._categories_by_id: dict[str, Category] = {c.id: c for c in self.categories}
        self._extensions_by_id: dict[str, Extension] = {e.id: e for e in self.extensions}
        self._legacy_lookup: dict[str, tuple[Extension, str | None]] = {}
        for ext in self.extensions:
            for legacy_name, variant_id in ext.legacy_variant_map.items():
                self._legacy_lookup[legacy_name] = (ext, variant_id)
            for legacy_name in ext.legacy_names:
                self._legacy_lookup.setdefault(legacy_name, (ext, None))

    @classmethod
    def empty(cls) -> Catalog:
        return cls(schema_version=2, generated_at="", categories=[], extensions=[])

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Catalog:
        schema_version = int(data.get("schema_version") or 0)
        if schema_version != 2:
            raise ValueError(f"Unsupported extension catalog schema_version: {schema_version}")
        categories = sorted(
            (Category.from_dict(c) for c in (data.get("categories") or [])),
            key=lambda c: (c.order, c.id),
        )
        extensions = [Extension.from_dict(e) for e in (data.get("extensions") or [])]
        return cls(
            schema_version=schema_version,
            generated_at=str(data.get("generated_at") or ""),
            categories=categories,
            extensions=extensions,
        )

    def get_category(self, category_id: str) -> Category | None:
        return self._categories_by_id.get(category_id)

    def get_extension(self, extension_id: str) -> Extension | None:
        return self._extensions_by_id.get(extension_id)

    def resolve_legacy_name(self, legacy_name: str) -> tuple[Extension, str | None] | None:
        return self._legacy_lookup.get(legacy_name)

    def with_release_hooks(
        self, extension_id: str, release_id: str, hooks: HooksSpec
    ) -> Catalog:
        updated_extensions: list[Extension] = []
        changed = False
        for ext in self.extensions:
            if ext.id != extension_id:
                updated_extensions.append(ext)
                continue
            ext_changed = False
            updated_releases: list[Release] = []
            for rel in ext.releases:
                if rel.id == release_id and rel.hooks != hooks:
                    settings = rel.settings
                    if any(hooks.props.get(item.property) not in item.choices for item in settings):
                        settings = ()
                    updated_releases.append(replace(rel, hooks=hooks, settings=settings))
                    ext_changed = True
                else:
                    updated_releases.append(rel)
            if ext_changed:
                changed = True
                updated_extensions.append(replace(ext, releases=tuple(updated_releases)))
            else:
                updated_extensions.append(ext)
        if not changed:
            return self
        return Catalog(
            schema_version=self.schema_version,
            generated_at=self.generated_at,
            categories=list(self.categories),
            extensions=updated_extensions,
        )


@dataclass
class InstalledPackage:
    extension_id: str
    release_id: str
    version: str
    variant: str | None
    package_name: str
    installed_files: list[str] = field(default_factory=list)
    props: list[str] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    hooks: HooksSpec = field(default_factory=HooksSpec)
    installed_at: int = field(default_factory=lambda: int(time.time()))
    legacy_dir_name: str | None = None
    gpu_driver: str = ""
    min_helper: str = ""
    settings: tuple[EnumSetting, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "extension_id": self.extension_id,
            "release_id": self.release_id,
            "version": self.version,
            "variant": self.variant,
            "package_name": self.package_name,
            "installed_files": list(self.installed_files),
            "props": list(self.props),
            "provides": list(self.provides),
            "conflicts": list(self.conflicts),
            "hooks": self.hooks.to_dict(),
            "installed_at": self.installed_at,
            "legacy_dir_name": self.legacy_dir_name,
            "gpu_driver": self.gpu_driver,
            **({"min_helper": self.min_helper} if self.min_helper else {}),
            **({"settings": [item.to_dict() for item in self.settings]} if self.settings else {}),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InstalledPackage:
        minimum = minimum_version(data)
        hooks = HooksSpec.from_dict(data.get("hooks"))
        return cls(
            extension_id=str(data["extension_id"]),
            release_id=str(data["release_id"]),
            version=str(data["version"]),
            variant=str(data["variant"]) if data.get("variant") else None,
            package_name=str(data.get("package_name") or data["extension_id"]),
            installed_files=[str(f) for f in (data.get("installed_files") or [])],
            props=[str(p) for p in (data.get("props") or [])],
            provides=[str(p) for p in (data.get("provides") or [])],
            conflicts=[str(c) for c in (data.get("conflicts") or [])],
            hooks=hooks,
            min_helper=minimum,
            settings=parse_settings(data, minimum, hooks.props),
            installed_at=int(data.get("installed_at") or 0),
            gpu_driver=str(data.get("gpu_driver") or ""),
            legacy_dir_name=str(data["legacy_dir_name"]) if data.get("legacy_dir_name") else None,
        )

    @classmethod
    def from_legacy_desc(
        cls,
        desc: dict[str, Any],
        legacy_dir_name: str,
        catalog: Catalog,
        legacy_hooks_raw: dict[str, Any] | None = None,
    ) -> InstalledPackage:
        legacy_name = str(desc.get("name") or legacy_dir_name)
        version = str(desc.get("version") or "unknown")
        resolved = catalog.resolve_legacy_name(legacy_name)

        if resolved is not None:
            ext, variant_id = resolved
            extension_id = ext.id
            release_id = f"{variant_id}/{version}" if variant_id else version
            provides = list(ext.provides)
            conflicts = list(ext.conflicts)
        else:
            extension_id = legacy_name.lower()
            variant_id = None
            release_id = version
            provides = [
                tok
                for raw in (desc.get("provides") or [])
                for tok in str(raw).split()
                if tok
            ]
            conflicts = [
                tok
                for raw in (desc.get("conflicts") or [])
                for tok in str(raw).split()
                if tok
            ]

        # Normalize legacy typo arm_translaton -> arm_translation for conflict matching.
        provides = ["arm_translation" if p == "arm_translaton" else p for p in provides]
        conflicts = ["arm_translation" if c == "arm_translaton" else c for c in conflicts]

        hooks = HooksSpec.from_dict(legacy_hooks_raw)
        return cls(
            extension_id=extension_id,
            release_id=release_id,
            version=version,
            variant=variant_id,
            package_name=legacy_name,
            installed_files=[str(f) for f in (desc.get("installed_files") or [])],
            props=[str(p) for p in (desc.get("props") or [])],
            provides=provides,
            conflicts=conflicts,
            hooks=hooks,
            installed_at=0,
            legacy_dir_name=legacy_dir_name,
        )


@dataclass(frozen=True)
class CompatibilityReport:
    arch_compatible: bool
    android_compatible: bool
    supported_archs: tuple[str, ...] = ()
    current_arch: str = ""
    supported_android_versions: tuple[str, ...] = ()
    current_android_version: str = ""
    messages: tuple[str, ...] = ()
    helper_error: str = ""

    @property
    def is_compatible(self) -> bool:
        return self.arch_compatible and self.android_compatible and not self.helper_error


@dataclass(frozen=True)
class ConflictInfo:
    extension_id: str
    display_name: str
    installed_version: str
    installed_variant: str | None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class OperationPlan:
    kind: OperationKind
    extension: Extension
    target_release: Release | None
    existing_installed: InstalledPackage | None
    conflicts_to_remove: tuple[ConflictInfo, ...]
    compatibility: CompatibilityReport | None
    notices: tuple[str, ...] = ()


@dataclass(frozen=True)
class OperationProgress:
    extension_id: str
    release_id: str
    stage: str
    message: str
    fraction: float = 0.0
