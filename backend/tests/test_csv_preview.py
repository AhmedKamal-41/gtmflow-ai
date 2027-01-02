"""The preview and the import must agree, including retries and contact holds."""
import json
from uuid import UUID

import pytest
from sqlalchemy import select

from app.api import batches
from app.models import Lead, WorkflowEvent
from tests.conftest import create_test_user, sign_in


def _post(client, text, action="upload", **forms):
    return client.post(f"/api/batches/{action}", files={"file": ("contacts.csv", text, "text/csv")},
                       data=forms)


def _leads(client):
    return client.get("/api/leads").json()["items"]


def test_preview_mapping_validation_and_import_agree(client):
    text = ("Account,Email,Title,Ignore\nAcme,SAM@Example.org,CEO,private\n"
            "Bad,bad-address,,\nShort,one\nLong,,,,extra\n,missing@example.org,,\n"
            "Acme,sam@example.org,VP Sales,\n")
    initial = _post(client, text, "preview")
    assert initial.status_code == 200
    before = initial.json()
    assert before["headers"] == ["Account", "Email", "Title", "Ignore"]
    assert before["mapping"] == {"Account": "", "Email": "contact_email", "Title": "contact_title", "Ignore": ""}
    assert before["valid_rows"] == 0
    assert len(before["sample_rows"]) == 5
    assert before["sample_rows"][0]["Account"] == "Acme"
    mapping = json.dumps({**before["mapping"], "Account": "company_name"})
    preview = _post(client, text, "preview", mapping=mapping).json()
    assert [preview[name] for name in ("total_rows", "valid_rows", "invalid_rows", "duplicate_rows")] == [6, 2, 4, 1]
    assert [(e["row_number"], e["field"]) for e in preview["errors"]] == [
        (3, "contact_email"), (4, "row"), (5, "row"), (6, "company_name"),
    ]
    assert client.get("/api/batches").json()["total"] == 0
    assert not _leads(client)
    response = _post(client, text, mapping=mapping, duplicate_policy="skip")
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["inserted_rows"] == 1 and result["skipped_rows"] == 1
    for field in ("total_rows", "valid_rows", "invalid_rows", "duplicate_rows", "errors"):
        assert result[field] == preview[field]
    lead, = _leads(client)
    assert lead["contact_email"] == "sam@example.org"
    assert lead["contact_title"] == "CEO"
    assert lead["cleaned_data"] is None


@pytest.mark.parametrize("text,mapping", [
    ("Company Name,company-name\nA,B\n", "{}"),
    ("Company Name,\nA,B\n", "{}"),
    ("Company Name,Other\nA,B\n", '{"Other":"company_name"}'),
    ("Company Name\nA\n", '{"Absent":"source"}'),
    ("Company Name\nA\n", '{"Company Name":"bogus"}'),
    ("Company Name\nA\n", '{"Company Name":"source","Company Name":"company_name"}'),
    ("Company Name\nA\n", "[]"),
    ("Company Name\nA\n", "{"),
    ('Company\n"open quote\n', "{}"),
    (b"Company\n\xff\n", "{}"),
])
def test_bad_headers_mapping_and_parse_errors_do_not_write(client, text, mapping):
    for action in ("preview", "upload"):
        assert _post(client, text, action, mapping=mapping).status_code == 400
    assert client.get("/api/batches").json()["total"] == 0


def test_preview_lists_all_invalid_rows_but_upload_bounds_examples(client):
    text = "Company,Email\nGood,\n" + "Bad,bad.address\n" * 65
    preview = _post(client, text, "preview").json()
    assert preview["invalid_rows"] == len(preview["errors"]) == 65
    result = _post(client, text, duplicate_policy="skip").json()
    assert result["invalid_rows"] == 65
    assert len(result["errors"]) == 50


def test_skip_and_merge_preserve_contacts_and_opt_out_across_files(client, db_session):
    text = "Company,Email,Industry\nOriginal,sam@example.org,Retail\n"
    assert _post(client, text, duplicate_policy="skip").status_code == 201
    original, = _leads(client)
    text = ("Company,Email,Industry,Title,Status,Notes\n"
            "New,SAM@example.org,Tech,CEO,Do Not Contact,skipped\n")
    assert _post(client, text, "preview").json()["duplicate_rows"] == 1
    assert _leads(client)[0]["status"] == "new"
    skipped = _post(client, text, duplicate_policy="skip").json()
    assert skipped["inserted_rows"] == 0 and skipped["skipped_rows"] == 1
    held, = _leads(client)
    assert held["status"] == "do_not_contact"
    assert held["contact_title"] is None
    text = text.replace("Do Not Contact,skipped", "active,filled")
    merged = _post(client, text, duplicate_policy="merge").json()
    assert merged["inserted_rows"] == 0 and merged["merged_rows"] == merged["duplicate_rows"] == 1
    current, = _leads(client)
    assert (current["id"], current["batch_id"]) == (original["id"], original["batch_id"])
    assert current["industry"] == "Retail" and current["company_name"] == "Original"
    assert current["contact_title"] == "CEO" and current["cleaned_data"]["notes"] == "filled"
    assert current["status"] == "do_not_contact"
    assert db_session.get(Lead, UUID(current["id"])).ranking_changed_at is not None
    assert _post(client, text).status_code == 201  # Separate-batch compatibility.
    assert [l["status"] for l in _leads(client)] == ["do_not_contact", "do_not_contact"]


