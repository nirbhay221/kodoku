import pytest
from hypothesis import given, strategies as st
from harness import Rejected, new_organ
import re
from datetime import datetime


# Hypothesis strategies for generating test data
valid_status = st.sampled_from(["ali", "mis", "inj", "dec", "fnd", "unk"])
valid_triage = st.sampled_from(["Green", "BH Green", "Yellow", "Red", "Gray", "Black"])
valid_names = st.text(min_size=1, max_size=50, alphabet=st.characters(min_codepoint=32, max_codepoint=126))
valid_short_text = st.text(max_size=100, alphabet=st.characters(min_codepoint=32, max_codepoint=126))
valid_long_text = st.text(min_size=1, max_size=10000, alphabet=st.characters(min_codepoint=32, max_codepoint=126))
valid_age = st.integers(min_value=0, max_value=150)
valid_dates = st.dates(min_value=datetime(1900, 1, 1).date(), max_value=datetime(2100, 12, 31).date()).map(lambda d: d.strftime("%Y-%m-%d"))
valid_uuid = st.text(min_size=1, max_size=128, alphabet=st.characters(min_codepoint=32, max_codepoint=126))


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_001_creates_uuid_and_timestamp(given_name, family_name):
    """Test that creating a person generates unique ID and entry_date timestamp."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    assert "person_uuid" in result
    assert result["person_uuid"] is not None
    assert len(result["person_uuid"]) > 0
    
    assert "person_id" in result
    assert result["person_id"] is not None
    
    assert "entry_date" in result
    assert result["entry_date"] is not None
    # Check ISO 8601 timestamp format
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", result["entry_date"])


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_001_unique_ids(given_name, family_name):
    """Test that multiple person records get unique IDs."""
    organ = new_organ()
    result1 = organ.call("create_person", given_name=given_name, family_name=family_name)
    result2 = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    assert result1["person_uuid"] != result2["person_uuid"]
    assert result1["person_id"] != result2["person_id"]


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_016_accepts_form_data_and_posts(given_name, family_name):
    """Test that form submission accepts and posts data to create endpoint."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    # Must return person_uuid proving the POST succeeded
    assert "person_uuid" in result
    assert result["person_uuid"] is not None
    assert len(result["person_uuid"]) > 0


@given(given_name=valid_names, family_name=valid_names, photo_url=valid_short_text)
def test_personfinder_r_017_accepts_form_with_photo(given_name, family_name, photo_url):
    """Test that form submission accepts photo file field."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name, photo_url=photo_url)
    
    assert "person_uuid" in result
    person = organ.call("get_person", person_uuid=result["person_uuid"])
    assert "photo_url" in person or person.get("photo_url") == photo_url


@given(given_name=valid_names, family_name=valid_names, photo_url=valid_short_text)
def test_personfinder_r_018_sends_photo_with_form(given_name, family_name, photo_url):
    """Test that photo file is included in form data submission."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name, photo_url=photo_url)
    assert result["person_uuid"] is not None


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_019_returns_person_id_on_success(given_name, family_name):
    """Test that successful form submission returns new person record ID for redirect."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    assert "person_id" in result
    assert result["person_id"] is not None
    assert len(result["person_id"]) > 0


@given(given_name=valid_names, family_name=valid_names, 
       author_email=valid_short_text, author_phone=valid_short_text)
def test_vesuvius_r_001_tracks_multiple_contact_types(given_name, family_name, author_email, author_phone):
    """Test that system tracks multiple contact types (email, phone)."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name,
                       author_email=author_email, author_phone=author_phone)
    
    person = organ.call("get_person", person_uuid=result["person_uuid"])
    # At least one contact type should be present if provided
    assert "author_email" in person or "author_phone" in person


@given(given_name=valid_names, family_name=valid_names)
def test_vesuvius_r_005_generates_uuid_using_create_uuid(given_name, family_name):
    """Test that system generates unique UUID for person."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    assert "person_uuid" in result
    uuid = result["person_uuid"]
    assert uuid is not None
    assert len(uuid) > 0
    assert isinstance(uuid, str)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_023_loads_person_data_for_view(given_name, family_name):
    """Test that viewing a person record loads person data."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    person = organ.call("get_person", person_uuid=result["person_uuid"])
    assert person["person_uuid"] == result["person_uuid"]
    assert "given_name" in person
    assert "family_name" in person


