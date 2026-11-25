"""Reads citation metadata from a dataset version and checks its quality."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

#: Descriptions shorter than this are flagged: too short to find and reuse.
MIN_DESCRIPTION = 100

#: Points taken from 100 per issue severity.
PENALTY = {"error": 25, "warning": 10, "info": 3}


@dataclass(frozen=True)
class Issue:
    """One metadata problem."""

    code: str
    severity: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def citation_fields(version: dict[str, Any]) -> dict[str, Any]:
    """The citation block fields of a version, keyed by type name."""
    block = (version.get("metadataBlocks") or {}).get("citation") or {}
    return {field["typeName"]: field.get("value") for field in block.get("fields", [])}


def _compound(value: Any, key: str) -> list[str]:
    """One sub-field of a compound field, from every entry that has it."""
    if not isinstance(value, list):
        return []
    out = []
    for entry in value:
        if isinstance(entry, dict) and isinstance(entry.get(key), dict):
            text = str(entry[key].get("value", "")).strip()
            if text:
                out.append(text)
    return out


def summarize(version: dict[str, Any]) -> dict[str, Any]:
    """The citation metadata an assistant needs, as plain values."""
    fields = citation_fields(version)
    license_ = version.get("license") or {}
    descriptions = _compound(fields.get("dsDescription"), "dsDescriptionValue")
    return {
        "title": str(fields.get("title") or ""),
        "authors": _compound(fields.get("author"), "authorName"),
        "description": descriptions[0] if descriptions else "",
        "keywords": _compound(fields.get("keyword"), "keywordValue"),
        "subjects": list(fields.get("subject") or []),
        "license": license_.get("name") or ("Custom terms" if version.get("termsOfUse") else ""),
        "version": _version_label(version),
        "state": version.get("versionState", ""),
        "publication_date": version.get("publicationDate") or "",
        "file_count": len(version.get("files") or []),
    }


def _version_label(version: dict[str, Any]) -> str:
    if version.get("versionState") == "DRAFT":
        return "DRAFT"
    major, minor = version.get("versionNumber"), version.get("versionMinorNumber")
    return f"{major}.{minor}" if major is not None else ""


def check_quality(version: dict[str, Any], can_see_emails: bool) -> list[Issue]:
    """Checks a version against common FAIR and CoreTrustSeal expectations.

    Contact emails are hidden from anonymous API calls, so the contact check
    only runs when the server has a token.
    """
    fields = citation_fields(version)
    issues: list[Issue] = []

    if not (version.get("license") or {}).get("name"):
        if version.get("termsOfUse"):
            issues.append(
                Issue(
                    "custom_terms",
                    "warning",
                    "Uses custom terms instead of a standard license; reuse conditions are harder to read by machines.",
                )
            )
        else:
            issues.append(
                Issue("no_license", "error", "No license or terms of use: nobody knows whether the data can be reused.")
            )

    description = (_compound(fields.get("dsDescription"), "dsDescriptionValue") or [""])[0]
    if not description:
        issues.append(Issue("no_description", "error", "No description."))
    elif len(description) < MIN_DESCRIPTION:
        issues.append(
            Issue(
                "short_description",
                "warning",
                f"The description has {len(description)} characters; "
                "describe what, where, when and how the data was collected.",
            )
        )

    if not _compound(fields.get("keyword"), "keywordValue"):
        issues.append(Issue("no_keywords", "warning", "No keywords: the dataset is harder to find."))

    subjects = list(fields.get("subject") or [])
    if not subjects or subjects == ["Other"]:
        issues.append(Issue("generic_subject", "info", 'The subject is only "Other"; choose the closest discipline.'))

    authors = fields.get("author") or []
    if authors and not _compound(authors, "authorIdentifier"):
        issues.append(Issue("no_author_identifier", "info", "No author has a persistent identifier such as an ORCID."))
    missing_affiliation = len(authors) - len(_compound(authors, "authorAffiliation"))
    if missing_affiliation > 0:
        issues.append(
            Issue("author_without_affiliation", "info", f"{missing_affiliation} author(s) without affiliation.")
        )

    if can_see_emails and not _compound(fields.get("datasetContact"), "datasetContactEmail"):
        issues.append(Issue("no_contact_email", "error", "No contact email: users cannot ask about the data."))

    files = version.get("files") or []
    if not files:
        issues.append(Issue("no_files", "warning", "The dataset has no files."))
    else:
        undescribed = sum(1 for file in files if not str(file.get("description") or "").strip())
        if undescribed:
            issues.append(
                Issue(
                    "files_without_description", "info", f"{undescribed} of {len(files)} file(s) have no description."
                )
            )

    return issues


def score(issues: list[Issue]) -> int:
    """0 to 100: 100 means no issues found."""
    return max(0, 100 - sum(PENALTY[issue.severity] for issue in issues))
