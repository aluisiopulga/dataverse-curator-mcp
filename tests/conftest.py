"""Fixtures shaped like real Dataverse 6.x API responses (taken from demo.dataverse.org)."""

from __future__ import annotations

from typing import Any

import pytest
import respx

from dataverse_curator_mcp.client import DataverseClient
from dataverse_curator_mcp.config import Settings
from dataverse_curator_mcp.service import Curator

URL = "https://dv.example.org"


def primitive(name: str, value: str) -> dict[str, Any]:
    return {"typeName": name, "multiple": False, "typeClass": "primitive", "value": value}


def version(
    *,
    title: str = "Dengue cases in Rio de Janeiro, 2010-2024",
    description: str | None = None,
    keywords: tuple[str, ...] = ("dengue", "epidemiology"),
    subject: tuple[str, ...] = ("Medicine, Health and Life Sciences",),
    license_name: str | None = "CC BY 4.0",
    orcid: bool = True,
    affiliation: bool = True,
    email: bool = True,
    files: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if description is None:
        description = (
            "Weekly confirmed dengue cases by municipality in the state of Rio de Janeiro, "
            "collected from the national notification system between 2010 and 2024."
        )
    author: dict[str, Any] = {"authorName": primitive("authorName", "Silva, Ana")}
    if affiliation:
        author["authorAffiliation"] = primitive("authorAffiliation", "Example Institute")
    if orcid:
        author["authorIdentifierScheme"] = {
            "typeName": "authorIdentifierScheme",
            "multiple": False,
            "typeClass": "controlledVocabulary",
            "value": "ORCID",
        }
        author["authorIdentifier"] = primitive("authorIdentifier", "0000-0002-1825-0097")
    contact: dict[str, Any] = {"datasetContactName": primitive("datasetContactName", "Silva, Ana")}
    if email:
        contact["datasetContactEmail"] = primitive("datasetContactEmail", "ana@example.org")
    fields = [
        primitive("title", title),
        {"typeName": "author", "multiple": True, "typeClass": "compound", "value": [author]},
        {"typeName": "datasetContact", "multiple": True, "typeClass": "compound", "value": [contact]},
        {"typeName": "subject", "multiple": True, "typeClass": "controlledVocabulary", "value": list(subject)},
    ]
    if description:
        fields.append(
            {
                "typeName": "dsDescription",
                "multiple": True,
                "typeClass": "compound",
                "value": [{"dsDescriptionValue": primitive("dsDescriptionValue", description)}],
            }
        )
    if keywords:
        fields.append(
            {
                "typeName": "keyword",
                "multiple": True,
                "typeClass": "compound",
                "value": [{"keywordValue": primitive("keywordValue", k)} for k in keywords],
            }
        )
    data: dict[str, Any] = {
        "versionNumber": 2,
        "versionMinorNumber": 0,
        "versionState": "RELEASED",
        "publicationDate": "2025-03-10",
        "metadataBlocks": {"citation": {"displayName": "Citation Metadata", "fields": fields}},
        "files": files
        if files is not None
        else [
            {
                "label": "cases.csv",
                "description": "Weekly cases by municipality",
                "restricted": False,
                "dataFile": {"contentType": "text/csv", "filesize": 20480},
            },
            {
                "label": "codebook.pdf",
                "restricted": False,
                "dataFile": {"contentType": "application/pdf", "filesize": 51200},
            },
        ],
    }
    if license_name:
        data["license"] = {"name": license_name, "uri": "http://creativecommons.org/licenses/by/4.0"}
    return data


def dataset_response(pid: str, ver: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "OK",
        "data": {"id": 42, "protocol": "doi", "persistentUrl": "https://doi.org/" + pid[4:], "latestVersion": ver},
    }


def search_item(pid: str, name: str) -> dict[str, Any]:
    return {
        "name": name,
        "type": "dataset",
        "url": "https://doi.org/" + pid[4:],
        "global_id": pid,
        "published_at": "2025-03-10T12:00:00Z",
        "publicationStatuses": ["Published"],
        "name_of_dataverse": "Health Data",
        "identifier_of_dataverse": "health",
        "subjects": ["Medicine, Health and Life Sciences"],
        "authors": ["Silva, Ana", "Souza, Bruno"],
        "fileCount": 2,
    }


@pytest.fixture
def settings() -> Settings:
    return Settings(url=URL, max_results=20)


@pytest.fixture
def api():
    with respx.mock(base_url=URL, assert_all_called=False) as mock:
        yield mock


@pytest.fixture
async def curator(settings: Settings):
    client = DataverseClient(settings)
    yield Curator(settings, client)
    await client.aclose()
