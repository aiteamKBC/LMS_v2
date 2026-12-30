"""The Progress Review template file: the default v1 file and the version chosen by KBC_PROGRESS_REVIEW_TEMPLATE_VERSION."""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger('progress_reviews_api.pptx_generator')


# This module sits two packages below progress_reviews_api/, where the templates are.
TEMPLATE_DIR = Path(__file__).parents[2] / "templates"
DEFAULT_TEMPLATE_VERSION = "v1"
DEFAULT_TEMPLATE_PATH = TEMPLATE_DIR / "kbc_progress_review_template.pptx"


def resolve_template_path() -> Path:
    """The template file to render from, driven by
    KBC_PROGRESS_REVIEW_TEMPLATE_VERSION so a design refresh means dropping in
    `kbc_progress_review_template_<version>.pptx` and setting the env var —
    never touching this module's slide-population logic (see the class
    docstring's shape-index provenance, which is tied to the current, v1,
    template file specifically).
    """
    version = os.environ.get("KBC_PROGRESS_REVIEW_TEMPLATE_VERSION", DEFAULT_TEMPLATE_VERSION)
    if version == DEFAULT_TEMPLATE_VERSION:
        return DEFAULT_TEMPLATE_PATH
    versioned_path = TEMPLATE_DIR / f"kbc_progress_review_template_{version}.pptx"
    if versioned_path.exists():
        return versioned_path
    logger.warning(
        "KBC_PROGRESS_REVIEW_TEMPLATE_VERSION=%s has no template file (%s); falling back to %s.",
        version, versioned_path.name, DEFAULT_TEMPLATE_VERSION,
    )
    return DEFAULT_TEMPLATE_PATH


# Kept for backward-compat direct imports (e.g. tests asserting the default
# template's slide count) — always the v1 file regardless of the env var.
TEMPLATE_PATH = DEFAULT_TEMPLATE_PATH