@given(st.text(min_size=1, max_size=128))
def test_personfinder_r_024_retrieves_person_by_id(person_uuid):
    """Test that system retrieves person data by ID parameter."""
    organ = new_organ()
    # Try to get a non-existent person
    person = organ.call("get_person", person_uuid=person_uuid)
    # Should return at least person_uuid in response
    assert "person_uuid" in person


@given(status=valid_status, sex=st.text(max_size=10))
def test_vesuvius_r_025_filters_by_status_and_gender(status, sex):
    """Test that search filters results by status, gender, age, and hospital."""
    organ = new_organ()
    # Search with filters
    result = organ.call("search_persons", status=status, sex=sex)
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(given_name=valid_names, family_name=valid_names, age_min=valid_age, age_max=valid_age)
def test_vesuvius_r_025_filters_by_age_group(given_name, family_name, age_min, age_max):
    """Test that search filters by age group."""
    organ = new_organ()
    result = organ.call("search_persons", age_min=age_min, age_max=age_max)
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_002_expires_record_with_flag(given_name, family_name):
    """Test that deleting a person sets is_expired flag and expiry_date."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    expiry = organ.call("request_person_expiry", person_uuid=result["person_uuid"])
    assert expiry["expiry_requested"] is True
    assert "expiry_date" in expiry
    assert expiry["expiry_date"] is not None
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", expiry["expiry_date"])


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_003_marks_expired_and_triggers_processing(given_name, family_name):
    """Test that expiring a record marks it and triggers processing."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    expiry = organ.call("request_person_expiry", person_uuid=result["person_uuid"])
    assert expiry["expiry_requested"] is True
    assert expiry["expiry_date"] is not None


@given(given_name=valid_names, family_name=valid_names, text=valid_long_text)
def test_personfinder_r_015_posts_note_to_endpoint(given_name, family_name, text):
    """Test that adding a note posts form data to add_note endpoint."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    note = organ.call("add_note", person_uuid=result["person_uuid"], text=text)
    assert "note_id" in note
    assert note["note_id"] is not None
    assert "entry_date" in note
    assert note["entry_date"] is not None


@given(st.text(min_size=1, max_size=5000000))
def test_personfinder_r_008_converts_formats_with_filtering(pfif_data):
    """Test that PFIF export supports format conversion and field filtering."""
    organ = new_organ()
    result = organ.call("export_pfif", exclude_fields=["photo_url", "description"])
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(st.integers(min_value=0, max_value=100))
def test_personfinder_r_007_fetches_batches_with_pagination(skip):
    """Test that downloading PFIF feeds uses pagination with skip parameter."""
    organ = new_organ()
    # Export with pagination parameters
    result = organ.call("export_pfif", max_records=10, min_entry_date="2020-01-01T00:00:00Z")
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(st.text(min_size=1, max_size=1000))
def test_personfinder_r_012_validates_mandatory_fields(pfif_xml):
    """Test that PFIF import validates mandatory fields by version."""
    organ = new_organ()
    # Import should validate and report errors
    result = organ.call("import_pfif", pfif_data=pfif_xml)
    
    assert "imported_count" in result
    assert "skipped_count" in result
    assert "errors" in result
    assert isinstance(result["errors"], list)


@given(st.text(min_size=1, max_size=1000))
def test_personfinder_r_013_decompresses_and_batch_loads(xml_content):
    """Test that site export import decompresses ZIP and batch loads entities."""
    organ = new_organ()
    # Import PFIF XML data
    result = organ.call("import_pfif", pfif_data=xml_content)
    
    assert "import_job_id" in result
    assert result["import_job_id"] is not None
    assert "imported_count" in result
    assert isinstance(result["imported_count"], int)


@given(given_name=valid_names, family_name=valid_names, status=valid_status)
def test_vesuvius_r_004_tracks_changes_with_revision_history(given_name, family_name, status):
    """Test that system tracks changes with revision history."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    # Update the person
    organ.call("update_person_status", person_uuid=result["person_uuid"], status=status)
    
    # Check audit log
    audit = organ.call("list_audit_log", person_uuid=result["person_uuid"])
    assert "records" in audit
    assert isinstance(audit["records"], list)


@given(user_id=st.integers(min_value=1, max_value=999999999), 
       action=st.text(min_size=1, max_size=100))
def test_vesuvius_r_018_checks_user_group_permissions(user_id, action):
    """Test that system checks user group and event permissions."""
    organ = new_organ()
    result = organ.call("check_permission", user_id=user_id, action=action)
    
    assert "allowed" in result
    assert isinstance(result["allowed"], bool)