def test_same_chunk_merge_matches_by_company_domain_and_name(client):
    text = ("Company,Domain,Contact,Title,Status\n"
            "Acme,www.example.org,Sam,,\n"
            "acme,https://example.org/products,sam,Founder,unsubscribed\n"
            "Acme,example.org,Jordan,CEO,\n")
    assert _post(client, text, "preview").json()["duplicate_rows"] == 1
    response = _post(client, text, duplicate_policy="merge")
    assert response.status_code == 201, response.text
    assert response.json()["merged_rows"] == 1
    leads = {lead["contact_name"]: lead for lead in _leads(client)}
    assert set(leads) == {"Sam", "Jordan"}
    assert leads["Sam"]["contact_title"] == "Founder"
    assert leads["Sam"]["status"] == "unsubscribed"
    assert leads["Jordan"]["status"] == "new"


def test_contact_keys_and_holds_never_cross_workspaces(client, db_session_factory):
    text = "Company,Email,Status\nAcme,sam@example.org,Unsubscribed\n"
    assert _post(client, text, duplicate_policy="skip").status_code == 201
    create_test_user(db_session_factory, "second-importer")
    sign_in(client, "second-importer")
    text = text.replace("Unsubscribed", "Active")
    assert _post(client, text, "preview").json()["duplicate_rows"] == 0
    assert _post(client, text, duplicate_policy="merge").json()["inserted_rows"] == 1
    mine, = _leads(client)
    assert mine["status"] == "new"


@pytest.mark.parametrize("policy", ["skip", "merge"])
def test_resume_tracks_consumed_rows_and_rejects_changed_settings(client, monkeypatch, db_session, policy):
    assert _post(client, "Company\nAcme\n").status_code == 201
    text = "Business,Role\nAcme,CEO\nNorth,VP\nWest,CEO\n"
    options = {"duplicate_policy": policy, "mapping": '{"Business":"company_name","Role":"contact_title"}'}
    monkeypatch.setattr(batches, "CSV_MAX_ROWS", 2)
    response = _post(client, text, **options)
    assert response.status_code == 422
    batch_id = response.json()["detail"].split("resume_batch_id=")[1].split(".")[0]
    options["resume_batch_id"] = batch_id
    monkeypatch.setattr(batches, "CSV_MAX_ROWS", 10)
    changed = {**options, "duplicate_policy": "skip" if policy == "merge" else "merge"}
    assert _post(client, text, **changed).status_code == 409
    changed = {**options, "mapping": '{"Business":"company_name","Role":"industry"}'}
    assert _post(client, text, **changed).status_code == 409
    options["mapping"] = '{"Role":"contact_title", "Business":"company_name"}'
    retry = _post(client, text, **options)
    assert retry.status_code == 201, retry.text
    data = retry.json()
    assert data["valid_rows"] == 3 and data["inserted_rows"] == 2
    assert data["duplicate_rows"] == 1
    assert data["skipped_rows"] == int(policy == "skip") and data["merged_rows"] == int(policy == "merge")
    assert len(_leads(client)) == 3
    events = db_session.scalars(select(WorkflowEvent).where(WorkflowEvent.event_type == "lead_merged")).all()
    assert len(events) == int(policy == "merge")
    assert _post(client, text, **options).status_code == 409


def test_legacy_partial_resumes_only_with_original_mapping(client, monkeypatch):
    text = "company_name,industry\nAcme,Health\nAcme,Retail\n"
    monkeypatch.setattr(batches, "CSV_MAX_ROWS", 1)
    response = _post(client, text)
    batch_id = response.json()["detail"].split("resume_batch_id=")[1].split(".")[0]
    monkeypatch.setattr(batches, "CSV_MAX_ROWS", 10)
    options = {"duplicate_policy": "skip", "resume_batch_id": batch_id}
    assert _post(client, text, mapping='{"industry":"source"}', **options).status_code == 409
    retry = _post(client, text, mapping='{"company_name":"company_name","industry":"industry"}', **options)
    assert retry.status_code == 201
    assert retry.json()["inserted_rows"] == 2
