"""Reports returned by Graph pipeline operations.

One class per module under this package; this init re-exports them so
``from agrag.ingestion.reports import AddResult`` keeps working.
"""

from agrag.ingestion.reports.add_result import AddResult
from agrag.ingestion.reports.community_detection_report import CommunityDetectionReport
from agrag.ingestion.reports.consolidation_report import ConsolidationReport
from agrag.ingestion.reports.conversion_report import ApplyReport, ConversionReport
from agrag.ingestion.reports.escalation_report import EscalationReport
from agrag.ingestion.reports.reevaluation_report import ReevaluationReport
from agrag.ingestion.reports.update_result import UpdateResult


__all__ = [
    "AddResult",
    "ApplyReport",
    "CommunityDetectionReport",
    "ConversionReport",
    "ConsolidationReport",
    "EscalationReport",
    "ReevaluationReport",
    "UpdateResult",
]
