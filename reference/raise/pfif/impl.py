"""PFIF 1.4 missing-person records and notes, written by hand from the spec (http://zesty.ca/pfif/1.4/).

Section numbers in comments are the spec's. This is the organ an AI-raised one has to beat.
"""

from datetime import datetime, timezone

DOMAIN = "kodoku.local"
FMT = "%Y-%m-%dT%H:%M:%SZ"
PERSON_FIELDS = (
    "author_name", "author_email", "author_phone", "source_name", "source_url", "full_name", "given_name",
    "family_name", "alternate_names", "description", "sex", "date_of_birth", "age", "home_street",
    "home_neighborhood", "home_city", "home_state", "home_postal_code", "home_country", "photo_url",
    "profile_urls", "expiry_date",
)
SEARCHED = (  # 4.1: searches should search over the identifying fields
    "full_name", "given_name", "family_name", "alternate_names", "description", "sex", "date_of_birth", "age",
    "home_street", "home_neighborhood", "home_city", "home_state", "home_postal_code", "home_country",
)
CURRENT = ("status", "author_made_contact", "email_of_found_person", "phone_of_found_person", "last_known_location")


def clock():
    return datetime.now(timezone.utc).strftime(FMT)


def check_time(value, field):
    if value is None:
        return
    try:
        exact = datetime.strptime(value, FMT).replace(tzinfo=timezone.utc).strftime(FMT) == value
    except ValueError:
        exact = False
    if not exact:
        raise ValueError(f"{field} must be a real UTC time written yyyy-mm-ddThh:mm:ssZ")


def check_text(value, field):
    if not (value or "").strip():
        raise ValueError(f"{field} must not be blank")


def check_age(value):
    if value is None:
        return
    parts = value.split("-")
    if not all(p.isdecimal() for p in parts) or len(parts) > 2 or int(parts[0]) > int(parts[-1]):
        raise ValueError("age must be a number or min-max")


def check_born(value):
    if value is None:
        return
    pattern = {4: "%Y", 7: "%Y-%m", 10: "%Y-%m-%d"}.get(len(value))
    if pattern is None:
        raise ValueError("date_of_birth must be yyyy, yyyy-mm or yyyy-mm-dd")
    datetime.strptime(value, pattern)


def stamp(store):
    """3.1: entry_date never decreases, even if the clock steps back."""
    last = store.get("Clock", "entry") or {"time": "", "seq": 0}
    now = max(clock(), last["time"])
    seq = last["seq"] + 1
    store.put("Clock", {"id": "entry", "time": now, "seq": seq})
    return now, seq


def expired(person):
    due = person.get("expiry_date")
    return due is not None and due <= clock()


def live_person(store, person_record_id):
    person = store.get("Person", person_record_id)
    if person is None:
        raise ValueError("no such person record")
    if expired(person):
        raise ValueError("this person record has expired")
    return person


def shown(person):
    if not expired(person):
        return {k: v for k, v in person.items() if k not in ("id", "seq")}
    # 3.3: only a placeholder stays visible
    keep = ("person_record_id", "expiry_date", "source_date", "entry_date")
    return {k: person[k] for k in keep}


def shown_note(note):
    return {k: v for k, v in note.items() if k not in ("id", "seq")}


def notes_of(store, person_record_id):
    notes = store.find("Note", person_record_id=person_record_id)
    return sorted(notes, key=lambda n: (n["source_date"], n["seq"]))


def erase(store, person, at, seq):
    """3.3: delete the contents and the notes, and leave the placeholder that spreads the deletion."""
    for note in notes_of(store, person["id"]):
        store.delete("Note", note["id"])
    store.put("Person", {"id": person["id"], "person_record_id": person["id"], "expiry_date": person["expiry_date"],
                         "source_date": at, "entry_date": at, "seq": seq, "erased": True})


def check_person(fields):
    for key in fields:
        if key not in PERSON_FIELDS:
            raise ValueError(f"{key} is not a person field")
    check_time(fields.get("expiry_date"), "expiry_date")
    check_age(fields.get("age"))
    check_born(fields.get("date_of_birth"))


def create_person(store, *, full_name, **fields):
    check_text(full_name, "full_name")
    check_person(fields)
    now, seq = stamp(store)
    key = f"{DOMAIN}/person.{seq}"
    store.put("Person", {**fields, "id": key, "person_record_id": key, "full_name": full_name,
                         "source_date": now, "entry_date": now, "seq": seq})
    return {"person_record_id": key, "source_date": now, "entry_date": now}


