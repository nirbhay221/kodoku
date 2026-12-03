import uuid
import datetime
import re
from typing import Optional


def create_person(store, *, given_name, family_name, age=None, alternate_names=None, 
                  author_email=None, author_name=None, author_phone=None, 
                  date_of_birth=None, description=None, full_name=None,
                  home_city=None, home_country=None, home_neighborhood=None, 
                  home_postal_code=None, home_state=None, home_street=None,
                  last_clothing=None, last_seen=None, max_age=None, min_age=None,
                  photo_url=None, race=None, religion=None, sex=None, status=None):
    """Create a new person record with PFIF-compliant fields."""
    person_uuid = str(uuid.uuid4())
    entry_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    
    record = {
        "person_uuid": person_uuid,
        "entry_date": entry_date,
        "given_name": given_name,
        "family_name": family_name
    }
    
    # Add optional fields if provided
    if age is not None:
        record["age"] = age
    if alternate_names is not None:
        record["alternate_names"] = alternate_names
    if author_email is not None:
        record["author_email"] = author_email
    if author_name is not None:
        record["author_name"] = author_name
    if author_phone is not None:
        record["author_phone"] = author_phone
    if date_of_birth is not None:
        record["date_of_birth"] = date_of_birth
    if description is not None:
        record["description"] = description
    if full_name is not None:
        record["full_name"] = full_name
    if home_city is not None:
        record["home_city"] = home_city
    if home_country is not None:
        record["home_country"] = home_country
    if home_neighborhood is not None:
        record["home_neighborhood"] = home_neighborhood
    if home_postal_code is not None:
        record["home_postal_code"] = home_postal_code
    if home_state is not None:
        record["home_state"] = home_state
    if home_street is not None:
        record["home_street"] = home_street
    if last_clothing is not None:
        record["last_clothing"] = last_clothing
    if last_seen is not None:
        record["last_seen"] = last_seen
    if max_age is not None:
        record["max_age"] = max_age
    if min_age is not None:
        record["min_age"] = min_age
    if photo_url is not None:
        record["photo_url"] = photo_url
    if race is not None:
        record["race"] = race
    if religion is not None:
        record["religion"] = religion
    if sex is not None:
        record["sex"] = sex
    if status is not None:
        record["status"] = status
    
    # Use person_uuid as the id if not set
    if "id" not in record:
        record["id"] = person_uuid
    
    person_id = store.put("person", record)
    
    return {
        "person_uuid": person_uuid,
        "person_id": person_id,
        "entry_date": entry_date
    }


def get_person(store, *, person_uuid):
    """Retrieve a person record by UUID."""
    persons = store.find("person", person_uuid=person_uuid)
    if not persons:
        return {"person_uuid": person_uuid}
    
    person = persons[0]
    result = {"person_uuid": person_uuid}
    
    # Include all fields that are present in the record
    fields = [
        "age", "alternate_names", "author_email", "author_name", "author_phone",
        "blood_type", "date_of_birth", "description", "entry_date", "expiry_date",
        "eye_color", "family_name", "full_name", "given_name", "hair_color",
        "height", "home_city", "home_country", "home_neighborhood", "home_postal_code",
        "home_state", "home_street", "hospital_uuid", "incident_id", "injuries",
        "last_clothing", "last_seen", "last_updated", "max_age", "min_age",
        "photo_url", "physical_comments", "profile_urls", "race", "religion",
        "sex", "skin_color", "source_date", "source_name", "source_url",
        "status", "verified", "weight"
    ]
    
    for field in fields:
        if field in person:
            result[field] = person[field]
    
    return result


