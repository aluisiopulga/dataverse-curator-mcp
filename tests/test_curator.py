from __future__ import annotations

import json

import httpx
import pytest

from dataverse_curator_mcp.client import DataverseClient, DataverseError
from dataverse_curator_mcp.config import ConfigError, Settings
from dataverse_curator_mcp.service import Curator

from .conftest import URL, dataset_response, search_item, version

GOOD = "doi:10.5072/FK2/GOOD01"
POOR = "doi:10.5072/FK2/POOR01"


# -- Settings -----------------------------------------------------------------


def test_settings_from_env():
    settings = Settings.from_env({"DATAVERSE_URL": "https://dv.example.org/", "DATAVERSE_MAX_RESULTS": "500"})
    assert settings.url == "https://dv.example.org"
    assert settings.max_results == 100
    assert not settings.can_create_drafts

    with pytest.raises(ConfigError):
        Settings.from_env({})
    with pytest.raises(ConfigError):
        Settings.from_env({"DATAVERSE_URL": "dv.example.org"})

    # Drafts need the opt-in and a token.
    assert not Settings.from_env({"DATAVERSE_URL": URL, "DATAVERSE_ALLOW_DRAFTS": "true"}).can_create_drafts
    assert Settings.from_env(
        {"DATAVERSE_URL": URL, "DATAVERSE_ALLOW_DRAFTS": "true", "DATAVERSE_API_TOKEN": "t"}
    ).can_create_drafts


# -- Search -------------------------------------------------------------------


async def test_search_sends_filters_and_maps_items(api, curator):
    route = api.get("/api/search").respond(
        json={"status": "OK", "data": {"total_count": 7, "items": [search_item(GOOD, "Dengue cases")]}}
    )

    result = await curator.search_datasets(
        "dengue", collection="health", year=2025, subject="Medicine, Health and Life Sciences", limit=500
    )

    params = route.calls.last.request.url.params
    assert params["q"] == "dengue"
    assert params["type"] == "dataset"
    assert params["subtree"] == "health"
    assert params["per_page"] == "20", "The limit is capped by the settings."
    assert params.get_list("fq") == ["publicationDate:2025", 'subject_ss:"Medicine, Health and Life Sciences"']
    assert params["sort"] == "date"
    assert result["total"] == 7
    assert result["items"][0] == {
        "title": "Dengue cases",
        "persistent_id": GOOD,
        "url": "https://doi.org/10.5072/FK2/GOOD01",
        "published_at": "2025-03-10T12:00:00Z",
        "status": "Published",
        "collection": "Health Data",
        "collection_alias": "health",
        "subjects": ["Medicine, Health and Life Sciences"],
        "authors": ["Silva, Ana", "Souza, Bruno"],
        "file_count": 2,
    }


async def test_collection_alias_cannot_inject_paths(api, curator):
    with pytest.raises(ValueError):
        await curator.search_datasets(collection="../admin")
    with pytest.raises(ValueError):
        await curator.collection_report(collection="health?x=1")


# -- One dataset --------------------------------------------------------------


async def test_get_dataset_accepts_doi_links(api, curator):
    route = api.get("/api/datasets/:persistentId/").respond(json=dataset_response(GOOD, version()))

    result = await curator.get_dataset("https://doi.org/10.5072/FK2/GOOD01")

    assert route.calls.last.request.url.params["persistentId"] == GOOD
    assert result["title"] == "Dengue cases in Rio de Janeiro, 2010-2024"
    assert result["authors"] == ["Silva, Ana"]
    assert result["keywords"] == ["dengue", "epidemiology"]
    assert result["license"] == "CC BY 4.0"
    assert result["version"] == "2.0"
    assert result["files"][0] == {
        "name": "cases.csv",
        "description": "Weekly cases by municipality",
        "content_type": "text/csv",
        "size_bytes": 20480,
        "restricted": False,
    }
    assert result["url"] == f"{URL}/dataset.xhtml?persistentId=doi%3A10.5072%2FFK2%2FGOOD01"

    with pytest.raises(ValueError):
        await curator.get_dataset("not a pid")


async def test_api_errors_are_reported(api, curator):
    api.get("/api/datasets/:persistentId/").respond(
        404, json={"status": "ERROR", "message": "Dataset with Persistent ID doi:10.5072/FK2/NONE not found."}
    )
    with pytest.raises(DataverseError, match="404: Dataset with Persistent ID"):
        await curator.get_dataset("doi:10.5072/FK2/NONE")


async def test_unreachable_server(settings):
    def fail(request):
        raise httpx.ConnectError("down")

    client = DataverseClient(settings, transport=httpx.MockTransport(fail))
    with pytest.raises(DataverseError, match="Could not reach"):
        await Curator(settings, client).get_dataset(GOOD)
    await client.aclose()


# -- Metadata quality ---------------------------------------------------------


async def test_quality_of_a_complete_dataset(api, curator):
    api.get("/api/datasets/:persistentId/").respond(json=dataset_response(GOOD, version()))

    result = await curator.check_metadata_quality(persistent_id=GOOD)

    review = result["datasets"][0]
    # Only the file without a description is flagged.
    assert [issue["code"] for issue in review["issues"]] == ["files_without_description"]
    assert review["score"] == 97
    assert "Contact emails were not checked" in result["note"]