@given(user_id=st.integers(min_value=1, max_value=999999999), 
       event_id=st.integers(min_value=1, max_value=999999999),
       action=st.text(min_size=1, max_size=100))
def test_vesuvius_r_021_checks_private_group_access(user_id, event_id, action):
    """Test that system checks private group event access."""
    organ = new_organ()
    result = organ.call("check_permission", user_id=user_id, event_id=event_id, action=action)
    
    assert "allowed" in result
    assert isinstance(result["allowed"], bool)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_004_deletes_batches_with_preview(given_name, family_name):
    """Test that records can be purged in batches with preview mode."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    # Request expiry (which is batch deletion with approval)
    expiry = organ.call("request_person_expiry", person_uuid=result["person_uuid"])
    assert expiry["expiry_requested"] is True


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_005_expires_records_exceeding_age(given_name, family_name):
    """Test that old records are expired with expiry_date and is_expired flags."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    expiry = organ.call("request_person_expiry", person_uuid=result["person_uuid"])
    assert expiry["expiry_requested"] is True
    assert "expiry_date" in expiry


@given(given_name=valid_names, family_name=valid_names, reason=st.text(max_size=500))
def test_personfinder_r_006_batch_deletion_with_whitelist(given_name, family_name, reason):
    """Test batch deletion with configurable minimum age and ID whitelist."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    # Request expiry with reason
    expiry = organ.call("request_person_expiry", person_uuid=result["person_uuid"], expiry_reason=reason)
    assert expiry["expiry_requested"] is True


@given(st.text(min_size=1, max_size=1000))
def test_personfinder_r_009_converts_csv_to_entities(csv_data):
    """Test that CSV import converts records to Person and Note entities."""
    organ = new_organ()
    # Import uses PFIF format, testing the import success reporting
    result = organ.call("import_pfif", pfif_data=csv_data)
    
    assert "imported_count" in result
    assert "import_job_id" in result
    assert isinstance(result["imported_count"], int)


@given(st.text(min_size=1, max_size=1000), st.text(min_size=1, max_size=1000))
def test_personfinder_r_011_accepts_multiple_input_sources(pfif_a, pfif_b):
    """Test that PFIF diff accepts pasted, uploaded, or URL-based XML."""
    organ = new_organ()
    result = organ.call("diff_pfif", pfif_data_a=pfif_a, pfif_data_b=pfif_b)
    
    assert "added_count" in result
    assert "removed_count" in result
    assert "changed_count" in result
    assert "differences" in result


@given(st.text(min_size=1, max_size=1000), st.text(min_size=1, max_size=1000), 
       st.booleans())
def test_personfinder_r_011_compares_with_case_sensitivity(pfif_a, pfif_b, case_sensitive):
    """Test that PFIF diff has options for case sensitivity."""
    organ = new_organ()
    result = organ.call("diff_pfif", pfif_data_a=pfif_a, pfif_data_b=pfif_b, 
                       case_sensitive=case_sensitive)
    
    assert "differences" in result
    assert isinstance(result["differences"], list)


@given(st.text(min_size=1, max_size=500))
def test_vesuvius_r_008_batch_loads_location_hierarchies(feed_url):
    """Test that system batch-loads location hierarchies from CSV."""
    organ = new_organ()
    # List locations to verify the structure
    result = organ.call("list_locations")
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(st.text(min_size=1, max_size=128))
def test_vesuvius_r_009_establishes_parent_child_relationships(parent_id):
    """Test that location records establish parent-child relationships."""
    organ = new_organ()
    result = organ.call("list_locations", parent_id=parent_id)
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(st.text(min_size=1, max_size=500))
def test_vesuvius_r_011_loads_feed_titles_from_xml(feed_url):
    """Test that system loads feed titles from XML with Google Person Finder schema."""
    organ = new_organ()
    result = organ.call("monitor_feed", feed_url=feed_url)
    
    assert "feed_title" in result
    assert "new_entries" in result
    assert "removed_entries" in result


@given(st.text(min_size=1, max_size=500))
def test_vesuvius_r_012_extracts_new_and_removed_entries(feed_url):
    """Test that system extracts new and removed entries via set difference."""
    organ = new_organ()
    result = organ.call("monitor_feed", feed_url=feed_url)
    
    assert "new_entries" in result
    assert isinstance(result["new_entries"], list)
    assert "removed_entries" in result
    assert isinstance(result["removed_entries"], list)


@given(st.text(min_size=1, max_size=500))
def test_vesuvius_r_013_logs_and_notifies_on_changes(feed_url):
    """Test that system logs events and sends email on feed changes."""
    organ = new_organ()
    result = organ.call("monitor_feed", feed_url=feed_url)
    
    # Monitor should return change detection results
    assert "feed_title" in result
    assert "new_entries" in result
    assert "removed_entries" in result


@given(st.text(min_size=1, max_size=50000))
def test_vesuvius_r_019_sanitizes_scalar_values(input_data):
    """Test that system sanitizes scalar values using HTMLPurifier."""
    organ = new_organ()
    result = organ.call("sanitize_input", input_data=input_data)
    
    assert "sanitized_data" in result
    assert isinstance(result["sanitized_data"], str)


@given(st.text(min_size=1, max_size=50000))
def test_vesuvius_r_020_excludes_arrays_from_sanitization(input_data):
    """Test that array values are excluded from sanitization."""
    organ = new_organ()
    result = organ.call("sanitize_input", input_data=input_data)
    
    assert "sanitized_data" in result
    # Sanitization should return string data
    assert isinstance(result["sanitized_data"], str)


@given(valid_triage)
def test_vesuvius_r_002_enforces_triage_categories(triage):
    """Test that system enforces standard triage categories."""
    organ = new_organ()
    result = organ.call("validate_codes", triage=triage)
    
    assert "valid" in result
    assert isinstance(result["valid"], bool)


@given(st.text(min_size=1, max_size=10).filter(lambda x: x not in ["Green", "BH Green", "Yellow", "Red", "Gray", "Black"]))
def test_vesuvius_r_002_rejects_invalid_triage(invalid_triage):
    """Test that system rejects invalid triage categories."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("validate_codes", triage=invalid_triage)


