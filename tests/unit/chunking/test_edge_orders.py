"""Tests for edge orders: each edge under a parent gets its own order."""

from agrag.chunking import Chunker
from agrag.common.data_models.document import DocumentSection
from tests.unit.chunking._section_support import paragraph, sectioned_document


class TestEdgeOrders:
    """Chunks that start at one reading position still have their own orders."""

    def test_pieces_of_one_unit_get_distinct_ascending_orders(self) -> None:
        """A split unit and the unit after it never share an order under a parent."""
        units = [paragraph(" ".join(["alpha"] * 100)), paragraph("omega")]
        section = DocumentSection(heading="", depth=0, units=units)

        placements = (
            Chunker(size=20, min_size=0).chunk(sectioned_document([section])).placements
        )

        orders = [placement.order for placement in placements]
        assert len(orders) > 2
        assert len({placement.parent_node_id for placement in placements}) == 1
        assert orders == sorted(set(orders))
