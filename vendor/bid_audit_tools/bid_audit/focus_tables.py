"""Reuse the actual aligned response table, delimiter and subject detectors."""

from . import enhanced_text
from .delimiters import audit_delimiters
from .subject_drift import audit
from .enhanced_tables import response_rows


def supplementary(ctx):
    ctx._include_geometry = True
    rows = response_rows(ctx)
    shared = enhanced_text.response_changes(rows)
    aligned = enhanced_text.requirement_edit_patterns(ctx)
    drift = audit(ctx)
    delims = audit_delimiters(ctx)
    return dict(
        rows=len(rows),
        aligned=aligned,
        shared=shared,
        drift=drift["subject_drift_findings"],
        delimiters=delims["findings"],
        warnings=ctx.warnings,
        extraction=getattr(ctx, "_response_extraction_v20", []),
    )
