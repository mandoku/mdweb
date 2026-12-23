"""Connect a Kanripo snapshot to an anonymous Streamable HTTP MCP endpoint."""

import logging
import math
import os
import threading
import time
from collections import OrderedDict, deque
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.responses import JSONResponse
from typing_extensions import NotRequired, TypedDict

from .corpus import Corpus

Kind = Literal["section", "subsection", "dynasty", "work"]
Limit = Annotated[int, Field(ge=1, le=50)]
Query = Annotated[str, Field(min_length=1, max_length=256)]
Section = Annotated[str, Field(pattern=r"^KR[1-6]$", description="Section ID, such as KR1")]
Subsection = Annotated[str, Field(pattern=r"^KR[1-6][a-z]$", description="Subsection ID, such as KR1a")]
Work = Annotated[str, Field(pattern=r"^KR[1-6][a-z][0-9]{4}$", description="Exact Kanripo work ID")]
Dynasty = Annotated[str, Field(min_length=1, max_length=80, description="Recorded catalog label, such as 宋")]
FromYear = Annotated[int, Field(description="Inclusive earliest year. Negative years represent BCE.")]
ToYear = Annotated[int, Field(description="Inclusive latest year. Negative years represent BCE.")]
LOG = logging.getLogger(__name__)


class FrontmatterFields(TypedDict, total=False):
    title_pinyin: str
    title_english: str
    not_before: int
    not_after: int
    dzt_years: list[int]


class CatalogItem(FrontmatterFields):
    id: str
    label: str | None
    dynasty: NotRequired[str | None]
    author: NotRequired[str | None]
    work_count: NotRequired[int]


class CatalogResults(TypedDict):
    items: list[CatalogItem]
    next_offset: int | None


class Citation(FrontmatterFields):
    reference: str
    work_id: str
    title: str
    dynasty: str | None
    juan: str
    page: str | None
    line: int
    url: str


class TextSegment(TypedDict):
    kind: Literal["base_text", "commentary"]
    text: str


class SearchHit(Citation):
    snippet: str
    snippet_segments: list[TextSegment]


class SearchResults(TypedDict):
    snapshot: str
    hits: list[SearchHit]
    next_cursor: str | None


class SourceLine(TypedDict):
    line: int
    source_line: int
    page: str | None
    text: str
    segments: list[TextSegment]
    truncated: bool


class Passage(Citation):
    lines: list[SourceLine]


class MatchGroup(TypedDict):
    id: str | None
    matching_lines: int


class MatchCounts(TypedDict):
    total_matching_lines: int
    groups: list[MatchGroup]
    has_more_groups: bool


class RequestLimits:
    """Bound anonymous requests and the number of concurrent MCP operations."""

    def __init__(self, app, requests_per_minute=20, concurrent=4):
        self.app = app
        self.rate = requests_per_minute
        self.slots = threading.BoundedSemaphore(concurrent)
        self.clients = OrderedDict()
        self.lock = threading.Lock()

    def consume(self, client):
        """Return seconds until retry, or zero when admitted."""
        with self.lock:
            now = time.monotonic()
            times = self.clients.pop(client, deque())
            while times and times[0] <= now - 60:
                times.popleft()
            self.clients[client] = times
            if len(self.clients) > 8192:
                self.clients.popitem(last=False)
            if len(times) >= self.rate:
                return max(1, math.ceil(times[0] + 60 - now))
            times.append(now)
            return 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/mcp":
            await self.app(scope, receive, send)
            return
        client = (scope.get("client") or ("unknown",))[0]
        retry_after = self.consume(client)
        if retry_after:
            await self.reject(scope, receive, send, "rate limit", retry_after)
            return
        if not self.slots.acquire(blocking=False):
            await self.reject(scope, receive, send, "concurrency limit")
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.slots.release()

    @staticmethod
    async def reject(scope, receive, send, reason, retry_after=2):
        LOG.info("mcp rejected: %s", reason)
        response = JSONResponse({"error": reason}, status_code=429, headers={"Retry-After": str(retry_after)})
        await response(scope, receive, send)


def create_app(snapshot, host="kanripo.org", origin="https://kanripo.org"):
    corpus = Corpus(snapshot)
    server = MCPServer(
        "Kanripo",
        instructions=(
            "Find catalog IDs and recorded dynasty labels with browse_catalog. "
            "Find works by Chinese, pinyin, or English title. Year filters match catalog ranges or individual DZT years. "
            "Search literal phrases with search_passages and use get_passage before quoting. "
            "Use the labeled text segments to distinguish base_text from commentary. "
            "Use count_matches for counts of matching lines. Results cover the indexed public master snapshot."
        ),
    )
    read_only = ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )

    @server.tool(annotations=read_only)
    def browse_catalog(
        kind: Kind,
        query: Query | None = None,
        section: Section | None = None,
        subsection: Subsection | None = None,
        dynasty: Dynasty | None = None,
        offset: Annotated[int, Field(ge=0, le=1_000_000)] = 0,
        limit: Limit = 20,
        from_year: FromYear | None = None,
        to_year: ToYear | None = None,
    ) -> CatalogResults:
        """Browse the catalog, find works by ID, title or author, and optionally limit by year."""
        return corpus.catalog(
            kind, offset, limit, query, section, subsection, dynasty, from_year=from_year, to_year=to_year,
        )

    @server.tool(annotations=read_only)
    def search_passages(
        query: Query,
        section: Section | None = None,
        subsection: Subsection | None = None,
        dynasty: Dynasty | None = None,
        work_id: Work | None = None,
        cursor: Annotated[str, Field(max_length=64)] | None = None,
        limit: Limit = 20,
        from_year: FromYear | None = None,
        to_year: ToYear | None = None,
    ) -> SearchResults:
        """Find a literal phrase of up to 33 searchable characters and return labeled snippet segments."""
        return corpus.search(
            query, limit, cursor, section, subsection, dynasty, work_id, from_year=from_year, to_year=to_year,
        )

    @server.tool(annotations=read_only)
    def get_passage(
        reference: Annotated[str, Field(min_length=1, max_length=90)],
        context: Annotated[int, Field(ge=0, le=20)] = 5,
    ) -> Passage:
        """Read a search hit in the transcription with context and labeled segments on each line."""
        return corpus.passage(reference, context)

    @server.tool(annotations=read_only)
    def count_matches(
        query: Query,
        group_by: Kind,
        section: Section | None = None,
        subsection: Subsection | None = None,
        dynasty: Dynasty | None = None,
        work_id: Work | None = None,
        limit: Limit = 20,
        from_year: FromYear | None = None,
        to_year: ToYear | None = None,
    ) -> MatchCounts:
        """Count matching lines by catalog scope, work, or recorded dynasty."""
        return corpus.counts(
            query, group_by, limit, section, subsection, dynasty, work_id, from_year=from_year, to_year=to_year,
        )

    return RequestLimits(server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=16 * 1024,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[host],
            allowed_origins=[origin],
        ),
    ))


def from_environment():
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
    return create_app(
        os.environ["KANRIPO_MCP_SNAPSHOT"],
        os.environ.get("KANRIPO_MCP_HOST", "kanripo.org"),
        os.environ.get("KANRIPO_MCP_ORIGIN", "https://kanripo.org"),
    )