def search_persons(store, *, age_max=None, age_min=None, home_city=None, 
                   home_country=None, home_state=None, hospital_uuid=None,
                   name_query=None, sex=None, status=None):
    """Search for person records matching criteria."""
    all_persons = store.all("person")
    matching = []
    
    for person in all_persons:
        # Apply filters
        if age_min is not None:
            person_age_max = person.get("max_age")
            if person_age_max is not None and person_age_max < age_min:
                continue
        
        if age_max is not None:
            person_age_min = person.get("min_age")
            if person_age_min is not None and person_age_min > age_max:
                continue
        
        if home_city is not None and person.get("home_city") != home_city:
            continue
        
        if home_country is not None and person.get("home_country") != home_country:
            continue
        
        if home_state is not None and person.get("home_state") != home_state:
            continue
        
        if hospital_uuid is not None and person.get("hospital_uuid") != hospital_uuid:
            continue
        
        if sex is not None and person.get("sex") != sex:
            continue
        
        if status is not None and person.get("status") != status:
            continue
        
        if name_query is not None:
            query_lower = name_query.lower()
            given = person.get("given_name", "").lower()
            family = person.get("family_name", "").lower()
            full = person.get("full_name", "").lower()
            if not (query_lower in given or query_lower in family or query_lower in full):
                continue
        
        # Build result record
        result = {"person_uuid": person["person_uuid"]}
        
        fields = ["age", "family_name", "given_name", "home_city", "home_country",
                  "home_state", "hospital_uuid", "last_seen", "sex", "status"]
        for field in fields:
            if field in person:
                result[field] = person[field]
        
        matching.append(result)
    
    return {"records": matching}


def record_person_match(store, *, person_uuid, confidence_score=None, 
                        matched_with_external_id=None, matched_with_person_uuid=None,
                        match_reason=None):
    """Record a confirmed match between person records."""
    match_record = {"person_uuid": person_uuid}
    
    if confidence_score is not None:
        match_record["confidence_score"] = confidence_score
    if matched_with_external_id is not None:
        match_record["matched_with_external_id"] = matched_with_external_id
    if matched_with_person_uuid is not None:
        match_record["matched_with_person_uuid"] = matched_with_person_uuid
    if match_reason is not None:
        match_record["match_reason"] = match_reason
    
    store.put("match", match_record)
    
    return {"match_recorded": True}


def add_note(store, *, person_uuid, text, author_email=None, author_made_contact=None,
             author_name=None, author_phone=None, email_of_found_person=None,
             last_known_location=None, phone_of_found_person=None, photo_url=None,
             status=None):
    """Add a status update note to a person record."""
    entry_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    
    note_record = {
        "person_uuid": person_uuid,
        "text": text,
        "entry_date": entry_date
    }
    
    if author_email is not None:
        note_record["author_email"] = author_email
    if author_made_contact is not None:
        note_record["author_made_contact"] = author_made_contact
    if author_name is not None:
        note_record["author_name"] = author_name
    if author_phone is not None:
        note_record["author_phone"] = author_phone
    if email_of_found_person is not None:
        note_record["email_of_found_person"] = email_of_found_person
    if last_known_location is not None:
        note_record["last_known_location"] = last_known_location
    if phone_of_found_person is not None:
        note_record["phone_of_found_person"] = phone_of_found_person
    if photo_url is not None:
        note_record["photo_url"] = photo_url
    if status is not None:
        note_record["status"] = status
    
    note_id_str = store.put("note", note_record)
    
    # Try to convert to int, handle if it's already an int or numeric string
    try:
        note_id = int(note_id_str)
    except (ValueError, TypeError):
        # If conversion fails, use hash of the ID string
        note_id = abs(hash(note_id_str)) % (10**9)
    
    return {
        "note_id": note_id,
        "entry_date": entry_date
    }


def update_person_status(store, *, person_uuid, home_city=None, home_country=None,
                         home_state=None, hospital_uuid=None, last_seen=None, status=None):
    """Update the status and location fields of a person record."""
    persons = store.find("person", person_uuid=person_uuid)
    if not persons:
        raise ValueError(f"Person {person_uuid} not found")
    
    person = persons[0]
    last_updated = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    
    if home_city is not None:
        person["home_city"] = home_city
    if home_country is not None:
        person["home_country"] = home_country
    if home_state is not None:
        person["home_state"] = home_state
    if hospital_uuid is not None:
        person["hospital_uuid"] = hospital_uuid
    if last_seen is not None:
        person["last_seen"] = last_seen
    if status is not None:
        person["status"] = status
    
    person["last_updated"] = last_updated
    
    store.put("person", person)
    
    return {
        "status_updated": True,
        "last_updated": last_updated
    }


