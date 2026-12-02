"""Explicit local publication bookkeeping; offline replay never writes this state."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET
import zipfile

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from ..epub import _validate_epub, article_id
from .composition import (
    _agent_incident_relationship, _block_signature, _continuity_ids, _editorial_bundle,
    _make_history_entry, _story_text, material_update_claims,
)
from .supplemental import load_combined_snapshot


def _object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object in {path}")
    return value


def _time(value: str) -> datetime:
    at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError("publication timestamps must include a timezone")
    return at


def validate_history(value: dict) -> None:
    if value.get("schema") != 1 or not isinstance(value.get("stories"), dict):
        raise ValueError("not a Ka’agu continuity history (schema 1 and stories required)")
    if not isinstance(value.get("publications", {}), dict):
        raise ValueError("invalid publication ledger")
    for identity, row in value["stories"].items():
        if not isinstance(identity, str) or not isinstance(row, dict):
            raise ValueError("invalid history story record")
        if not isinstance(row.get("title"), str) or not row["title"]:
            raise ValueError(f"history record {identity} lacks its source title")
        for field in ("source_urls", "block_signatures", "update_claims"):
            if not isinstance(row.get(field), list):
                raise ValueError(f"history record {identity} lacks {field}")
        if not all(isinstance(v, str) for v in (*row["source_urls"], *row["block_signatures"])):
            raise ValueError(f"invalid source evidence in history record {identity}")
        if not all(isinstance(v, dict) for v in row["update_claims"]):
            raise ValueError(f"invalid claims in history record {identity}")
        if not isinstance(row.get("update_fingerprint"), str):
            raise ValueError(f"history record {identity} lacks its fingerprint")
        _time(row["published_in"])
    for identity, receipt in value.get("publications", {}).items():
        if not isinstance(receipt, dict) or receipt.get("issue_date", "") + "|" + receipt.get("edition_id", "") != identity:
            raise ValueError("invalid publication receipt")
        _time(receipt["edition_timestamp"])
        if not isinstance(receipt.get("story_ids"), list):
            raise ValueError("publication receipt lacks story identities")


def read_history(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError(f"refusing a symlink history destination: {path}")
    try:
        value = _object(path) if path.exists() else {"schema": 1, "stories": {}}
        validate_history(value)
        return value
    except (ValueError, KeyError, TypeError, UnicodeError) as error:
        raise ValueError(f"invalid Ka’agu history at {path}: {error}") from error


def history_warning(path: Path, output: Path) -> str | None:
    state = read_history(path)
    if state["stories"] or state.get("publications"):
        return None
    # Inspect only bounded publication-report paths, never unrelated worktree files.
    established = any(path.parent.glob("*/diagnostics.json")) or any(
        path.parent.glob("*/*/diagnostics.json")
    ) or (output.parent / "diagnostics.json").exists()
    if established:
        return (f"WARNING: existing publication workflow has missing or empty history at {path.resolve()}; "
                "previously read stories may repeat. Recover history before publishing.")
    return (f"WARNING: first run or deliberately new history at {path.resolve()} is missing or empty; "
            "no previously read stories will be suppressed.")


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            lock.seek(0)
            if lock.read(1) == b"":
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def save_history(path: Path, value: dict, *, expected: dict) -> str | None:
    """Compare, back up, and atomically replace valid state under a local lock."""
    validate_history(value)
    with _locked(path):
        current = read_history(path)
        if current != expected:
            raise ValueError(f"history changed during publication; refusing overwrite: {path}")
        if path.exists() and current == value:
            return None
        backup = None
        if path.exists():
            data = path.read_bytes()
            backup = path.with_name(path.name + ".bak-" + hashlib.sha256(data).hexdigest())
            if backup.exists():
                if backup.read_bytes() != data:
                    raise ValueError(f"conflicting history backup: {backup}")
            else:
                with backup.open("xb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".history-", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return str(backup.resolve()) if backup else None


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def publication_evidence(epub: Path, issue_date: str, reference_lock: Path | None = None):
    """Recover fingerprints from captured sources and selected IDs, never headlines."""
    datetime.strptime(issue_date, "%Y-%m-%d")
    presentation_path = epub.parent / "presentation.json"
    diagnostics_path = epub.parent / "diagnostics.json"
    report, diagnostics = _object(presentation_path), _object(diagnostics_path)
    snapshot = Path(report["snapshot_path"])
    if snapshot.resolve() != Path(diagnostics["snapshot_path"]).resolve():
        raise ValueError("conflicting publication snapshot paths")
    if report["snapshot_manifest_sha256"] != _hash(snapshot / "manifest.json"):
        raise ValueError("publication snapshot checksum mismatch")
    if report["freshness"] != diagnostics["freshness"]:
        raise ValueError("conflicting publication freshness metadata")
    freshness = diagnostics["freshness"]
    at = _time(freshness["edition_metadata_timestamp"])
    if freshness["edition_date"] != issue_date or at.date().isoformat() != issue_date:
        raise ValueError("requested publication date does not match preserved edition metadata")
    selected = diagnostics["selected"]
    reported = report["selected_stories"]
    if not isinstance(selected, list) or not isinstance(reported, list):
        raise ValueError("missing selected story records")
    if [v["story_id"] for v in selected] != [v["story_id"] for v in reported]:
        raise ValueError("conflicting selected story identities")
    reader_ids = [v["story_id"] for v in selected]
    if len(set(reader_ids)) != len(reader_ids):
        raise ValueError("duplicate reader story identities")
    component_ids = []
    for row, visible in zip(selected, reported, strict=True):
        components = row.get("constituent_story_ids") or [row["story_id"]]
        if components != (visible.get("constituent_story_ids") or [visible["story_id"]]):
            raise ValueError("conflicting component identities")
        if not row.get("editorial_bundle_id") and components != [row["story_id"]]:
            raise ValueError("ordinary story component does not match its delivered identity")
        component_ids.extend(components)
    if len(set(component_ids)) != len(component_ids):
        raise ValueError("ambiguous publication component identities")
    _validate_epub(epub)
    ns = {"dc": "http://purl.org/dc/elements/1.1/", "opf": "http://www.idpf.org/2007/opf",
          "x": "http://www.w3.org/1999/xhtml"}
    with zipfile.ZipFile(epub) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
        identifier = package.findtext("opf:metadata/dc:identifier", namespaces=ns)
        date = package.findtext("opf:metadata/dc:date", namespaces=ns)
        if identifier != diagnostics["edition_id"] or date != issue_date:
            raise ValueError("EPUB identity/date does not match publication reports")
        manifest = {v.get("id"): v.get("href") for v in package.findall("opf:manifest/opf:item", ns)}
        actual_articles = []
        for v in package.findall("opf:spine/opf:itemref", ns):
            href = manifest[v.get("idref")]
            root = ET.fromstring(archive.read("EPUB/" + href))
            actual_articles.extend(a.get("id") for a in root.findall(".//x:article", ns))
        expected_articles = []
        legacy_articles = []
        sections: dict[str, list[dict]] = {}
        for row in selected:
            sections.setdefault(row["section"], []).append(row)
        for row in (row for section in sections.values() for row in section):
            key = ("kaagu-bundle-" + row["editorial_bundle_id"].removeprefix("kaagu:bundle:")
                   if row.get("editorial_bundle_id") else "kaagu-" + row["story_id"].removeprefix("kaagu:"))
            expected_articles.append(article_id(key))
            legacy_articles.append("article-" + key[:16])
        if actual_articles != expected_articles and actual_articles != legacy_articles:
            raise ValueError("EPUB article identities/order do not match publication reports")
    captured_history = read_history(snapshot / "history-input.json")
    manifest_data = _object(snapshot / "manifest.json")
    if manifest_data.get("history_input_sha256") != _hash(snapshot / "history-input.json"):
        raise ValueError("captured history-input checksum mismatch")
    corpus, _ = load_combined_snapshot(snapshot)
    if corpus.batch_id != diagnostics["batch_id"] or report["batch_id"] != corpus.batch_id:
        raise ValueError("conflicting source batch identity")
    stories = {s.id: s for s in _continuity_ids(corpus.stories, captured_history)}
    if any(identity not in stories for identity in component_ids):
        raise ValueError("selected story missing from captured source evidence")
    for row in selected:
        if row.get("editorial_bundle_id"):
            components = tuple(stories[i] for i in row["constituent_story_ids"])
            if len(components) != 2 or not _agent_incident_relationship(*components):
                raise ValueError("bundle components lack preserved editorial relationship evidence")
            display, bundle_id = _editorial_bundle(components)
            if display.id != row["story_id"] or bundle_id != row["editorial_bundle_id"]:
                raise ValueError("bundle component identities do not match the delivered bundle")
    receipt = {
        "edition_id": identifier, "issue_date": issue_date, "edition_timestamp": at.isoformat(),
        "reader_story_ids": reader_ids, "story_ids": component_ids,
        "epub_sha256": _hash(epub), "presentation_sha256": _hash(presentation_path),
        "diagnostics_sha256": _hash(diagnostics_path),
        "snapshot_manifest_sha256": _hash(snapshot / "manifest.json"),
        "history_input_sha256": _hash(snapshot / "history-input.json"),
    }
    if reference_lock is not None:
        lock = _object(reference_lock)
        if lock["edition_id"] != identifier or lock["issue_date"] != issue_date:
            raise ValueError("reference identity/date mismatch")
        for name, field in [("epub", "epub_sha256"), ("presentation", "presentation_sha256"),
                            ("diagnostics", "diagnostics_sha256")]:
            if lock["reference_artifacts"][name]["sha256"] != receipt[field]:
                raise ValueError(f"reference {name} checksum mismatch")
        if [s["story_id"] for s in lock["selected_stories"]] != reader_ids:
            raise ValueError("reference selected identities mismatch")
    return receipt, tuple(stories[i] for i in component_ids), captured_history


def register_publication(epub: Path, history_path: Path, issue_date: str, *,
                         reference_lock: Path | None = None, dry_run: bool = False,
                         expected_history: dict | None = None,
                         prior_history: Path | None = None) -> dict:
    current = read_history(history_path)
    if expected_history is not None and current != expected_history:
        raise ValueError("history changed since capture; refusing publication registration")
    receipt, stories, captured = publication_evidence(epub, issue_date, reference_lock)
    ledger = dict(current.get("publications", {}))
    publication_key = issue_date + "|" + receipt["edition_id"]
    previous_receipt = ledger.get(publication_key)
    result = {"history_path": str(history_path.resolve()), "edition_id": receipt["edition_id"],
              "issue_date": issue_date, "story_ids": receipt["story_ids"],
              "reader_story_count": len(receipt["reader_story_ids"]), "backup_path": None}
    if previous_receipt is not None:
        if previous_receipt != receipt:
            raise ValueError("conflicting artifacts for an already registered publication")
        return {**result, "status": "already_registered"}
    at = _time(receipt["edition_timestamp"])
    base = current
    if prior_history is not None:
        if current["stories"] or current.get("publications"):
            raise ValueError("prior-history import requires an uninitialized canonical history")
        base = read_history(prior_history)
        if base.get("publications"):
            raise ValueError("prior-history import must be legacy story state, not another ledger")
    if any(_time(row["published_in"]).date() > at.date() for row in base["stories"].values()):
        raise ValueError("out-of-order registration conflicts with newer history; recover chronologically")
    if any(_time(r["edition_timestamp"]) > at for r in ledger.values()):
        raise ValueError("out-of-order registration conflicts with a newer registered publication")
    if any(r["issue_date"] == issue_date for r in ledger.values()):
        raise ValueError("another publication is already registered for this date")
    prior = dict(base["stories"])
    for identity, row in captured["stories"].items():
        if _time(row["published_in"]) > at:
            raise ValueError("captured prior history is newer than this publication")
        if identity not in prior:
            prior[identity] = row
        elif _time(prior[identity]["published_in"]) == _time(row["published_in"]) and prior[identity] != row:
            raise ValueError("conflicting captured and canonical prior history")
    for story in stories:
        previous = prior.get(story.id)
        if previous and _time(previous["published_in"]) > at:
            signatures = sorted(_block_signature(b) for b in story.content_blocks if b.kind != "sources")
            if signatures != previous["block_signatures"]:
                raise ValueError("newer continuity evidence conflicts with this older publication")
            # An unchanged legacy version keeps its later timestamp and fingerprint.
            continue
        prior[story.id] = _make_history_entry(story, prior.get(story.id),
                                             material_update_claims(_story_text(story)), at)
    ledger[publication_key] = receipt
    next_history = {**current, "stories": prior, "publications": ledger}
    validate_history(next_history)
    result["preserved_prior_story_count"] = len(prior) - len(stories)
    if dry_run:
        return {**result, "status": "preview"}
    result["backup_path"] = save_history(history_path, next_history, expected=current)
    return {**result, "status": "registered"}
