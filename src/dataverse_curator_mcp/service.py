"""What the tools do, independent of the MCP plumbing."""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from typing import Any
from urllib.parse import urlencode

from .client import DataverseClient
from .config import Settings
from .metadata import check_quality, score, summarize

#: Subjects of the standard Dataverse citation block.
SUBJECTS = (
    "Agricultural Sciences",
    "Arts and Humanities",
    "Astronomy and Astrophysics",
    "Business and Management",
    "Chemistry",
    "Computer and Information Science",
    "Earth and Environmental Sciences",
    "Engineering",
    "Law",
    "Mathematical Sciences",
    "Medicine, Health and Life Sciences",
    "Physics",
    "Social Sciences",
    "Other",
)

_ALIAS = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PID = re.compile(r"^(doi|hdl|perma):\S+$")


class Curator:
    """Search, inspect, report on and draft datasets in one installation."""

    def __init__(self, settings: Settings, client: DataverseClient) -> None:
        self.settings = settings
        self.client = client

    # -- Inputs -------------------------------------------------------------

    def _limit(self, limit: int | None) -> int:
        return max(1, min(limit or self.settings.max_results, self.settings.max_results))

    @staticmethod
    def _alias(collection: str | None) -> str | None:
        if collection is None or not collection.strip():
            return None
        alias = collection.strip()
        if not _ALIAS.match(alias):
            raise ValueError(f'"{collection}" is not a collection alias (letters, numbers, - and _).')
        return alias

    @staticmethod
    def _pid(persistent_id: str) -> str:
        pid = persistent_id.strip()
        if pid.startswith("https://doi.org/"):
            pid = "doi:" + pid.removeprefix("https://doi.org/")
        if not _PID.match(pid):
            raise ValueError(f'"{persistent_id}" is not a persistent ID such as doi:10.1234/ABC.')
        return pid

    @staticmethod
    def _filters(year: int | None, subject: str | None) -> list[str]:
        filters = []
        if year is not None:
            if not 1900 <= year <= 2100:
                raise ValueError("year must be between 1900 and 2100.")
            filters.append(f"publicationDate:{year}")
        if subject:
            filters.append(f'subject_ss:"{subject.replace(chr(34), "")}"')
        return filters

    def dataset_url(self, persistent_id: str, draft: bool = False) -> str:
        query = {"persistentId": persistent_id}
        if draft:
            query["version"] = "DRAFT"
        return f"{self.settings.url}/dataset.xhtml?{urlencode(query)}"

    # -- Tools --------------------------------------------------------------

    async def search_datasets(
        self,
        query: str = "*",
        collection: str | None = None,
        year: int | None = None,
        subject: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "q": query.strip() or "*",
            "type": "dataset",
            "per_page": self._limit(limit),
            "sort": "date",
            "order": "desc",
        }
        alias = self._alias(collection)
        if alias:
            params["subtree"] = alias
        filters = self._filters(year, subject)
        if filters:
            params["fq"] = filters

        data = await self.client.search(params)
        items = [
            {
                "title": item.get("name", ""),
                "persistent_id": item.get("global_id", ""),
                "url": item.get("url", ""),
                "published_at": item.get("published_at", ""),
                "status": ", ".join(item.get("publicationStatuses") or []),
                "collection": item.get("name_of_dataverse", ""),
                "collection_alias": item.get("identifier_of_dataverse", ""),
                "subjects": item.get("subjects") or [],
                "authors": (item.get("authors") or [])[:5],
                "file_count": item.get("fileCount", 0),
            }
            for item in data.get("items", [])
        ]
        return {"total": data.get("total_count", 0), "returned": len(items), "items": items}

    async def get_dataset(self, persistent_id: str) -> dict[str, Any]:
        pid = self._pid(persistent_id)
        data = await self.client.dataset(pid)
        version = data.get("latestVersion") or {}
        summary = summarize(version)
        if len(summary["description"]) > 1500:
            summary["description"] = summary["description"][:1500] + "…"
        files = version.get("files") or []
        summary.update(
            {
                "persistent_id": pid,
                "url": self.dataset_url(pid),
                "files": [
                    {
                        "name": file.get("label", ""),
                        "description": file.get("description", ""),
                        "content_type": (file.get("dataFile") or {}).get("contentType", ""),
                        "size_bytes": (file.get("dataFile") or {}).get("filesize", 0),
                        "restricted": bool(file.get("restricted")),
                    }
                    for file in files[:25]
                ],
            }
        )
        return summary

    async def check_metadata_quality(
        self, persistent_id: str | None = None, collection: str | None = None, limit: int | None = None
    ) -> dict[str, Any]:
        if persistent_id:
            pids = [self._pid(persistent_id)]
        else:
            found = await self.search_datasets(collection=collection, limit=limit)
            pids = [item["persistent_id"] for item in found["items"] if item["persistent_id"]]

        semaphore = asyncio.Semaphore(5)

        async def review(pid: str) -> dict[str, Any]:
            async with semaphore:
                version = (await self.client.dataset(pid)).get("latestVersion") or {}
            issues = check_quality(version, can_see_emails=bool(self.settings.api_token))
            return {
                "persistent_id": pid,
                "title": summarize(version)["title"],
                "url": self.dataset_url(pid),
                "score": score(issues),
                "issues": [issue.as_dict() for issue in issues],
            }

        reviews = await asyncio.gather(*(review(pid) for pid in pids))
        reviews.sort(key=lambda review: review["score"])
        counts = Counter(issue["code"] for review in reviews for issue in review["issues"])
        return {
            "reviewed": len(reviews),
            "average_score": round(sum(r["score"] for r in reviews) / len(reviews)) if reviews else None,
            "issue_counts": dict(counts.most_common()),
            "datasets": reviews,
            "note": ""
            if self.settings.api_token
            else "Contact emails were not checked: they are only visible with an API token.",
        }

    async def collection_report(self, collection: str | None = None, year: int | None = None) -> dict[str, Any]:
        alias = self._alias(collection)
        params: dict[str, Any] = {"q": "*", "type": "dataset", "per_page": 1, "show_facets": "true"}
        if alias:
            params["subtree"] = alias
        filters = self._filters(year, None)
        if filters:
            params["fq"] = filters

        data = await self.client.search(params)
        facets: dict[str, list[dict[str, Any]]] = {}
        names = {"publicationDate": "by_year", "subject_ss": "by_subject", "license": "by_license"}
        for group in data.get("facets") or []:
            for key, facet in group.items():
                if key in names:
                    facets[names[key]] = [
                        {"value": label, "count": count}
                        for entry in facet.get("labels", [])
                        for label, count in entry.items()
                    ]

        name = "Whole installation"
        if alias:
            name = (await self.client.dataverse(alias)).get("name", alias)
        downloads = await self.client.metric("downloads", alias)

        return {
            "collection": name,
            "alias": alias or "",
            "year": year,
            "datasets": data.get("total_count", 0),
            "downloads_all_time": downloads,
            "by_year": facets.get("by_year", []),
            "by_subject": facets.get("by_subject", []),
            "by_license": facets.get("by_license", []),
        }

    async def create_draft_dataset(
        self,
        collection: str,
        title: str,
        description: str,
        authors: list[str],
        contact_name: str,
        contact_email: str,
        subject: str,
        keywords: list[str] | None = None,
    ) -> dict[str, Any]:
        if not self.settings.can_create_drafts:
            raise PermissionError("Drafts are disabled: set DATAVERSE_ALLOW_DRAFTS=true and DATAVERSE_API_TOKEN.")
        alias = self._alias(collection)
        if alias is None:
            raise ValueError("collection is required.")
        title, description = title.strip(), description.strip()
        authors = [author.strip() for author in authors if author.strip()]
        if not title or not description or not authors:
            raise ValueError("title, description and at least one author are required.")
        if not _EMAIL.match(contact_email.strip()):
            raise ValueError(f'"{contact_email}" is not an email address.')
        if subject not in SUBJECTS:
            raise ValueError("subject must be one of: " + "; ".join(SUBJECTS) + ".")

        def primitive(name: str, value: str) -> dict[str, Any]:
            return {"typeName": name, "multiple": False, "typeClass": "primitive", "value": value}

        def compound(name: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
            return {"typeName": name, "multiple": True, "typeClass": "compound", "value": entries}

        fields = [
            primitive("title", title),
            compound("author", [{"authorName": primitive("authorName", author)} for author in authors]),
            compound(
                "datasetContact",
                [
                    {
                        "datasetContactName": primitive("datasetContactName", contact_name.strip() or authors[0]),
                        "datasetContactEmail": primitive("datasetContactEmail", contact_email.strip()),
                    }
                ],
            ),
            compound("dsDescription", [{"dsDescriptionValue": primitive("dsDescriptionValue", description)}]),
            {"typeName": "subject", "multiple": True, "typeClass": "controlledVocabulary", "value": [subject]},
        ]
        words = [word.strip() for word in keywords or [] if word.strip()]
        if words:
            fields.append(compound("keyword", [{"keywordValue": primitive("keywordValue", word)} for word in words]))

        payload = {"datasetVersion": {"metadataBlocks": {"citation": {"fields": fields}}}}
        created = await self.client.create_dataset(alias, payload)
        pid = created.get("persistentId", "")
        return {
            "persistent_id": pid,
            "status": "DRAFT",
            "url": self.dataset_url(pid, draft=True),
            "message": "Draft created. It is not published: a curator must review, add files and publish it.",
        }
