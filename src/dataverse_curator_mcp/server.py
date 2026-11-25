"""The MCP server: tool definitions and the stdio entry point."""

from __future__ import annotations

import sys
from collections.abc import Awaitable
from typing import Annotated, Any

from pydantic import Field

from . import __version__
from .client import DataverseClient, DataverseError
from .config import ConfigError, Settings
from .service import SUBJECTS, Curator

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import MCPServer as Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # MCP Python SDK 1.x
    from mcp.server.fastmcp import FastMCP as Server  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[no-redef]

from mcp.types import ToolAnnotations

INSTRUCTIONS = """\
Tools for one Dataverse research data repository. Start with collection_report
or search_datasets. Persistent IDs look like doi:10.1234/ABC. Report findings
with the dataset links the tools return. create_draft_dataset (when available)
only creates unpublished drafts: show the metadata to the user and get their
confirmation before calling it."""


def _annotations(title: str, read_only: bool) -> ToolAnnotations:
    """Tool hints for both SDK generations (snake_case in 2.x, camelCase in 1.x)."""
    if "read_only_hint" in ToolAnnotations.model_fields:
        return ToolAnnotations(
            title=title,
            read_only_hint=read_only,
            destructive_hint=False,
            idempotent_hint=read_only,
            open_world_hint=True,
        )
    return ToolAnnotations(
        title=title, readOnlyHint=read_only, destructiveHint=False, idempotentHint=read_only, openWorldHint=True
    )  # type: ignore[call-arg]


async def _run(call: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    """Turns expected failures into messages the assistant can act on.

    Other exceptions stay generic, so internals never reach the client.
    """
    try:
        return await call
    except (ValueError, PermissionError, DataverseError) as error:
        raise ToolError(str(error)) from error


def build_server(settings: Settings, client: DataverseClient | None = None) -> Any:
    """Creates the MCP server for one installation."""
    curator = Curator(settings, client or DataverseClient(settings))
    server = Server(name="dataverse-curator", instructions=INSTRUCTIONS)

    @server.tool(annotations=_annotations("Search datasets", True))
    async def search_datasets(
        query: Annotated[str, Field(description="Words to search for. Use * for everything.")] = "*",
        collection: Annotated[
            str | None, Field(description="Only this collection (dataverse alias) and its sub-collections.")
        ] = None,
        year: Annotated[int | None, Field(description="Only datasets published in this year.")] = None,
        subject: Annotated[
            str | None, Field(description="Only this subject, for example Medicine, Health and Life Sciences.")
        ] = None,
        limit: Annotated[
            int | None, Field(description="How many datasets to return, newest first.", ge=1, le=100)
        ] = None,
    ) -> dict[str, Any]:
        """Search datasets in the repository, newest first."""
        return await _run(curator.search_datasets(query, collection, year, subject, limit))

    @server.tool(annotations=_annotations("Get a dataset", True))
    async def get_dataset(
        persistent_id: Annotated[
            str, Field(description="The dataset persistent ID, such as doi:10.1234/ABC, or its https://doi.org link.")
        ],
    ) -> dict[str, Any]:
        """Get the citation metadata and file list of one dataset (latest version you can see)."""
        return await _run(curator.get_dataset(persistent_id))

    @server.tool(annotations=_annotations("Check metadata quality", True))
    async def check_metadata_quality(
        persistent_id: Annotated[str | None, Field(description="Check only this dataset.")] = None,
        collection: Annotated[
            str | None, Field(description="Check the newest datasets of this collection alias.")
        ] = None,
        limit: Annotated[int | None, Field(description="How many datasets to check.", ge=1, le=100)] = None,
    ) -> dict[str, Any]:
        """Review metadata against common FAIR and CoreTrustSeal expectations: license,
        description, keywords, subject, author identifiers and affiliations, contact email
        and file descriptions. Returns a 0-100 score and the issues of each dataset,
        worst first."""
        return await _run(curator.check_metadata_quality(persistent_id, collection, limit))

    @server.tool(annotations=_annotations("Collection report", True))
    async def collection_report(
        collection: Annotated[
            str | None, Field(description="A collection (dataverse) alias. Leave empty for the whole installation.")
        ] = None,
        year: Annotated[int | None, Field(description="Only datasets published in this year.")] = None,
    ) -> dict[str, Any]:
        """Count datasets by publication year, subject and license, plus all-time downloads."""
        return await _run(curator.collection_report(collection, year))

    if settings.can_create_drafts:

        @server.tool(annotations=_annotations("Create a draft dataset", False))
        async def create_draft_dataset(
            collection: Annotated[str, Field(description="The collection alias where the draft is created.")],
            title: Annotated[str, Field(description="Dataset title.")],
            description: Annotated[str, Field(description="What, where, when and how the data was collected.")],
            authors: Annotated[list[str], Field(description='Author names, "Family, Given".', min_length=1)],
            contact_name: Annotated[str, Field(description="Name of the contact person.")],
            contact_email: Annotated[str, Field(description="Email of the contact person.")],
            subject: Annotated[str, Field(description="One of: " + "; ".join(SUBJECTS))],
            keywords: Annotated[list[str] | None, Field(description="Keywords.")] = None,
        ) -> dict[str, Any]:
            """Create an UNPUBLISHED draft dataset with citation metadata. Nothing is
            published: a curator adds files, reviews and publishes it. Confirm the
            metadata with the user before calling."""
            return await _run(
                curator.create_draft_dataset(
                    collection, title, description, authors, contact_name, contact_email, subject, keywords
                )
            )

    return server


def main() -> None:
    """Runs the server over stdio."""
    if "--version" in sys.argv:
        print(__version__)
        return
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        print(f"dataverse-curator-mcp: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    build_server(settings).run("stdio")


if __name__ == "__main__":
    main()
