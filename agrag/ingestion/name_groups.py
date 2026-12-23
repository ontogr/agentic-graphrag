"""Ask which mentions are the same thing, and join those that are.

A raw entity is one name in one passage. Two steps join them, and a client
answers both with the same kind of question: numbered cards that it sorts into
groups.

1. Equal names. Once a document is complete, every name with mentions that nobody
   has placed yet is a question. Different groups are kept apart.
2. Similar names. The search for similar names leaves open pairs of entities. A
   question shows the entities of the asking name and whole names from its open
   pairs. Its answer adds matches only.

Questions are read from the graph each time and never stored. A mention is placed
when an answered pair joins it to another mention of its name. Pairs go away with
their mentions, so a name is asked again when the mention that held a group
together is deleted.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from uuid import UUID

from agrag.common.data_models.client_enrichment import (
    ItemOutcome,
    ItemStatus,
    PendingItem,
)
from agrag.common.data_models.entity_group import EntityGroup
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.match_question import GroupAnswer, match_pair_id
from agrag.common.data_models.resolved_entity import BlockSource
from agrag.common.fingerprint import fingerprint_of
from agrag.cypher.match_questions import (
    close_pairs_query,
    match_question_edges_query,
    open_name_keys_query,
    open_name_mentions_query,
    open_pairs_query,
    waiting_documents_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.match_blocks import (
    acquire_match_write_lock,
    fetch_blocked_partners,
    write_keep_apart_blocks,
)
from agrag.ingestion.match_questions import build_cards, save_questions
from agrag.ingestion.resolved_embeddings import embed_resolved_entities
from agrag.ingestion.resolved_entities import MatchDecision, write_matches_and_rebuild
from agrag.ingestion.vector_sync import VectorSync
from agrag.loaders.types import ErrorPolicy


NAME_ITEM_PREFIX = "name:"
SIMILAR_ITEM_PREFIX = "similar:"
GROUP_ITEM_PREFIXES = (NAME_ITEM_PREFIX, SIMILAR_ITEM_PREFIX)
# ponytail: a name with more identities than this shows only the first of them.
MAX_KNOWN_CARDS = 30
MAX_NAME_CARDS = 40
# A question about similar names takes whole names until it has this many cards.
SIMILAR_CARDS = 10


class _QuestionChangedError(Exception):
    """The entities of the question changed before the answer was written."""


@dataclass(frozen=True)
class Unit:
    """What one number of a question stands for.

    Attributes:
        anchor: The entity whose name and passage the card shows.
        mention_ids: The unit's mentions of the anchor's name.
        member_ids: Every entity of the unit, other names included.
    """

    anchor: UUID
    mention_ids: list[UUID]
    member_ids: list[UUID]


@dataclass(frozen=True)
class OpenPair:
    """A pair of similar entities that nobody has compared yet.

    Attributes:
        id: The id of the stored pair.
        asker: The entity that asks.
        candidate: The entity it is compared with.
        similarity: How alike the two names are.
    """

    id: str
    asker: UUID
    candidate: UUID
    similarity: float


@dataclass(frozen=True)
class GroupQuestion:
    """Numbered units to sort into things.

    Attributes:
        item_id: The id a client answers under.
        label: The entity type of all units.
        units: The numbered units, in order.
        different: Pairs of unit numbers that a block already keeps apart.
        pairs: The open pairs that an answer closes. Empty for equal names.
    """

    item_id: str
    label: str
    units: list[Unit]
    different: list[list[int]]
    pairs: list[OpenPair]

    @property
    def keeps_apart(self) -> bool:
        """Whether different groups of the answer are kept apart."""
        return self.item_id.startswith(NAME_ITEM_PREFIX)


_Reader = GraphStore | GraphStoreTransaction


async def waiting_documents(graph_store: _Reader) -> set[str]:
    """Return the keys of documents that still publish or wait for extraction."""
    rows = await graph_store.execute_read(waiting_documents_query(), {})
    return {str(row["document_key"]) for row in rows}


async def _mentions_of_names(
    graph_store: _Reader, waiting: Collection[str], keys: Collection[str]
) -> dict[str, list[UUID]]:
    """Return the mentions of each name key, in document order.

    Args:
        graph_store: Where the mentions live.
        waiting: Keys of documents whose mentions are left out.
        keys: The name keys (``type:name``) to read.
    """
    mentions: dict[str, list[UUID]] = {key: [] for key in keys}
    if not mentions:
        return mentions
    rows = await graph_store.execute_read(
        open_name_mentions_query(),
        {"waiting": sorted(waiting), "keys": sorted(mentions)},
    )
    for row in rows:
        mention_id = UUID(str(row["entity_id"]))
        ids = mentions[str(row["name_key"])]
        if mention_id not in ids:
            ids.append(mention_id)
    return mentions


def _units(
    mention_ids: Sequence[UUID], groups: Mapping[UUID, EntityGroup]
) -> list[Unit]:
    """Return one unit for each group among the mentions of one name."""
    units: dict[frozenset[UUID], Unit] = {}
    for mention_id in mention_ids:
        if mention_id not in groups:
            continue
        members = groups[mention_id].member_ids
        unit = units.setdefault(
            frozenset(members),
            Unit(anchor=mention_id, mention_ids=[], member_ids=members),
        )
        unit.mention_ids.append(mention_id)
    return list(units.values())


def _different(
    units: Sequence[Unit], partners: Mapping[UUID, set[UUID]]
) -> list[list[int]]:
    """Return the pairs of unit numbers that a block keeps apart."""
    return [
        [a + 1, b + 1]
        for a, b in combinations(range(len(units)), 2)
        if any(
            partners.get(member, set()) & set(units[b].member_ids)
            for member in units[a].member_ids
        )
    ]


async def _partners(
    graph_store: _Reader, groups: Mapping[UUID, EntityGroup]
) -> dict[UUID, set[UUID]]:
    """Return what each member of the groups is kept apart from."""
    members = {member for group in groups.values() for member in group.member_ids}
    return await fetch_blocked_partners(graph_store, sorted(members, key=str))


async def open_name_questions(
    graph_store: _Reader,
    *,
    waiting: Collection[str],
    item_id: str | None = None,
) -> list[GroupQuestion]:
    """Return the names with a mention that nobody has placed yet.

    Args:
        graph_store: Where the mentions live.
        waiting: Keys of documents whose mentions are left out.
        item_id: When set, only the question with this id.

    Returns:
        The questions, ordered by type and name.
    """
    keys = None if item_id is None else [item_id.removeprefix(NAME_ITEM_PREFIX)]
    rows = await graph_store.execute_read(
        open_name_keys_query(), {"waiting": sorted(waiting), "keys": keys}
    )
    mentions = await _mentions_of_names(
        graph_store, waiting, {str(row["name_key"]) for row in rows}
    )
    if not mentions:
        return []
    key_of = {mention_id: key for key, ids in mentions.items() for mention_id in ids}
    placed: set[UUID] = set()
    edges = await graph_store.execute_read(
        match_question_edges_query(), {"ids": [str(item) for item in key_of]}
    )
    for edge in edges:
        pair = (UUID(str(edge["entity_id"])), UUID(str(edge["candidate_id"])))
        if edge["state"] == "answered" and (
            key_of.get(pair[0], "") == key_of.get(pair[1])
        ):
            placed.update(pair)
    groups = await read_entity_groups(
        graph_store, [item for ids in mentions.values() for item in ids]
    )
    partners = await _partners(graph_store, groups)
    questions: list[GroupQuestion] = []
    for key, ids in sorted(mentions.items()):
        units = _units(ids, groups)
        if len(units) < 2:
            continue
        known = [unit for unit in units if placed & set(unit.mention_ids)]
        new = [unit for unit in units if not placed & set(unit.mention_ids)]
        shown = [*known[:MAX_KNOWN_CARDS], *new][:MAX_NAME_CARDS]
        questions.append(
            GroupQuestion(
                item_id=f"{NAME_ITEM_PREFIX}{key}",
                label=key.partition(":")[0],
                units=shown,
                different=_different(shown, partners),
                pairs=[],
            )
        )
    return questions


async def open_similar_questions(
    graph_store: _Reader, *, waiting: Collection[str]
) -> tuple[list[GroupQuestion], list[OpenPair]]:
    """Return the questions about similar names, and the pairs that need none.

    A question shows every unit of the asking name, then whole names from its open
    pairs in both directions, most alike first, until it has ``SIMILAR_CARDS``
    cards. A name that does not fit stays open and is asked later. The first name is
    always shown.

    Args:
        graph_store: Where the pairs live.
        waiting: Keys of documents whose mentions are left out.

    Returns:
        The questions, the one that covers the most pairs of names with several
        units first, and the pairs whose ends are one thing or kept apart by now.
    """
    rows = await graph_store.execute_read(open_pairs_query(), {})
    pairs = [
        OpenPair(
            id=str(row["id"]),
            asker=UUID(str(row["entity_id"])),
            candidate=UUID(str(row["candidate_id"])),
            similarity=float(row["similarity"] or 0.0),
        )
        for row in rows
    ]
    if not pairs:
        return [], []
    keys = {
        str(key) for row in rows for key in (row["asker_key"], row["candidate_key"])
    }
    mentions = await _mentions_of_names(graph_store, waiting, keys)
    key_of = {mention_id: key for key, ids in mentions.items() for mention_id in ids}
    pairs = [p for p in pairs if p.asker in key_of and p.candidate in key_of]
    names = {key_of[end] for pair in pairs for end in (pair.asker, pair.candidate)}
    groups = await read_entity_groups(
        graph_store, [item for name in names for item in mentions[name]]
    )
    group_of = {item: frozenset(group.member_ids) for item, group in groups.items()}
    pairs = [p for p in pairs if p.asker in group_of and p.candidate in group_of]
    partners = await _partners(graph_store, groups)
    units_of = {name: _units(mentions[name], groups) for name in names}
    settled = [
        pair
        for pair in pairs
        if group_of[pair.asker] == group_of[pair.candidate]
        or any(
            partners.get(member, set()) & group_of[pair.candidate]
            for member in group_of[pair.asker]
        )
    ]
    closed = {pair.id for pair in settled}
    open_pairs = [pair for pair in pairs if pair.id not in closed]
    # A pair is stored once, by whichever entity asked first. Both names need it, or
    # a name is asked without its best candidate.
    partners_of: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for pair in open_pairs:
        asker_name, candidate_name = key_of[pair.asker], key_of[pair.candidate]
        partners_of[asker_name].append((-pair.similarity, candidate_name))
        partners_of[candidate_name].append((-pair.similarity, asker_name))
    ranked: list[tuple[int, float, GroupQuestion]] = []
    for name, own in partners_of.items():
        own.sort()
        shown: dict[frozenset[UUID], Unit] = {
            frozenset(unit.member_ids): unit for unit in units_of[name]
        }
        partner_names = [p for p in dict.fromkeys(p for _, p in own) if p != name]
        for position, partner in enumerate(partner_names):
            wider = dict(shown)
            for unit in units_of[partner]:
                wider.setdefault(frozenset(unit.member_ids), unit)
            if position and len(wider) > SIMILAR_CARDS:
                continue
            shown = wider
        covered = [
            pair
            for pair in open_pairs
            if group_of[pair.asker] in shown and group_of[pair.candidate] in shown
        ]
        units = list(shown.values())
        doubtful = sum(
            len(units_of[key_of[pair.asker]]) > 1
            or len(units_of[key_of[pair.candidate]]) > 1
            for pair in covered
        )
        ranked.append(
            (
                doubtful,
                -own[0][0],
                GroupQuestion(
                    item_id=f"{SIMILAR_ITEM_PREFIX}{name}",
                    label=name.partition(":")[0],
                    units=units,
                    different=_different(units, partners),
                    pairs=covered,
                ),
            )
        )
    ranked.sort(
        key=lambda entry: (
            -entry[0],
            -len(entry[2].pairs),
            -entry[1],
            entry[2].item_id,
        )
    )
    # Both ends of a pair lead to a question. One whose pairs all stand on an
    # earlier question has nothing left to ask.
    questions: list[GroupQuestion] = []
    asked: set[str] = set()
    for _, _, question in ranked:
        ids = {pair.id for pair in question.pairs}
        if not ids <= asked:
            questions.append(question)
            asked |= ids
    return questions, settled


def _without_overlap(questions: Sequence[GroupQuestion]) -> list[GroupQuestion]:
    """Return the questions that share no entity with an earlier one.

    An answer to one of them then never changes what another one shows.
    """
    page: list[GroupQuestion] = []
    used: set[UUID] = set()
    for question in questions:
        members = {member for unit in question.units for member in unit.member_ids}
        if not members & used:
            page.append(question)
            used |= members
    return page


async def _view(
    graph_store: _Reader, question: GroupQuestion, *, schema: GraphSchema
) -> tuple[dict[str, object], str]:
    """Return what a model sees for a question, and its content version.

    The version covers the entities behind the cards too, so an answer for other
    entities is refused even when the cards read the same.
    """
    cards = await build_cards(
        graph_store,
        [unit.anchor for unit in question.units],
        numbers={
            member: number
            for number, unit in enumerate(question.units, 1)
            for member in unit.member_ids
        },
    )
    view: dict[str, object] = {
        "type": schema.visible_type(question.label) or question.label,
        "mentions": [
            {"number": number, **cards[unit.anchor]}
            for number, unit in enumerate(question.units, 1)
        ],
        "known_different": question.different,
    }
    members = [sorted(str(m) for m in unit.member_ids) for unit in question.units]
    return view, fingerprint_of({"view": view, "members": members})


async def list_group_items(
    graph_store: GraphStore,
    *,
    limit: int,
    max_chars: int,
    schema: GraphSchema,
    skip: Collection[str] = frozenset(),
) -> tuple[list[PendingItem], int]:
    """List questions for a client: equal names first, then similar names.

    Args:
        graph_store: Where the mentions live.
        limit: The most questions to return.
        max_chars: The most characters of input. The first question is always
            returned.
        schema: Names the type each question is shown with.
        skip: Ids of questions that are not listed. Similar names wait while a
            name is open, skipped or not.

    Returns:
        The items, and how many questions are open in all. Questions about similar
        names are not counted while a name is open.
    """
    waiting = await waiting_documents(graph_store)
    questions = await open_name_questions(graph_store, waiting=waiting)
    page = [question for question in questions if question.item_id not in skip]
    if not questions:
        questions, _ = await open_similar_questions(graph_store, waiting=waiting)
        page = _without_overlap(
            [question for question in questions if question.item_id not in skip]
        )
    items: list[PendingItem] = []
    size = 0
    for question in page[:limit]:
        view, version = await _view(graph_store, question, schema=schema)
        size += len(str(view))
        if items and size > max_chars:
            break
        items.append(
            {"item_id": question.item_id, "content_version": version, "input": view}
        )
    return items, len(questions)


async def find_open_question(
    graph_store: _Reader, item_id: str
) -> GroupQuestion | None:
    """Return the open question with an id, or None once it is answered."""
    waiting = await waiting_documents(graph_store)
    if item_id.startswith(NAME_ITEM_PREFIX):
        questions = await open_name_questions(
            graph_store, waiting=waiting, item_id=item_id
        )
    else:
        questions, _ = await open_similar_questions(graph_store, waiting=waiting)
    return next((q for q in questions if q.item_id == item_id), None)


def _answer_error(question: GroupQuestion, answer: GroupAnswer) -> str | None:
    """Return why an answer does not sort the question's numbers, or None."""
    numbers = [*(n for group in answer.groups for n in group), *answer.uncertain]
    expected = list(range(1, len(question.units) + 1))
    if sorted(numbers) != expected:
        return (
            f"every number from 1 to {len(expected)} must appear exactly once in "
            f"groups or uncertain; missing: {sorted(set(expected) - set(numbers))}, "
            f"repeated: {sorted({n for n in numbers if numbers.count(n) > 1})}, "
            f"not on the list: {sorted(set(numbers) - set(expected))}"
        )
    for first, second in question.different:
        if any(first in group and second in group for group in answer.groups):
            return f"numbers {first} and {second} are known to be different"
    return None