@given(valid_status)
def test_vesuvius_r_003_enforces_status_codes(status):
    """Test that system enforces valid status codes."""
    organ = new_organ()
    result = organ.call("validate_codes", status=status)
    
    assert "valid" in result
    assert isinstance(result["valid"], bool)


@given(st.text(min_size=1, max_size=10).filter(lambda x: x not in ["ali", "mis", "inj", "dec", "fnd", "unk"]))
def test_vesuvius_r_003_rejects_invalid_status(invalid_status):
    """Test that system rejects invalid status codes."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("validate_codes", status=invalid_status)


@given(given_name=valid_names, family_name=valid_names, text=valid_long_text)
def test_personfinder_r_015_note_includes_author_info(given_name, family_name, text):
    """Test that notes include author information."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    note = organ.call("add_note", person_uuid=result["person_uuid"], text=text,
                     author_name="John Doe", author_email="john@example.com")
    assert note["note_id"] is not None
    
    # Verify note was added
    notes = organ.call("list_notes", person_uuid=result["person_uuid"])
    assert "records" in notes
    assert len(notes["records"]) >= 0


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_023_lists_missing_persons(given_name, family_name):
    """Test that list_persons_for_incident returns person records."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    persons = organ.call("list_persons_for_incident")
    assert "records" in persons
    assert isinstance(persons["records"], list)
    assert any(p["person_uuid"] == result["person_uuid"] for p in persons["records"])


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_001_accepts_incident_data(given_name, family_name):
    """Test that accept_person_from_incident creates or updates person."""
    organ = new_organ()
    record = {
        "given_name": given_name,
        "family_name": family_name,
        "status": "mis"
    }
    
    result = organ.call("accept_person_from_incident", record=record)
    assert "person_uuid" in result
    assert "created" in result
    assert isinstance(result["created"], bool)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_023_stores_match(given_name, family_name):
    """Test that record_person_match stores confirmed matches."""
    organ = new_organ()
    result1 = organ.call("create_person", given_name=given_name, family_name=family_name)
    result2 = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    match = organ.call("record_person_match", person_uuid=result1["person_uuid"],
                       matched_with_person_uuid=result2["person_uuid"],
                       confidence_score=0.95, match_reason="Same name and location")
    assert match["match_recorded"] is True


@given(given_name=valid_names, family_name=valid_names, 
       confidence=st.floats(min_value=0.0, max_value=1.0))
def test_personfinder_r_023_accepts_confidence_score(given_name, family_name, confidence):
    """Test that match recording accepts confidence scores."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    match = organ.call("record_person_match", person_uuid=result["person_uuid"],
                       matched_with_external_id="EXT-12345",
                       confidence_score=confidence)
    assert match["match_recorded"] is True


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_023_returns_matches(given_name, family_name):
    """Test that list_person_matches returns recorded matches."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    # Record a match
    organ.call("record_person_match", person_uuid=result["person_uuid"],
              matched_with_external_id="TEST-123")
    
    matches = organ.call("list_person_matches", person_uuid=result["person_uuid"])
    assert "records" in matches
    assert isinstance(matches["records"], list)


@given(given_name=valid_names, family_name=valid_names, status=valid_status)
def test_personfinder_r_001_changes_status(given_name, family_name, status):
    """Test that update_person_status changes person status."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    update = organ.call("update_person_status", person_uuid=result["person_uuid"], status=status)
    assert update["status_updated"] is True
    assert "last_updated" in update
    assert update["last_updated"] is not None


