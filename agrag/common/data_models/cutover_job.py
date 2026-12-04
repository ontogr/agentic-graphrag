"""Names and lifecycle states of the Cutover Job node."""

from enum import StrEnum


CUTOVER_JOB_LABEL = "CutoverJob"
CUTOVER_JOB_STATE_INDEX = "cutover_job_state_index"


class CutoverJobState(StrEnum):
    """Lifecycle phase of a Cutover Job."""

    PENDING = "pending"
    ROLLING_BACK = "rolling_back"
    COMMITTED = "committed"
    CLEANING = "cleaning"
    DONE = "done"
    ROLLED_BACK = "rolled_back"