def _name_rows(
    question: GroupQuestion, answer: GroupAnswer, version: str
) -> list[dict[str, object]]:
    """Return the pairs that record where an answer placed the mentions of a name."""
    units = question.units
    groups = [[units[n - 1].anchor for n in group] for group in answer.groups if group]
    heads = [group[0] for group in groups]
    center = heads[0] if heads else units[0].anchor
    pairs = [
        *((group[0], anchor, "match") for group in groups for anchor in group[1:]),
        *((first, second, "no_match") for first, second in combinations(heads, 2)),
        *(
            (unit.anchor, mention_id, "match")
            for unit in units
            for mention_id in unit.mention_ids
            if mention_id != unit.anchor
        ),
        *(
            (center, units[n - 1].anchor, "uncertain")
            for n in answer.uncertain
            if units[n - 1].anchor != center
        ),
    ]
    created_at = datetime.now(UTC).isoformat()
    return [
        {
            "id": str(match_pair_id(first, second)),
            "entity_id": str(first),
            "candidate_id": str(second),
            "state": "answered",
            "similarity": 1.0,
            "verdict": verdict,
            "number": 0,
            "content_version": version,
            "created_at": created_at,
            "recheck": False,
        }
        for first, second, verdict in pairs
    ]


def _closed_pairs(
    question: GroupQuestion, answer: GroupAnswer
) -> list[dict[str, object]]:
    """Return the verdict of each open pair that an answer closes."""
    number_of = {
        member: number
        for number, unit in enumerate(question.units, 1)
        for member in unit.member_ids
    }
    group_of = {n: place for place, group in enumerate(answer.groups) for n in group}
    closed: list[dict[str, object]] = []
    for pair in question.pairs:
        ends = (number_of[pair.asker], number_of[pair.candidate])
        if set(ends) & set(answer.uncertain):
            verdict = "uncertain"
        else:
            verdict = "match" if group_of[ends[0]] == group_of[ends[1]] else "no_match"
        closed.append({"id": pair.id, "verdict": verdict})
    return closed


