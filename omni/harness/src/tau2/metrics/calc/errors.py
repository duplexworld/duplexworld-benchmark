# exceptions raised by the CalcWorld metrics scorer (METRICS Sections 1.1, 2)
"""Errors of the CalcWorld metrics package.

Every error the scorer raises derives from ``MetricsError``. A scorer error never writes into the run
record (METRICS Section 1.1: metrics write only to ``D/post/``).
"""

from typing import Optional


class MetricsError(Exception):
    """Base class of every CalcWorld metrics error."""

    code: str = "metrics_error"


class MetricsConfigError(MetricsError, ValueError):
    """``config/metrics_config.yaml`` is unreadable, has unknown or missing top-level keys, or the wrong version."""

    code = "metrics_config_invalid"


class MetricsConfigMismatch(MetricsError):
    """A "must equal" key of ``metrics_config.yaml`` disagrees with the record (METRICS Section 1.1).

 The scorer refuses to run; ``mismatches`` maps each failed check to ``(config value, record value)``.
 """

    code = "metrics_config_mismatch"

    def __init__(self, mismatches: dict[str, tuple[object, object]]):
        self.mismatches = dict(mismatches)
        detail = ", ".join(
            f"{k}: config {v[0]!r} vs record {v[1]!r}"
            for k, v in sorted(self.mismatches.items())
        )
        super().__init__(f"metrics_config_mismatch: {detail}")


class RecordError(MetricsError):
    """The run directory cannot be scored (no unique ``calc/`` dir, unknown seed, unreadable file)."""

    code = "record_invalid"

    def __init__(self, message: str, path: Optional[str] = None):
        self.path = path
        super().__init__(message if path is None else f"{message} ({path})")


class GraderError(MetricsError):
    """The OSWorld ``compare_table`` bridge could not run (import failure, subprocess failure)."""

    code = "grader_unavailable"