def update_person(store, *, person_record_id, **fields):
    person = live_person(store, person_record_id)
    if not person_record_id.startswith(f"{DOMAIN}/"):
        raise ValueError("a clone is changed only by its original repository")  # 3.2
    if not fields:
        raise ValueError("nothing to change")
    if "full_name" in fields:
        check_text(fields["full_name"], "full_name")
    check_person(fields)
    now, seq = stamp(store)
    store.put("Person", {**person, **fields, "source_date": now, "entry_date": now, "seq": seq})
    return {"person_record_id": person_record_id, "source_date": now, "entry_date": now}


def import_person(store, *, person_record_id, source_date, full_name=None, **fields):
    domain, slash, local = person_record_id.partition("/")
    if not slash or not local or not domain or domain != domain.lower() or not domain.isascii():
        raise ValueError("person_record_id must be a lower-case domain, a slash and a local id")
    if domain == DOMAIN:
        raise ValueError("records of this repository cannot be imported over")
    check_time(source_date, "source_date")
    check_person(fields)
    due = fields.get("expiry_date")
    gone = due is not None and due <= clock()
    if not gone:
        check_text(full_name, "full_name")
    have = store.get("Person", person_record_id)
    if have is not None and source_date <= have["source_date"]:
        return {"person_record_id": person_record_id, "kept": False}  # 3.2: the latest source_date wins
    now, seq = stamp(store)
    record = {**fields, "id": person_record_id, "person_record_id": person_record_id, "full_name": full_name,
              "source_date": source_date, "entry_date": now, "seq": seq}
    if gone:
        erase(store, record, now, seq)
    else:
        store.put("Person", record)
    return {"person_record_id": person_record_id, "kept": True}


def get_person(store, *, person_record_id):
    person = store.get("Person", person_record_id)
    if person is None:
        raise ValueError("no such person record")
    if expired(person):
        return {"person": shown(person), "notes": [], "current": {}}
    notes = notes_of(store, person_record_id)
    # 4.2: the newest note that fills a field holds its current value
    current = {}
    for note in notes:
        for field in CURRENT:
            if note.get(field):
                current[field] = note[field]
    return {"person": shown(person), "notes": [shown_note(n) for n in notes], "current": current}


def search_persons(store, *, query):
    words = query.casefold().split()
    if not words:
        raise ValueError("query must not be blank")
    found = []
    for person in store.all("Person"):
        if expired(person):
            continue
        hay = " ".join(str(person.get(f) or "") for f in SEARCHED).casefold()
        if all(w in hay for w in words):
            found.append(shown(person))
    return {"persons": found}


def list_persons(store, *, min_entry_date=None):
    check_time(min_entry_date, "min_entry_date")
    people = sorted(store.all("Person"), key=lambda p: (p["entry_date"], p["seq"]))
    since = min_entry_date or ""
    return {"persons": [shown(p) for p in people if p["entry_date"] >= since]}


def delete_person(store, *, person_record_id):
    person = live_person(store, person_record_id)
    if not person_record_id.startswith(f"{DOMAIN}/"):
        raise ValueError("a clone is deleted by its original repository")
    now, seq = stamp(store)
    erase(store, {**person, "expiry_date": now}, now, seq)
    return {"person_record_id": person_record_id, "expiry_date": now}


def expire_records(store):
    due = [p for p in store.all("Person") if expired(p) and not p.get("erased")]
    for person in due:
        now, seq = stamp(store)
        erase(store, person, now, seq)
    return {"erased": len(due)}


def add_note(store, *, person_record_id, author_name, text, source_date=None, linked_person_record_id=None, **fields):
    live_person(store, person_record_id)
    check_text(author_name, "author_name")
    check_text(text, "text")
    check_time(source_date, "source_date")
    if linked_person_record_id is not None:
        if linked_person_record_id == person_record_id:
            raise ValueError("a record cannot be linked to itself")
        live_person(store, linked_person_record_id)
        fields["linked_person_record_id"] = linked_person_record_id
    now, seq = stamp(store)
    key = f"{DOMAIN}/note.{seq}"
    store.put("Note", {**fields, "id": key, "note_record_id": key, "person_record_id": person_record_id,
                       "author_name": author_name, "text": text, "source_date": source_date or now,
                       "entry_date": now, "seq": seq})
    return {"note_record_id": key, "entry_date": now}


def get_note(store, *, note_record_id):
    note = store.get("Note", note_record_id)
    if note is None:
        raise ValueError("no such note")
    live_person(store, note["person_record_id"])
    return {"note": shown_note(note)}