async def test_quality_of_a_collection_worst_first(api, curator):
    api.get("/api/search").respond(
        json={
            "status": "OK",
            "data": {"total_count": 2, "items": [search_item(GOOD, "Good"), search_item(POOR, "Poor")]},
        }
    )
    poor = version(
        description="Data.",
        keywords=(),
        subject=("Other",),
        license_name=None,
        orcid=False,
        affiliation=False,
        files=[],
    )

    def by_pid(request):
        pid = request.url.params["persistentId"]
        return httpx.Response(200, json=dataset_response(pid, poor if pid == POOR else version()))

    api.get("/api/datasets/:persistentId/").mock(side_effect=by_pid)

    result = await curator.check_metadata_quality(collection="health", limit=2)

    assert result["reviewed"] == 2
    assert result["datasets"][0]["persistent_id"] == POOR
    codes = {issue["code"] for issue in result["datasets"][0]["issues"]}
    assert codes == {
        "no_license",
        "short_description",
        "no_keywords",
        "generic_subject",
        "no_author_identifier",
        "author_without_affiliation",
        "no_files",
    }
    assert result["datasets"][0]["score"] == 100 - 25 - 10 - 10 - 3 - 3 - 3 - 10
    assert result["issue_counts"]["no_license"] == 1
    assert result["average_score"] == round((97 + result["datasets"][0]["score"]) / 2)


async def test_contact_email_checked_only_with_a_token(api):
    settings = Settings(url=URL, api_token="secret")
    client = DataverseClient(settings)
    api.get("/api/datasets/:persistentId/").respond(json=dataset_response(GOOD, version(email=False)))

    result = await Curator(settings, client).check_metadata_quality(persistent_id=GOOD)

    assert "no_contact_email" in {issue["code"] for issue in result["datasets"][0]["issues"]}
    assert api.calls.last.request.headers["X-Dataverse-key"] == "secret"
    await client.aclose()


# -- Reports ------------------------------------------------------------------


async def test_collection_report(api, curator):
    search = api.get("/api/search").respond(
        json={
            "status": "OK",
            "data": {
                "total_count": 128,
                "items": [],
                "facets": [
                    {
                        "publicationDate": {"friendly": "Publication Year", "labels": [{"2025": 40}, {"2024": 88}]},
                        "subject_ss": {
                            "friendly": "Subject",
                            "labels": [{"Medicine, Health and Life Sciences": 120}, {"Other": 8}],
                        },
                        "license": {"friendly": "License", "labels": [{"CC BY 4.0": 100}, {"CC0 1.0": 28}]},
                        "authorName_ss": {"friendly": "Author Name", "labels": [{"Silva, Ana": 5}]},
                    }
                ],
            },
        }
    )
    api.get("/api/dataverses/health").respond(json={"status": "OK", "data": {"alias": "health", "name": "Health Data"}})
    downloads = api.get("/api/info/metrics/downloads").respond(json={"status": "OK", "data": {"count": 5120}})

    result = await curator.collection_report("health")

    assert search.calls.last.request.url.params["show_facets"] == "true"
    assert downloads.calls.last.request.url.params["parentAlias"] == "health"
    assert result == {
        "collection": "Health Data",
        "alias": "health",
        "year": None,
        "datasets": 128,
        "downloads_all_time": 5120,
        "by_year": [{"value": "2025", "count": 40}, {"value": "2024", "count": 88}],
        "by_subject": [{"value": "Medicine, Health and Life Sciences", "count": 120}, {"value": "Other", "count": 8}],
        "by_license": [{"value": "CC BY 4.0", "count": 100}, {"value": "CC0 1.0", "count": 28}],
    }


# -- Drafts -------------------------------------------------------------------


DRAFT = {
    "collection": "health",
    "title": "Zika surveillance 2016",
    "description": "Weekly zika notifications.",
    "authors": ["Silva, Ana", " "],
    "contact_name": "Silva, Ana",
    "contact_email": "ana@example.org",
    "subject": "Medicine, Health and Life Sciences",
    "keywords": ["zika", ""],
}


async def test_drafts_are_disabled_by_default(api, curator):
    with pytest.raises(PermissionError):
        await curator.create_draft_dataset(**DRAFT)
    assert not api.calls


async def test_create_draft(api):
    settings = Settings(url=URL, api_token="secret", allow_drafts=True)
    client = DataverseClient(settings)
    curator = Curator(settings, client)
    route = api.post("/api/dataverses/health/datasets").respond(
        201, json={"status": "OK", "data": {"id": 99, "persistentId": "doi:10.5072/FK2/NEW001"}}
    )

    result = await curator.create_draft_dataset(**DRAFT)

    assert result["status"] == "DRAFT"
    assert result["url"].endswith("persistentId=doi%3A10.5072%2FFK2%2FNEW001&version=DRAFT")
    body = json.loads(route.calls.last.request.content)
    fields = {field["typeName"]: field for field in body["datasetVersion"]["metadataBlocks"]["citation"]["fields"]}
    assert fields["title"]["value"] == "Zika surveillance 2016"
    assert [a["authorName"]["value"] for a in fields["author"]["value"]] == ["Silva, Ana"]
    assert fields["datasetContact"]["value"][0]["datasetContactEmail"]["value"] == "ana@example.org"
    assert fields["subject"] == {
        "typeName": "subject",
        "multiple": True,
        "typeClass": "controlledVocabulary",
        "value": ["Medicine, Health and Life Sciences"],
    }
    assert [k["keywordValue"]["value"] for k in fields["keyword"]["value"]] == ["zika"]
    # Only the create call: nothing publishes the draft.
    assert [call.request.url.path for call in api.calls] == ["/api/dataverses/health/datasets"]

    with pytest.raises(ValueError, match="subject must be one of"):
        await curator.create_draft_dataset(**{**DRAFT, "subject": "Epidemiology"})
    with pytest.raises(ValueError, match="email"):
        await curator.create_draft_dataset(**{**DRAFT, "contact_email": "ana"})
    await client.aclose()
