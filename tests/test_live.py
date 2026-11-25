"""Read-only checks against a real installation.

Skipped unless DATAVERSE_LIVE_URL is set, for example:
DATAVERSE_LIVE_URL=https://demo.dataverse.org pytest tests/test_live.py
"""

from __future__ import annotations

import os

import pytest

from dataverse_curator_mcp.client import DataverseClient
from dataverse_curator_mcp.config import Settings
from dataverse_curator_mcp.service import Curator

LIVE_URL = os.environ.get("DATAVERSE_LIVE_URL")

pytestmark = pytest.mark.skipif(not LIVE_URL, reason="DATAVERSE_LIVE_URL is not set")


@pytest.fixture
async def live():
    settings = Settings(url=LIVE_URL or "", max_results=5)
    client = DataverseClient(settings)
    yield Curator(settings, client)
    await client.aclose()


async def test_live_search_dataset_quality_and_report(live):
    found = await live.search_datasets("*", limit=3)
    assert found["total"] > 0
    assert found["items"][0]["persistent_id"]

    pid = found["items"][0]["persistent_id"]
    dataset = await live.get_dataset(pid)
    assert dataset["title"]

    quality = await live.check_metadata_quality(persistent_id=pid)
    assert 0 <= quality["datasets"][0]["score"] <= 100

    report = await live.collection_report()
    assert report["datasets"] > 0
    assert report["by_year"]
    assert report["downloads_all_time"] >= 0

    alias = found["items"][0]["collection_alias"]
    if alias:
        scoped = await live.collection_report(alias)
        assert scoped["alias"] == alias
