"""A small graph about a mill, built from facts that are written next to the text.

A scripted extractor finds them, so no model runs. One document is left out of
``OPEN_SCOPE`` to show that nothing of it appears.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import Document
from agrag.common.data_models.extraction import (
    ClaimModality,
    ExtractedClaim,
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.vectordb.base import VectorStore
from tests.integration._backend import await_indexes
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    make_document,
)


NOTES = "mill://notes"
LEDGER = "mill://ledger"
HARBOUR = "mill://harbour"
LOG = "mill://log"
PUPILS = "mill://pupils"
SECRET = "mill://secret"
QUOTES = "mill://quotes"
OPEN_SCOPE = frozenset({NOTES})
FULL_SCOPE = frozenset({NOTES, LEDGER})

CRACKED = "Ada Brook said that the mill wheel is cracked."
NEIGHBOURS = "Ada Brook and Ren Hale are neighbours."
IRA_TRUSTS = "Ira Moss trusts Ada Brook."

SCHEMA = GraphSchema(
    name="mill",
    version="1",
    entities=[
        EntityType(label="Person", description="A person."),
        EntityType(label="Thing", description="A thing."),
    ],
    relations=[
        RelationType(
            label="NEIGHBOUR_OF",
            description="The two people are neighbours.",
            patterns=[("Person", "Person")],
            symmetric=True,
        ),
        RelationType(
            label="TRUSTS",
            description="The first person trusts the second.",
            patterns=[("Person", "Person")],
        ),
    ],
)


@dataclass(frozen=True)
class Statement:
    """One claim of a document.

    Attributes:
        text: The claim as an extractor would word it.
        about: The names of the entities it is about.
        cites: The sentence that it cites.
        holder: The name of the entity that says it, or None.
        modality: How the document presents the claim.
    """

    text: str
    about: tuple[str, ...]
    cites: str
    holder: str | None = None
    modality: ClaimModality = "asserted"


@dataclass(frozen=True)
class Facts:
    """The text of one document and what an extractor finds in it.

    Attributes:
        text: The text.
        entities: The names in the text with their types.
        claims: The claims of the text.
        relations: The type, source, target and quote of each relation.
    """

    text: str
    entities: dict[str, str]
    claims: Sequence[Statement] = field(default_factory=tuple)
    relations: Sequence[tuple[str, str, str, str]] = field(default_factory=tuple)


DOCUMENTS = {
    NOTES: Facts(
        text=(
            f"{CRACKED} {NEIGHBOURS} Ada Brook trusts Ren Hale. "
            "Ren Hale trusts Ada Brook."
        ),
        entities={"Ada Brook": "Person", "Ren Hale": "Person", "mill wheel": "Thing"},
        relations=(
            ("NEIGHBOUR_OF", "Ada Brook", "Ren Hale", NEIGHBOURS),
            ("NEIGHBOUR_OF", "Ren Hale", "Ada Brook", NEIGHBOURS),
            ("TRUSTS", "Ada Brook", "Ren Hale", "Ada Brook trusts Ren Hale."),
            ("TRUSTS", "Ren Hale", "Ada Brook", "Ren Hale trusts Ada Brook."),
        ),
        claims=(
            Statement(
                "The mill wheel is cracked.",
                ("mill wheel",),
                CRACKED,
                holder="Ada Brook",
                modality="reported",
            ),
        ),
    ),
    LEDGER: Facts(
        text="Ren Hale bought the mill wheel. Ren Hale trusts Ira Moss.",
        entities={"Ren Hale": "Person", "Ira Moss": "Person", "mill wheel": "Thing"},
        relations=(("TRUSTS", "Ren Hale", "Ira Moss", "Ren Hale trusts Ira Moss."),),
        claims=(
            Statement(
                "Ren Hale owns the mill wheel.",
                ("Ren Hale", "mill wheel"),
                "Ren Hale bought the mill wheel.",
            ),
        ),
    ),
}


# A person who is named by the short form of a name in NOTES.
SHORT_NAME = {
    "mill://short-name": Facts(
        text="A. Brook trusts Ira Moss.",
        entities={"A. Brook": "Person", "Ira Moss": "Person"},
        relations=(("TRUSTS", "A. Brook", "Ira Moss", "A. Brook trusts Ira Moss."),),
    )
}

# A boat that has the name of a person, and a claim
# that cites the words of a relation.
LATER = {
    HARBOUR: Facts(
        text=f"The boat Ren Hale is at the quay. {IRA_TRUSTS}",
        entities={"Ren Hale": "Thing", "Ira Moss": "Person", "Ada Brook": "Person"},
        relations=(("TRUSTS", "Ira Moss", "Ada Brook", IRA_TRUSTS),),
        claims=(Statement("Ira Moss trusts Ada Brook.", ("Ira Moss",), IRA_TRUSTS),),
    ),
    # Long enough to be more than one passage.
    LOG: Facts(
        text="\n\n".join(
            " ".join(f"Entry {part}.{line} records rain." for line in range(120))
            for part in range(2)
        ),
        entities={},
    ),
    # Two equally short ways from Ana to Dov, and one that no relation closes.
    PUPILS: Facts(
        text=(
            "Ana trusts Ben. Dov trusts Ben. Ana trusts Cem. Cem trusts Dov. "
            "Cem and Dov are neighbours. Dov trusts Fay. Eli met Ana."
        ),
        entities=dict.fromkeys(("Ana", "Ben", "Cem", "Dov", "Eli", "Fay"), "Person"),
        relations=(
            ("TRUSTS", "Ana", "Ben", "Ana trusts Ben."),
            ("TRUSTS", "Dov", "Ben", "Dov trusts Ben."),
            ("TRUSTS", "Ana", "Cem", "Ana trusts Cem."),
            ("TRUSTS", "Cem", "Dov", "Cem trusts Dov."),
            ("TRUSTS", "Dov", "Fay", "Dov trusts Fay."),
            ("NEIGHBOUR_OF", "Cem", "Dov", "Cem and Dov are neighbours."),
            ("NEIGHBOUR_OF", "Dov", "Cem", "Cem and Dov are neighbours."),
        ),
        claims=(Statement("Eli met Ana.", ("Eli", "Ana"), "Eli met Ana."),),
    ),
    # A shorter way from Ana to Fay, for a document that a scope leaves out.
    SECRET: Facts(
        text="Ana trusts Fay.",
        entities={"Ana": "Person", "Fay": "Person"},
        relations=(("TRUSTS", "Ana", "Fay", "Ana trusts Fay."),),
    ),
    # One quote repeats, and the other follows a literal U+FDD0 in the text.
    QUOTES: Facts(
        text=(
            "Ivo Park trusts Jo Reed. \ufdd0 Jo Reed trusts Ivo Park. "
            "Ivo Park trusts Jo Reed."
        ),
        entities={"Ivo Park": "Person", "Jo Reed": "Person"},
        relations=(
            ("TRUSTS", "Ivo Park", "Jo Reed", "Ivo Park trusts Jo Reed."),
            ("TRUSTS", "Jo Reed", "Ivo Park", "Jo Reed trusts Ivo Park."),
        ),
    ),
}


class ScriptedExtractor(Extractor):
    """Extractor that returns the written facts of a document, chunk by chunk."""

    def __init__(self, extra: Mapping[str, Facts] | None = None) -> None:
        """Keep the facts of each document by its node id, with ``extra`` ones."""
        self._facts = {
            Document.node_id_for(document_key=key): facts
            for key, facts in (
                DOCUMENTS | LATER | SHORT_NAME | dict(extra or {})
            ).items()
        }

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return the entities, relations and claims whose words are in the chunk.

        A document that the mill does not script has no facts and yields nothing.
        """
        facts = self._facts.get(chunk.document_node_id)
        if facts is None:
            return ExtractionResult(
                entities=[], relations=[], claims=[], extractor_name="scripted"
            )
        names = [name for name in facts.entities if name in chunk.text]
        return ExtractionResult(
            entities=[
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label=facts.entities[name],
                    text=name,
                    char_start=chunk.text.index(name),
                    char_end=chunk.text.index(name) + len(name),
                )
                for name in names
            ],
            claims=[
                ExtractedClaim(
                    chunk_id=chunk.id,
                    text=claim.text,
                    about_indexes=sorted(names.index(name) for name in claim.about),
                    holder_index=names.index(claim.holder) if claim.holder else None,
                    polarity="affirmed",
                    modality=claim.modality,
                    spans=[
                        (
                            chunk.text.index(claim.cites),
                            chunk.text.index(claim.cites) + len(claim.cites),
                        )
                    ],
                )
                for claim in facts.claims
                if claim.cites in chunk.text
            ],
            relations=[
                ExtractedRelation(
                    chunk_id=chunk.id,
                    label=label,
                    source_index=names.index(source),
                    target_index=names.index(target),
                    quote=quote,
                )
                for label, source, target, quote in facts.relations
                if quote in chunk.text
            ],
            extractor_name="scripted",
        )


async def open_mill(
    store: GraphStore,
    *,
    vector_store: VectorStore | None = None,
    embedder: Embedder | None = None,
    documents: Mapping[str, Facts] = DOCUMENTS,
) -> Graph:
    """Open the graph on the store and add the documents, then return the graph.

    The embedder defaults to the bag-of-words embedder. A store that already holds
    the graph can be opened again with other documents.
    """
    graph = await Graph.open(
        schema=SCHEMA,
        graph_store=store,
        embedder=embedder or BagOfWordsEmbedder(),
        extractor=ScriptedExtractor(documents),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=400),
        vector_store=vector_store,
    )
    await await_indexes(store)
    if documents:
        await graph.add(
            documents=[make_document(key, f.text) for key, f in documents.items()]
        )
    return graph