async def write_group_answer(
    graph_store: GraphStore,
    question: GroupQuestion,
    answer: GroupAnswer,
    *,
    version: str,
    comparator: str,
    schema: GraphSchema,
    embedder: Embedder,
    vector_sync: VectorSync | None = None,
) -> bool:
    """Join the groups of an answer, completely or not at all.

    Everything is checked under the match lock before the first write. Different
    groups of one name are kept apart. Groups of a question about similar names
    are not, because the entities can share a name that nobody could place.

    Args:
        graph_store: Where the mentions live.
        question: The answered question.
        answer: A valid answer to it.
        version: The content version the answer was given for.
        comparator: Stored on each match as what decided it.
        schema: Active schema, used to rebuild the joined entities.
        embedder: Embeds the rebuilt entities.
        vector_sync: Synchronizes external vectors when set.

    Returns:
        False when one of the joins is not allowed. Nothing is written then.

    Raises:
        _QuestionChangedError: The entities changed since ``version``.
    """
    groups = [
        [question.units[number - 1].anchor for number in group]
        for group in answer.groups
        if group
    ]
    decided_at = datetime.now(UTC)
    decisions = [
        MatchDecision(
            entity_a_id=group[0],
            entity_b_id=anchor,
            comparator=comparator,
            decided_at=decided_at,
        )
        for group in groups
        for anchor in group[1:]
    ]
    blocks = (
        list(combinations([group[0] for group in groups], 2))
        if question.keeps_apart
        else []
    )

    async def check(transaction: GraphStoreTransaction) -> None:
        current = await find_open_question(transaction, question.item_id)
        if current is None:
            raise _QuestionChangedError
        _, now = await _view(transaction, current, schema=schema)
        if now != version:
            raise _QuestionChangedError

    async def close(transaction: GraphStoreTransaction) -> None:
        if question.keeps_apart:
            await save_questions(transaction, _name_rows(question, answer, version))
        else:
            await transaction.execute_write(
                close_pairs_query(),
                {"pairs": _closed_pairs(question, answer), "content_version": version},
            )

    if not decisions:

        async def close_alone(transaction: GraphStoreTransaction) -> None:
            await acquire_match_write_lock(transaction)
            await check(transaction)
            await write_keep_apart_blocks(
                transaction,
                blocks,
                block_source=BlockSource.MODEL,
                pending_job_id=None,
            )
            await close(transaction)

        await graph_store.run_in_transaction(close_alone)
        return True
    members = await load_entities(
        graph_store, [i for d in decisions for i in (d.entity_a_id, d.entity_b_id)]
    )
    rebuild = await write_matches_and_rebuild(
        decisions,
        graph_store=graph_store,
        schema=schema,
        members=list(members.values()),
        vector_sync=vector_sync,
        model_blocks=blocks,
        pending_check=check,
        all_or_nothing=True,
        on_written=close,
    )
    if rebuild.refused_decisions:
        return False
    # The answer is saved. A failed embedding is marked on the entity, and
    # consolidate repairs it.
    await embed_resolved_entities(
        rebuild.resolved_entities,
        embedder=embedder,
        graph_store=graph_store,
        error_policy=ErrorPolicy.SKIP,
        vector_sync=vector_sync,
    )
    return True


