"""Waydroid Helper v2 extension management package."""

from waydroid_helper.extensions.manager import ExtensionManager
from waydroid_helper.extensions.models import (
    Catalog,
    Category,
    CompatibilityReport,
    ConflictInfo,
    Extension,
    ExtensionManagerState,
    HooksSpec,
    InstalledPackage,
    OperationKind,
    OperationPlan,
    OperationProgress,
    Release,
    SourceSpec,
    Variant,
)

__all__ = [
    "Catalog",
    "Category",
    "CompatibilityReport",
    "ConflictInfo",
    "Extension",
    "ExtensionManager",
    "ExtensionManagerState",
    "HooksSpec",
    "InstalledPackage",
    "OperationKind",
    "OperationPlan",
    "OperationProgress",
    "Release",
    "SourceSpec",
    "Variant",
]
