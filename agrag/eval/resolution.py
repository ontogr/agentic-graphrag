"""Resolution quality: B-cubed and pairwise scores of mention clusters.

``cluster_quality_metric`` compares predicted clusters with gold clusters. The
score is B-cubed F1. The breakdown also holds B-cubed precision
and recall and pairwise precision, recall and F1. The counting is
``er-evaluation``'s.

Both sides list mentions by index. A mention that is in no cluster is a cluster
of one, so a gold set can list only its multi-mention clusters.
"""

from collections.abc import Sequence

import er_evaluation as ee
import pandas as pd
from deepeval.test_case import LLMTestCase
from pydantic import BaseModel, model_validator

from agrag.eval.adapter import ScoreMetric, ScoreResult, parse_json_case, to_json_case


class ClusterAssignment(BaseModel):
    """A grouping of mentions, listed by position in the mention list.

    Attributes:
        size: The number of mentions.
        clusters: Groups of mention indices. An index in no group is a cluster
            of one.
    """

    size: int
    clusters: list[list[int]]

    @model_validator(mode="after")
    def _check_indices(self) -> "ClusterAssignment":
        """Reject an index that is out of range or in two clusters."""
        seen: set[int] = set()
        for index in (i for cluster in self.clusters for i in cluster):
            if not 0 <= index < self.size:
                raise ValueError(f"index {index} is outside 0..{self.size - 1}")
            if index in seen:
                raise ValueError(f"index {index} is in more than one cluster")
            seen.add(index)
        return self


def resolution_case(
    mentions: Sequence[str], predicted: ClusterAssignment, gold: ClusterAssignment
) -> LLMTestCase:
    """Build a test case that holds predicted and gold clusters.

    Args:
        mentions: The mention texts. They show in DeepEval reports.
        predicted: The clusters the resolver formed.
        gold: The gold clusters.

    Returns:
        A test case with serialized predicted and gold clusters.
    """
    return to_json_case("\n".join(mentions), predicted, gold)


def cluster_quality_metric(*, threshold: float = 0.5) -> ScoreMetric:
    """Build a metric for cluster quality on one test case.

    The score is B-cubed F1. The breakdown holds ``b_cubed_precision``,
    ``b_cubed_recall``, ``pairwise_precision``, ``pairwise_recall`` and
    ``pairwise_f``. An over-merge lowers precision and an under-merge lowers
    recall. The score of a whole dataset is the score of one case that holds
    all its mentions, because pooling clusters from separate cases is not
    defined.

    Args:
        threshold: The minimum score that counts as success.

    Returns:
        A metric that scores one case from ``resolution_case``.
    """
    return ScoreMetric("Cluster quality", _score_clusters, threshold)


def _membership(assignment: ClusterAssignment) -> pd.Series:
    """Return the cluster id of each mention, with a new id for each singleton."""
    ids = list(range(assignment.size))
    for cluster_id, cluster in enumerate(assignment.clusters):
        for index in cluster:
            ids[index] = assignment.size + cluster_id
    return pd.Series(ids, index=range(assignment.size))


def _score_clusters(test_case: LLMTestCase) -> ScoreResult:
    """Score predicted clusters against gold with B-cubed and pairwise metrics."""
    predicted, gold = parse_json_case(test_case, ClusterAssignment)
    if predicted.size != gold.size:
        raise ValueError(
            f"predicted has {predicted.size} mentions but gold has {gold.size}"
        )
    prediction, reference = _membership(predicted), _membership(gold)
    breakdown = {
        "b_cubed_precision": ee.b_cubed_precision(prediction, reference),
        "b_cubed_recall": ee.b_cubed_recall(prediction, reference),
        "pairwise_precision": ee.pairwise_precision(prediction, reference),
        "pairwise_recall": ee.pairwise_recall(prediction, reference),
        "pairwise_f": ee.pairwise_f(prediction, reference),
    }
    score = float(ee.b_cubed_f(prediction, reference))
    return ScoreResult(
        score,
        f"B-cubed F1 {score:.2f}, pairwise F1 {breakdown['pairwise_f']:.2f}",
        {name: float(value) for name, value in breakdown.items()},
    )