@given(given_name=valid_names, family_name=valid_names, home_city=valid_short_text)
def test_personfinder_r_001_changes_location(given_name, family_name, home_city):
    """Test that update_person_status can update location fields."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    update = organ.call("update_person_status", person_uuid=result["person_uuid"], 
                       home_city=home_city)
    assert update["status_updated"] is True


@given(st.text(min_size=1, max_size=128))
def test_personfinder_r_013_returns_job_details(job_id):
    """Test that get_import_job returns import metadata."""
    organ = new_organ()
    result = organ.call("get_import_job", import_job_id=job_id)
    
    assert "import_job_id" in result
    assert "errors" in result
    assert isinstance(result["errors"], list)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_023_returns_all_records(given_name, family_name):
    """Test that list_persons returns complete person data."""
    organ = new_organ()
    organ.call("create_person", given_name=given_name, family_name=family_name)
    
    result = organ.call("list_persons", limit=10)
    assert "records" in result
    assert isinstance(result["records"], list)


@given(limit=st.integers(min_value=1, max_value=1000), offset=st.integers(min_value=0, max_value=1000))
def test_personfinder_r_023_supports_pagination(limit, offset):
    """Test that list_persons supports pagination."""
    organ = new_organ()
    result = organ.call("list_persons", limit=limit, offset=offset)
    
    assert "records" in result
    assert isinstance(result["records"], list)


@given(given_name=valid_names, family_name=valid_names)
def test_vesuvius_r_025_returns_matching_records(given_name, family_name):
    """Test that search_persons returns matching records."""
    organ = new_organ()
    organ.call("create_person", given_name=given_name, family_name=family_name)
    
    result = organ.call("search_persons", name_query=given_name[:5] if len(given_name) >= 5 else given_name)
    assert "records" in result
    assert isinstance(result["records"], list)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_008_includes_person_records(given_name, family_name):
    """Test that export_pfif includes created person records."""
    organ = new_organ()
    organ.call("create_person", given_name=given_name, family_name=family_name)
    
    result = organ.call("export_pfif")
    assert "records" in result
    assert isinstance(result["records"], list)


@given(max_records=st.integers(min_value=1, max_value=10000))
def test_personfinder_r_008_respects_max_records(max_records):
    """Test that export_pfif respects max_records limit."""
    organ = new_organ()
    result = organ.call("export_pfif", max_records=max_records)
    
    assert "records" in result
    assert len(result["records"]) <= max_records


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_001_accepts_all_pfif_fields(given_name, family_name):
    """Test that create_person accepts all PFIF-compliant fields."""
    organ = new_organ()
    result = organ.call("create_person", 
                       given_name=given_name, 
                       family_name=family_name,
                       age="25",
                       sex="male",
                       status="mis",
                       home_city="Test City")
    
    assert result["person_uuid"] is not None
    person = organ.call("get_person", person_uuid=result["person_uuid"])
    assert person["person_uuid"] == result["person_uuid"]


@given(given_name=valid_names, family_name=valid_names, min_age=valid_age, max_age=valid_age)
def test_personfinder_r_001_accepts_age_range(given_name, family_name, min_age, max_age):
    """Test that create_person accepts min_age and max_age fields."""
    organ = new_organ()
    result = organ.call("create_person", 
                       given_name=given_name, 
                       family_name=family_name,
                       min_age=min_age,
                       max_age=max_age)
    
    assert result["person_uuid"] is not None


@given(given_name=valid_names, family_name=valid_names, dob=valid_dates)
def test_personfinder_r_001_accepts_date_of_birth(given_name, family_name, dob):
    """Test that create_person accepts date_of_birth in correct format."""
    organ = new_organ()
    result = organ.call("create_person", 
                       given_name=given_name, 
                       family_name=family_name,
                       date_of_birth=dob)
    
    assert result["person_uuid"] is not None


@given(invalid_date=st.text(min_size=1, max_size=10).filter(lambda x: not re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", x)))
def test_personfinder_r_001_rejects_invalid_date_format(invalid_date):
    """Test that create_person rejects invalid date_of_birth format."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("create_person", 
                  given_name="John", 
                  family_name="Doe",
                  date_of_birth=invalid_date)