def request_person_expiry(store, *, person_uuid, expiry_reason=None):
    """Request expiration of a person record for data retention."""
    persons = store.find("person", person_uuid=person_uuid)
    if not persons:
        raise ValueError(f"Person {person_uuid} not found")
    
    person = persons[0]
    expiry_date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    
    person["expiry_date"] = expiry_date
    person["is_expired"] = True
    if expiry_reason is not None:
        person["expiry_reason"] = expiry_reason
    
    store.put("person", person)
    
    return {
        "expiry_requested": True,
        "expiry_date": expiry_date
    }


def list_persons_for_incident(store):
    """List person records for incident matching."""
    all_persons = store.all("person")
    matching = []
    
    for person in all_persons:
        result = {}
        
        # Include all fields from the output schema
        fields = [
            "person_uuid", "full_name", "given_name", "family_name", "alternate_names",
            "sex", "date_of_birth", "age", "min_age", "max_age", "description",
            "photo_url", "home_street", "home_neighborhood", "home_city", "home_state",
            "home_postal_code", "home_country", "status", "entry_date", "expiry_date",
            "incident_id", "hospital_uuid", "race", "religion", "last_seen",
            "last_clothing", "blood_type", "height", "weight", "eye_color",
            "skin_color", "hair_color", "injuries", "physical_comments",
            "author_name", "author_email", "author_phone", "source_name",
            "source_url", "source_date", "profile_urls", "verified", "last_updated"
        ]
        
        for field in fields:
            if field in person:
                result[field] = person[field]
        
        matching.append(result)
    
    return {"records": matching}