async def apply_group_answer(  # noqa: PLR0911
    graph_store: GraphStore,
    *,
    item_id: str,
    content_version_seen: str,
    output: object,
    schema: GraphSchema,
    embedder: Embedder,
    vector_sync: VectorSync | None = None,
    comparator: str = "client",
) -> ItemOutcome:
    """Apply one answer to a question about equal or similar names.

    Args:
        graph_store: Where the mentions live.
        item_id: The question's id.
        content_version_seen: The version the answer was given for.
        output: The answer, as the client or the server model sends it.
        schema: Active schema, used to rebuild the joined entities.
        embedder: Embeds the rebuilt entities.
        vector_sync: Synchronizes external vectors when set.
        comparator: Stored on each match as what decided it.

    Returns:
        The durable outcome. An answer to a question that is no longer open changes
        nothing.
    """

    def outcome(status: ItemStatus, error: str = "") -> ItemOutcome:
        return {"item_id": item_id, "status": status, "error": error}

    try:
        answer = GroupAnswer.model_validate(output)
    except ValueError as exc:
        return outcome(ItemStatus.FAILED, f"groups must be lists of numbers: {exc}")
    question = await find_open_question(graph_store, item_id)
    if question is None:
        return outcome(ItemStatus.UNCHANGED)
    _, version = await _view(graph_store, question, schema=schema)
    if version != content_version_seen:
        return outcome(ItemStatus.STALE, "the question has changed")
    if error := _answer_error(question, answer):
        return outcome(ItemStatus.FAILED, error)
    try:
        written = await write_group_answer(
            graph_store,
            question,
            answer,
            version=version,
            comparator=comparator,
            schema=schema,
            embedder=embedder,
            vector_sync=vector_sync,
        )
    except _QuestionChangedError:
        return outcome(ItemStatus.STALE, "the question has changed")
    if not written:
        return outcome(
            ItemStatus.FAILED,
            "a group would join things that are kept apart, or names with different "
            "numbers; nothing was saved",
        )
    return outcome(ItemStatus.APPLIED)


async def close_settled_pairs(graph_store: GraphStore) -> None:
    """Close the open pairs whose ends are one thing, or kept apart, by now."""
    _, settled = await open_similar_questions(
        graph_store, waiting=await waiting_documents(graph_store)
    )
    if settled:
        await graph_store.execute_write(
            close_pairs_query(),
            {
                "pairs": [{"id": pair.id, "verdict": "settled"} for pair in settled],
                "content_version": None,
            },
        )