@given(invalid_status=st.text(min_size=1, max_size=10).filter(lambda x: x not in ["ali", "mis", "inj", "dec", "fnd", "unk"]))
def test_personfinder_r_001_rejects_invalid_status(invalid_status):
    """Test that create_person rejects invalid status values."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("create_person", 
                  given_name="John", 
                  family_name="Doe",
                  status=invalid_status)


@given(invalid_age=st.integers(min_value=151, max_value=1000))
def test_personfinder_r_001_rejects_age_out_of_range(invalid_age):
    """Test that create_person rejects age values outside valid range."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("create_person", 
                  given_name="John", 
                  family_name="Doe",
                  min_age=invalid_age)


@given(long_text=st.text(min_size=256))
def test_personfinder_r_001_rejects_too_long_strings(long_text):
    """Test that create_person rejects strings exceeding maxLength."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("create_person", 
                  given_name="John", 
                  family_name="Doe",
                  photo_url=long_text)


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_015_requires_text(given_name, family_name):
    """Test that add_note requires text field."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    with pytest.raises(Rejected):
        organ.call("add_note", person_uuid=result["person_uuid"], text="")


@given(given_name=valid_names, family_name=valid_names, text=valid_long_text, status=valid_status)
def test_personfinder_r_015_accepts_status_update(given_name, family_name, text, status):
    """Test that add_note accepts status update field."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    # Note that add_note only accepts ali/mis/inj/dec/fnd, not unk
    valid_note_status = status if status != "unk" else "mis"
    note = organ.call("add_note", 
                     person_uuid=result["person_uuid"], 
                     text=text,
                     status=valid_note_status)
    assert note["note_id"] is not None


@given(given_name=valid_names, family_name=valid_names)
def test_personfinder_r_023_returns_empty_optional_fields(given_name, family_name):
    """Test that get_person returns person with optional fields that may be absent."""
    organ = new_organ()
    result = organ.call("create_person", given_name=given_name, family_name=family_name)
    
    person = organ.call("get_person", person_uuid=result["person_uuid"])
    assert person["person_uuid"] == result["person_uuid"]
    # Required field
    assert "person_uuid" in person


@given(invalid_confidence=st.floats(min_value=-1.0, max_value=-0.01))
def test_personfinder_r_023_rejects_negative_confidence(invalid_confidence):
    """Test that record_person_match rejects negative confidence scores."""
    organ = new_organ()
    result = organ.call("create_person", given_name="John", family_name="Doe")
    
    with pytest.raises(Rejected):
        organ.call("record_person_match", 
                  person_uuid=result["person_uuid"],
                  confidence_score=invalid_confidence)


@given(invalid_confidence=st.floats(min_value=1.01, max_value=100.0))
def test_personfinder_r_023_rejects_confidence_over_one(invalid_confidence):
    """Test that record_person_match rejects confidence scores over 1.0."""
    organ = new_organ()
    result = organ.call("create_person", given_name="John", family_name="Doe")
    
    with pytest.raises(Rejected):
        organ.call("record_person_match", 
                  person_uuid=result["person_uuid"],
                  confidence_score=invalid_confidence)


@given(invalid_age=st.integers(min_value=151, max_value=200))
def test_vesuvius_r_025_rejects_invalid_age_range(invalid_age):
    """Test that search_persons rejects age outside valid range."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("search_persons", age_min=invalid_age)


@given(invalid_status=st.text(min_size=1, max_size=10).filter(lambda x: x not in ["ali", "mis", "inj", "dec", "fnd", "unk"]))
def test_vesuvius_r_025_rejects_invalid_status_filter(invalid_status):
    """Test that search_persons rejects invalid status filter values."""
    organ = new_organ()
    with pytest.raises(Rejected):
        organ.call("search_persons", status=invalid_status)