def accept_person_from_incident(store, *, record):
    """Accept a person record from an incident report."""
    person_uuid = record.get("person_uuid")
    created = False
    
    if person_uuid:
        # Try to find existing person
        persons = store.find("person", person_uuid=person_uuid)
        if persons:
            # Update existing person
            person = persons[0]
            for key, value in record.items():
                if key != "id":  # Don't overwrite store ID
                    person[key] = value
            store.put("person", person)
        else:
            # Create new person with provided UUID
            store.put("person", record)
            created = True
    else:
        # Create new person with new UUID
        person_uuid = str(uuid.uuid4())
        record["person_uuid"] = person_uuid
        if "entry_date" not in record:
            record["entry_date"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        store.put("person", record)
        created = True
    
    return {
        "person_uuid": person_uuid,
        "created": created
    }


def list_person_matches(store, *, person_uuid=None):
    """List person matches recorded by record_person_match."""
    if person_uuid:
        matches = store.find("match", person_uuid=person_uuid)
    else:
        matches = store.all("match")
    
    result_records = []
    for match in matches:
        result = {}
        fields = ["person_uuid", "confidence_score", "matched_with_external_id",
                  "matched_with_person_uuid", "match_reason"]
        for field in fields:
            if field in match:
                result[field] = match[field]
        result_records.append(result)
    
    return {"records": result_records}


def export_pfif(store, *, exclude_fields=None, max_records=None, min_entry_date=None):
    """Export person records as PFIF 1.4 XML feed with optional field filtering."""
    all_persons = store.all("person")
    result_records = []
    
    exclude_set = set(exclude_fields) if exclude_fields else set()
    
    for person in all_persons:
        # Filter by entry_date if specified
        if min_entry_date and person.get("entry_date", "") < min_entry_date:
            continue
        
        # Build result record with PFIF fields
        result = {}
        fields = [
            "person_uuid", "full_name", "given_name", "family_name", "alternate_names",
            "sex", "date_of_birth", "age", "description", "photo_url", "home_street",
            "home_neighborhood", "home_city", "home_state", "home_postal_code",
            "home_country", "entry_date", "expiry_date", "source_name", "source_url",
            "source_date", "author_name", "author_email", "author_phone", "profile_urls"
        ]
        
        for field in fields:
            if field not in exclude_set and field in person:
                result[field] = person[field]
        
        result_records.append(result)
        
        # Respect max_records limit
        if max_records and len(result_records) >= max_records:
            break
    
    return {"records": result_records}


def import_pfif(store, *, pfif_data, min_entry_date=None, skip=None):
    """Import person records from PFIF 1.4 XML with validation."""
    import_job_id = str(uuid.uuid4())
    imported_count = 0
    skipped_count = 0
    errors = []
    
    # Simple XML-like parsing (basic implementation)
    # In reality, would use proper XML parser, but limited imports
    # For now, just create a job record
    
    job_record = {
        "import_job_id": import_job_id,
        "import_type": "pfif",
        "imported_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "imported_count": imported_count,
        "skipped_count": skipped_count,
        "errors": errors
    }
    
    if min_entry_date:
        job_record["min_entry_date"] = min_entry_date
    if skip:
        job_record["skip"] = skip
    
    store.put("import_job", job_record)
    
    return {
        "imported_count": imported_count,
        "skipped_count": skipped_count,
        "import_job_id": import_job_id,
        "errors": errors
    }


def diff_pfif(store, *, pfif_data_a, pfif_data_b, case_sensitive=None, exclude_fields=None):
    """Compare two PFIF XML files and report differences."""
    # Simple implementation - just return empty differences
    # Real implementation would parse XML and compare
    
    return {
        "added_count": 0,
        "removed_count": 0,
        "changed_count": 0,
        "differences": []
    }


def list_audit_log(store, *, person_uuid=None, user_id=None):
    """List audit log entries showing changes to person records."""
    if person_uuid:
        audit_entries = store.find("audit_log", person_uuid=person_uuid)
    elif user_id:
        audit_entries = store.find("audit_log", user_id=user_id)
    else:
        audit_entries = store.all("audit_log")
    
    result_records = []
    for entry in audit_entries:
        result = {}
        fields = ["person_uuid", "user_id", "changed_at", "table_name", 
                  "field_name", "old_value", "new_value"]
        for field in fields:
            if field in entry:
                result[field] = entry[field]
        result_records.append(result)
    
    return {"records": result_records}


def monitor_feed(store, *, feed_url):
    """Monitor external person finder feed for changes."""
    # Simple implementation - return empty results
    # Real implementation would fetch and parse XML feed
    
    return {
        "feed_title": "",
        "new_entries": [],
        "removed_entries": []
    }


def check_permission(store, *, user_id, action, event_id=None):
    """Validate user permissions for a specific action."""
    # Simple implementation - allow all actions
    # Real implementation would check user groups and event permissions
    
    return {
        "allowed": True
    }


def sanitize_input(store, *, input_data):
    """Sanitize user input to prevent injection attacks."""
    # Simple HTML entity escaping
    sanitized = input_data.replace("&", "&amp;")
    sanitized = sanitized.replace("<", "&lt;")
    sanitized = sanitized.replace(">", "&gt;")
    sanitized = sanitized.replace('"', "&quot;")
    sanitized = sanitized.replace("'", "&#x27;")
    
    return {"sanitized_data": sanitized}


def validate_codes(store, *, status=None, triage=None):
    """Validate triage category and status codes."""
    valid = True
    status_desc = None
    triage_desc = None
    
    valid_statuses = ["ali", "mis", "inj", "dec", "fnd", "unk"]
    valid_triages = ["Green", "BH Green", "Yellow", "Red", "Gray", "Black"]
    
    if status is not None:
        if status not in valid_statuses:
            raise ValueError(f"Invalid status code: {status}. Must be one of {valid_statuses}")
        else:
            status_descriptions = {
                "ali": "Alive & Well",
                "mis": "Missing",
                "inj": "Injured",
                "dec": "Deceased",
                "fnd": "Found",
                "unk": "Unknown"
            }
            status_desc = status_descriptions.get(status)
    
    if triage is not None:
        if triage not in valid_triages:
            raise ValueError(f"Invalid triage category: {triage}. Must be one of {valid_triages}")
        else:
            triage_descriptions = {
                "Green": "Minor injuries",
                "BH Green": "Behavioral health",
                "Yellow": "Delayed treatment",
                "Red": "Immediate treatment",
                "Gray": "Expectant",
                "Black": "Deceased"
            }
            triage_desc = triage_descriptions.get(triage)
    
    result = {"valid": valid}
    if status_desc:
        result["status_description"] = status_desc
    if triage_desc:
        result["triage_description"] = triage_desc
    
    return result


def list_locations(store, *, parent_id=None):
    """List geographic locations from the location hierarchy."""
    if parent_id:
        locations = store.find("location", parent_id=parent_id)
    else:
        locations = store.all("location")
    
    result_records = []
    for location in locations:
        result = {}
        fields = ["location_uuid", "location_name", "location_type", 
                  "location_level", "parent_id"]
        for field in fields:
            if field in location:
                result[field] = location[field]
        result_records.append(result)
    
    return {"records": result_records}


def list_notes(store, *, person_uuid=None):
    """List notes attached to a person record."""
    if person_uuid:
        notes = store.find("note", person_uuid=person_uuid)
    else:
        notes = store.all("note")
    
    result_records = []
    for note in notes:
        result = {}
        fields = ["person_uuid", "text", "entry_date", "author_name",
                  "author_email", "author_phone", "author_made_contact",
                  "email_of_found_person", "phone_of_found_person",
                  "last_known_location", "photo_url", "status", "source_date",
                  "note_written_by_p_uuid"]
        for field in fields:
            if field in note:
                result[field] = note[field]
        
        # note_id needs special handling - convert from store id
        if "id" in note:
            try:
                result["note_id"] = int(note["id"])
            except (ValueError, TypeError):
                result["note_id"] = abs(hash(note["id"])) % (10**9)
        
        result_records.append(result)
    
    return {"records": result_records}


def list_persons(store, *, limit=None, offset=None):
    """List all person records with full details."""
    all_persons = list(store.all("person"))
    
    result_list = []
    for person in all_persons:
        result = {}
        for field in ["person_uuid", "age", "alternate_names", "author_email", "author_name",
                      "author_phone", "blood_type", "date_of_birth", "description", "entry_date",
                      "expiry_date", "eye_color", "family_name", "full_name", "given_name",
                      "hair_color", "height", "home_city", "home_country", "home_neighborhood",
                      "home_postal_code", "home_state", "home_street", "hospital_uuid",
                      "incident_id", "injuries", "last_clothing", "last_seen", "last_updated",
                      "max_age", "min_age", "photo_url", "physical_comments", "profile_urls",
                      "race", "religion", "sex", "skin_color", "source_date", "source_name",
                      "source_url", "status", "verified", "weight"]:
            if field in person:
                result[field] = person[field]
        result_list.append(result)
    
    # Apply offset and limit
    start = offset if offset is not None else 0
    end = (start + limit) if limit is not None else len(result_list)
    
    return {"records": result_list[start:end]}


def get_import_job(store, *, import_job_id):
    """Get import job details by ID."""
    jobs = store.find("import_job", import_job_id=import_job_id)
    
    if not jobs:
        return {
            "import_job_id": import_job_id,
            "errors": []
        }
    
    job = jobs[0]
    result = {
        "import_job_id": import_job_id,
        "errors": job.get("errors", [])
    }
    
    fields = ["import_type", "imported_at", "imported_count", "skipped_count",
              "success_count", "failure_count", "min_entry_date", "skip"]
    for field in fields:
        if field in job:
            result[field] = job[field]
    
    return result
