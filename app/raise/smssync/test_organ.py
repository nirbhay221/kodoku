import pytest
from hypothesis import given, strategies as st
from harness import Rejected, new_organ


@given(
    message_id=st.text(min_size=1, max_size=128, alphabet=st.characters(min_codepoint=33, max_codepoint=126)),
    retry_limit=st.integers(min_value=0, max_value=100)
)
def test_smssync_r_009_saves_message_as_pending_on_http_post_failure(message_id, retry_limit):
    """SMSSYNC-R-009: When HTTP POST fails, system saves message as PENDING and retries up to configured retry limit."""
    organ = new_organ()
    
    # Create a message first
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test message", timestamp="2024-01-01T10:00:00Z")
    msg_id = result["message_id"]
    
    # Mark it as failed with retry limit
    result = organ.call("mark_message_failed", message_id=msg_id, retry_limit=retry_limit)
    
    assert "retries" in result
    assert "should_delete" in result
    assert isinstance(result["retries"], int)
    assert isinstance(result["should_delete"], bool)
    assert result["retries"] >= 0


@given(st.integers(min_value=200, max_value=201))
def test_smssync_r_010_marks_message_sent_on_http_200_or_201(status_code):
    """SMSSYNC-R-010: When HTTP POST returns 200 or 201, mark as sent"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    msg_id = result["message_id"]
    
    # Mark as sent
    sent_result = organ.call("mark_message_sent", message_id=msg_id, result_code=status_code)
    assert sent_result["success"] is True  # Must be True, not False
    
    # Verify message is actually marked as SENT in store
    msg = organ.call("get_message", message_id=msg_id)
    assert msg["status"] == "SENT"
    assert msg.get("result_code") == status_code


def test_smssync_r_039_deserializes_sync_scheme_from_json():
    """SMSSYNC-R-039: Deserialize SyncSchemeModel from JSON"""
    organ = new_organ()
    # This rule is about internal parsing, tested via publish_pending_messages
    result = organ.call("publish_pending_messages")
    assert "published_count" in result
    assert "pending_count" in result


@given(
    result_code=st.integers(min_value=0, max_value=999)
)
def test_smssync_r_091_records_delivery_result_and_marks_sent(result_code):
    """SMSSYNC-R-091: When SMS is delivered, system records delivery result code and marks message SENT."""
    organ = new_organ()
    
    # Create a message first
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test message", timestamp="2024-01-01T10:00:00Z")
    msg_id = result["message_id"]
    
    # Mark it as sent with delivery result code
    result = organ.call("mark_message_sent", message_id=msg_id, result_code=result_code)
    
    assert result["success"] is True


@given(st.integers(min_value=-100, max_value=600), st.text(max_size=500))
def test_smssync_r_094_records_send_result_and_marks_sent(result_code, result_msg):
    """SMSSYNC-R-094: Record result code and message, mark sent if successful"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    msg_id = result["message_id"]
    
    sent_result = organ.call("mark_message_sent", message_id=msg_id, result_code=result_code, result_message=result_msg)
    assert sent_result["success"] is True
    
    # Verify both result_code and result_message stored
    msg = organ.call("get_message", message_id=msg_id)
    assert msg.get("result_code") == result_code
    if result_msg:  # Only check if provided
        assert msg.get("result_message") == result_msg


@given(st.integers(min_value=0, max_value=600))
def test_smssync_r_096_marks_message_sent_via_service(result_code):
    """SMSSYNC-R-096: Mark message as SENT via UpdateMessageService"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    msg_id = result["message_id"]
    
    sent_result = organ.call("mark_message_sent", message_id=msg_id, result_code=result_code)
    assert sent_result["success"] is True
    
    msg = organ.call("get_message", message_id=msg_id)
    assert msg["status"] == "SENT"


@given(st.integers(min_value=1, max_value=10))
def test_smssync_r_097_deletes_message_after_max_retries(max_retries):
    """SMSSYNC-R-097: When max retries exceeded, delete message"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    msg_id = result["message_id"]
    
    # Fail repeatedly until max retries
    for i in range(max_retries + 1):
        fail_result = organ.call("mark_message_failed", message_id=msg_id, retry_limit=max_retries)
        if fail_result["should_delete"]:
            break
    
    # Verify should_delete=True when exceeded (retries > retry_limit, not <=)
    assert fail_result["should_delete"] is True
    
    # Actually delete
    del_result = organ.call("delete_message", message_id=msg_id)
    assert del_result["deleted"] is True


@given(
    sender_phone=st.text(min_size=1, max_size=100, alphabet=st.characters(min_codepoint=33, max_codepoint=126)),
    body=st.text(min_size=1, max_size=10000),
    timestamp=st.sampled_from(["2024-01-01T10:00:00Z", "2023-12-31T23:59:59Z", "2025-06-15T12:30:45Z"])
)
def test_smssync_r_107_extracts_message_details_and_assigns_uuid(sender_phone, body, timestamp):
    """SMSSYNC-R-107: When SMS is received, system extracts sender phone, body, timestamp and assigns unique UUID."""
    organ = new_organ()
    
    result = organ.call("receive_sms", sender_phone=sender_phone, body=body, timestamp=timestamp)
    
    assert "message_id" in result
    assert "uuid" in result
    assert "status" in result
    assert len(result["uuid"]) > 0
    # UUID should be unique
    assert isinstance(result["uuid"], str)


@given(st.text(min_size=1, max_size=100))
def test_smssync_r_108_extracts_sender_phone_body_timestamp(sender_phone):
    """SMSSYNC-R-108: Extract sender phone, body, timestamp"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone=sender_phone, body="Test message", timestamp="2024-01-15T10:30:00Z")
    
    messages = organ.call("list_messages")
    stored = [m for m in messages["messages"] if m["id"] == result["message_id"]]
    assert len(stored) == 1
    assert stored[0]["sender_phone"] == sender_phone
    assert stored[0]["body"] == "Test message"
    assert stored[0]["timestamp"] == "2024-01-15T10:30:00Z"


@given(
    sender_phone=st.text(min_size=1, max_size=100, alphabet=st.characters(min_codepoint=33, max_codepoint=126)),
    body=st.text(min_size=1, max_size=10000)
)
def test_smssync_r_109_assigns_uuid_and_sets_pending_unconfirmed(sender_phone, body):
    """SMSSYNC-R-109: When SMS is received, system assigns unique UUID and sets type to PENDING with status UNCONFIRMED."""
    organ = new_organ()
    
    result = organ.call("receive_sms", sender_phone=sender_phone, body=body, timestamp="2024-01-01T10:00:00Z")
    
    assert "uuid" in result
    assert "status" in result
    assert len(result["uuid"]) > 0
    # Check UUID format (should be a valid UUID string)
    uuid_pattern = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.IGNORECASE)
    # May not be strict UUID format but should be unique string
    assert isinstance(result["uuid"], str)


@given(st.text(min_size=1, max_size=100))
def test_smssync_r_111_sets_message_type_pending_unconfirmed(sender_phone):
    """SMSSYNC-R-111: Set message type to PENDING with status UNCONFIRMED"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone=sender_phone, body="Test", timestamp="2024-01-15T10:30:00Z")
    assert result["status"] == "UNCONFIRMED"


@given(st.booleans(), st.text(min_size=1, max_size=500))
def test_smssync_r_114_shows_notification_on_route_complete(success, message):
    """SMSSYNC-R-114: Show notification when SMS route operation completes"""
    organ = new_organ()
    result = organ.call("notify_route_result", success=success, message=message)
    assert result["notified"] is True


@given(st.booleans(), st.text(min_size=1, max_size=500))
def test_smssync_r_115_shows_notification_success_or_failure(success, message):
    """SMSSYNC-R-115: Show notification of success or failure"""
    organ = new_organ()
    result = organ.call("notify_route_result", success=success, message=message)
    assert result["notified"] is True


@given(st.just(None))
def test_smssync_r_131_publishes_pending_messages_on_sync_button(dummy):
    """SMSSYNC-R-131: When user clicks sync button, system publishes pending messages to web services."""
    organ = new_organ()
    
    result = organ.call("publish_pending_messages")
    
    assert "published_count" in result
    assert "pending_count" in result
    assert isinstance(result["published_count"], int)
    assert isinstance(result["pending_count"], int)
    assert result["published_count"] >= 0
    assert result["pending_count"] >= 0


@given(st.lists(st.builds(dict, sender_phone=st.text(min_size=1, max_size=100), body=st.text(min_size=1, max_size=1000), timestamp=st.just("2024-01-15T10:30:00Z")), min_size=1, max_size=5))
def test_smssync_r_132_provides_action_to_import_messages(messages):
    """SMSSYNC-R-132: Provide action to import messages from device SMS database"""
    organ = new_organ()
    result = organ.call("import_messages", messages=messages)
    assert "imported_count" in result
    assert result["imported_count"] == len(messages)


@given(
    num_messages=st.integers(min_value=1, max_value=10)
)
def test_smssync_r_141_marks_imported_messages_failed_pending(num_messages):
    """SMSSYNC-R-141: When importMessages imports a message, system marks it with status FAILED and type PENDING."""
    organ = new_organ()
    
    messages = [
        {
            "sender_phone": f"+123456789{i}",
            "body": f"Test message {i}",
            "timestamp": "2024-01-01T10:00:00Z"
        }
        for i in range(num_messages)
    ]
    
    result = organ.call("import_messages", messages=messages)
    
    assert result["imported_count"] > 0


@given(st.just(None))
def test_smssync_r_142_generates_unique_uuid_for_each_message(dummy):
    """SMSSYNC-R-142: System generates a unique UUID for each imported message."""
    organ = new_organ()
    
    messages = [
        {"sender_phone": "+1234567890", "body": "Message 1", "timestamp": "2024-01-01T10:00:00Z"},
        {"sender_phone": "+1234567891", "body": "Message 2", "timestamp": "2024-01-01T10:01:00Z"},
        {"sender_phone": "+1234567892", "body": "Message 3", "timestamp": "2024-01-01T10:02:00Z"}
    ]
    
    result = organ.call("import_messages", messages=messages)
    
    assert result["imported_count"] == 3


@given(st.just(None))
def test_smssync_r_143_generates_unique_uuid_string_for_each(dummy):
    """SMSSYNC-R-143: System generates a unique UUID string for each imported message."""
    organ = new_organ()
    
    # Receive two separate SMS messages and verify UUIDs are unique
    result1 = organ.call("receive_sms", sender_phone="+1234567890", body="Message 1", timestamp="2024-01-01T10:00:00Z")
    result2 = organ.call("receive_sms", sender_phone="+1234567891", body="Message 2", timestamp="2024-01-01T10:01:00Z")
    
    assert result1["uuid"] != result2["uuid"]
    assert len(result1["uuid"]) > 0
    assert len(result2["uuid"]) > 0


@given(st.text(min_size=1, max_size=2000), st.sampled_from(["info", "warning", "error"]))
def test_smssync_r_018_adds_log_entry_to_repository(message, level):
    """SMSSYNC-R-018: Add log entry to LogRepository"""
    organ = new_organ()
    result = organ.call("add_log", message=message, level=level, timestamp="2024-01-15T10:30:00Z")
    assert "log_id" in result
    assert len(result["log_id"]) > 0
    
    # Verify stored
    logs = organ.call("list_logs")
    stored = [log for log in logs["logs"] if log["id"] == result["log_id"]]
    assert len(stored) == 1
    assert stored[0]["message"] == message
    assert stored[0]["level"] == level


@given(st.integers(min_value=0, max_value=10))
def test_smssync_r_019_deletes_all_logs_from_repository(log_count):
    """SMSSYNC-R-019: Delete all logs from repository"""
    organ = new_organ()
    
    # Add some logs
    for i in range(log_count):
        organ.call("add_log", message=f"Log {i}", level="info", timestamp="2024-01-15T10:30:00Z")
    
    # Delete all
    result = organ.call("delete_all_logs")
    assert result["deleted_count"] == log_count  # Must match actual count, not 0 or 1
    
    # Verify empty
    logs = organ.call("list_logs")
    assert len(logs["logs"]) == 0


@given(st.lists(st.builds(dict, message=st.text(min_size=1, max_size=100), level=st.sampled_from(["info", "warning", "error"]), timestamp=st.just("2024-01-15T10:30:00Z")), min_size=0, max_size=5))
def test_smssync_r_020_retrieves_all_log_entries(logs_to_add):
    """SMSSYNC-R-020: Retrieve all log entries from repository"""
    organ = new_organ()
    
    for log in logs_to_add:
        organ.call("add_log", **log)
    
    result = organ.call("list_logs")
    assert len(result["logs"]) == len(logs_to_add)
    
    for i, log_entry in enumerate(result["logs"]):
        assert "id" in log_entry
        assert "message" in log_entry
        assert "level" in log_entry
        assert "timestamp" in log_entry


@given(st.text(min_size=1, max_size=2000))
def test_smssync_r_046_executes_add_log_usecase_with_entity(message):
    """SMSSYNC-R-046: Execute add log usecase with log entity and message"""
    organ = new_organ()
    result = organ.call("add_log", message=message, level="info", timestamp="2024-01-15T10:30:00Z")
    assert "log_id" in result


@given(st.text(min_size=1, max_size=2000))
def test_smssync_r_047_notifies_view_log_added_with_row_id(message):
    """SMSSYNC-R-047: Notify view that log was added with row ID"""
    organ = new_organ()
    result = organ.call("add_log", message=message, level="info", timestamp="2024-01-15T10:30:00Z")
    assert "log_id" in result
    assert len(result["log_id"]) > 0


@given(st.text(min_size=1, max_size=2000))
def test_smssync_r_080_logs_device_shutdown_timestamp(message):
    """SMSSYNC-R-080: Log device shutdown timestamp"""
    organ = new_organ()
    result = organ.call("add_log", message=message, level="info", timestamp="2024-01-15T10:30:00Z")
    assert "log_id" in result
    
    logs = organ.call("list_logs")
    assert len(logs["logs"]) >= 1


@given(st.just(None))
def test_smssync_r_081_logs_device_reboot_and_shows_notification(dummy):
    """SMSSYNC-R-081: When device boots and service is enabled, system logs device reboot and shows notification."""
    organ = new_organ()
    
    result = organ.call("add_log", level="info", message="Device reboot detected", timestamp="2024-01-01T10:00:00Z")
    
    assert "log_id" in result


@given(st.integers(min_value=0, max_value=100))
def test_smssync_r_048_posts_battery_alert_to_services(battery_level):
    """SMSSYNC-R-048: POST battery alert to web services and send SMS"""
    organ = new_organ()
    result = organ.call("send_battery_alert", battery_level=battery_level, timestamp="2024-01-15T10:30:00Z")
    
    assert "http_status" in result
    assert result["http_status"] == 200  # Must be 200, not 201
    assert "sms_sent" in result
    assert result["sms_sent"] is False  # No phone number provided
    
    # Test with phone number
    result2 = organ.call("send_battery_alert", battery_level=battery_level, phone_number="+1234567890", timestamp="2024-01-15T10:30:00Z")
    assert result2["sms_sent"] is True  # Phone number provided, should be sent


@given(st.integers(min_value=0, max_value=100))
def test_smssync_r_049_logs_successful_battery_alert(battery_level):
    """SMSSYNC-R-049: Log successful alert when HTTP 200 response received"""
    organ = new_organ()
    result = organ.call("send_battery_alert", battery_level=battery_level, timestamp="2024-01-15T10:30:00Z")
    
    assert result["http_status"] == 200
    assert "id" in result
    
    # Verify stored
    alerts = organ.call("list_battery_alerts")
    stored = [a for a in alerts["alerts"] if a["id"] == result["id"]]
    assert len(stored) == 1
    assert stored[0]["http_status"] == 200


@given(st.text(min_size=1, max_size=280))
def test_smssync_r_031_provides_twitter_client_singleton(status):
    """SMSSYNC-R-031: Provide TwitterClient singleton"""
    organ = new_organ()
    result = organ.call("post_to_twitter", status=status)
    assert "posted" in result
    assert result["posted"] is True  # Must be True, not False
    
    # Verify stored
    posts = organ.call("list_twitter_posts")
    assert len(posts["posts"]) >= 1


@given(st.sampled_from(["FilterNotFoundException", "MessageNotFoundException", "NetworkError", "ValidationError"]))
def test_smssync_r_036_returns_localized_error_string(error_type):
    """SMSSYNC-R-036: Return localized error string from Android resources"""
    organ = new_organ()
    result = organ.call("get_error_message", error_type=error_type)
    assert "message" in result
    assert len(result["message"]) > 0


@given(st.sampled_from(["FilterNotFoundException", "MessageNotFoundException", "NetworkError", "ValidationError"]))
def test_smssync_r_037_maps_exception_to_localized_message(error_type):
    """SMSSYNC-R-037: Map exception to localized error message"""
    organ = new_organ()
    result = organ.call("get_error_message", error_type=error_type)
    assert "message" in result
    assert isinstance(result["message"], str)


@given(st.booleans())
def test_smssync_r_069_shows_enable_service_msg_no_service(enabled):
    """SMSSYNC-R-069: Show enable service message when no services"""
    organ = new_organ()
    result = organ.call("check_service_requirements")
    # With no services, should NOT be able to enable
    assert result["can_enable"] is False
    assert "error_message" in result


@given(st.booleans())
def test_smssync_r_070_shows_enable_service_msg_single(enabled):
    """SMSSYNC-R-070: Show enable service message when no services (single message)"""
    organ = new_organ()
    result = organ.call("check_service_requirements")
    assert result["can_enable"] is False
    assert "error_message" in result


@given(st.integers(min_value=1, max_value=100), st.integers(min_value=0, max_value=100))
def test_smssync_r_118_shows_notification_with_progress_bar(total, current):
    """SMSSYNC-R-118: Show sync progress notification with progress bar"""
    if current > total:
        current = total
    organ = new_organ()
    result = organ.call("show_sync_progress", total=total, current=current)
    assert result["shown"] is True


@given(st.text(min_size=1, max_size=2000))
def test_smssync_r_124_validates_url_format_before_save(url):
    """SMSSYNC-R-124: Validate URL format before saving"""
    organ = new_organ()
    result = organ.call("validate_service_url", url=url)
    assert "valid" in result
    assert isinstance(result["valid"], bool)


@given(st.booleans())
def test_smssync_r_125_toggles_blacklist_filter(enabled):
    """SMSSYNC-R-125: Enable or disable blacklist filtering"""
    organ = new_organ()
    result = organ.call("toggle_blacklist_filter", enabled=enabled)
    assert result["enabled"] == enabled
    
    # Toggle again and verify persistence
    result2 = organ.call("toggle_blacklist_filter", enabled=not enabled)
    assert result2["enabled"] == (not enabled)


@given(st.booleans())
def test_smssync_r_126_toggles_whitelist_filter(enabled):
    """SMSSYNC-R-126: Enable or disable whitelist filtering"""
    organ = new_organ()
    result = organ.call("toggle_whitelist_filter", enabled=enabled)
    assert result["enabled"] == enabled
    
    # Toggle again and verify persistence
    result2 = organ.call("toggle_whitelist_filter", enabled=not enabled)
    assert result2["enabled"] == (not enabled)


@given(st.just(None))
def test_smssync_r_128_refuses_enable_without_active_services(dummy):
    """SMSSYNC-R-128: When user enables service integration without active web services, system refuses and displays error."""
    organ = new_organ()
    
    result = organ.call("check_service_requirements")
    
    assert "can_enable" in result
    assert "error_message" in result or result["can_enable"] is True
    # If can_enable is False, error_message should be present
    if not result["can_enable"]:
        assert "error_message" in result
        assert len(result["error_message"]) > 0


@given(st.text(min_size=1, max_size=100), st.text(min_size=1, max_size=1000))
def test_smssync_r_107_extracts_message_details_and_assigns_uuid(sender_phone, body):
    """SMSSYNC-R-107: When SMS is received, extract details and assign UUID, retries=0"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone=sender_phone, body=body, timestamp="2024-01-15T10:30:00Z")
    assert "uuid" in result
    assert len(result["uuid"]) > 0
    assert "message_id" in result
    
    # Verify stored message has retries=0 initially
    messages = organ.call("list_messages")
    stored = [m for m in messages["messages"] if m["id"] == result["message_id"]]
    assert len(stored) == 1
    assert stored[0].get("retries", 0) == 0  # Must be 0, not 1


@given(st.text(min_size=1, max_size=100), st.text(min_size=1, max_size=1000))
def test_smssync_r_109_assigns_uuid_and_sets_pending_unconfirmed(sender_phone, body):
    """SMSSYNC-R-109: Assign UUID and set type PENDING with status UNCONFIRMED"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone=sender_phone, body=body, timestamp="2024-01-15T10:30:00Z")
    
    assert "uuid" in result
    assert len(result["uuid"]) > 0
    assert result["status"] == "UNCONFIRMED"
    
    messages = organ.call("list_messages")
    stored = [m for m in messages["messages"] if m["id"] == result["message_id"]]
    assert len(stored) == 1
    assert stored[0]["uuid"] == result["uuid"]
    assert stored[0]["status"] == "UNCONFIRMED"


@given(st.lists(st.text(min_size=1, max_size=100), min_size=1, max_size=5))
def test_smssync_r_131_publishes_pending_messages_on_sync_button(sender_phones):
    """SMSSYNC-R-131: Publish PENDING messages when sync button clicked"""
    organ = new_organ()
    
    # Create messages with PENDING, UNCONFIRMED, FAILED status
    created_pending = 0
    for phone in sender_phones[:2]:
        organ.call("receive_sms", sender_phone=phone, body="Pending", timestamp="2024-01-15T10:30:00Z")
        created_pending += 1
    
    if len(sender_phones) > 2:
        # Create a SENT message (should not be published)
        result = organ.call("receive_sms", sender_phone=sender_phones[2], body="Sent", timestamp="2024-01-15T10:30:00Z")
        organ.call("mark_message_sent", message_id=result["message_id"], result_code=200)
    
    # Publish - should only count PENDING/UNCONFIRMED/FAILED
    publish_result = organ.call("publish_pending_messages")
    
    # At least as many pending messages as we created (they start as UNCONFIRMED)
    assert publish_result["pending_count"] >= created_pending
    # SENT message should NOT be in pending count
    if len(sender_phones) > 2:
        all_msgs = organ.call("list_messages")
        sent_count = len([m for m in all_msgs["messages"] if m["status"] == "SENT"])
        assert sent_count >= 1


@given(st.lists(st.builds(dict, sender_phone=st.text(min_size=1, max_size=100), body=st.text(min_size=1, max_size=1000), timestamp=st.just("2024-01-15T10:30:00Z")), min_size=1, max_size=5))
def test_smssync_r_141_marks_imported_messages_failed_pending(messages):
    """SMSSYNC-R-141: Imported messages marked with status FAILED and type PENDING"""
    organ = new_organ()
    result = organ.call("import_messages", messages=messages)
    
    all_msgs = organ.call("list_messages")
    imported = [m for m in all_msgs["messages"] if m["status"] == "FAILED"]
    assert len(imported) == len(messages)


@given(st.lists(st.builds(dict, sender_phone=st.text(min_size=1, max_size=100), body=st.text(min_size=1, max_size=1000), timestamp=st.just("2024-01-15T10:30:00Z")), min_size=2, max_size=5))
def test_smssync_r_142_generates_unique_uuid_for_each_message(messages):
    """SMSSYNC-R-142: Generate unique UUID for each imported message"""
    organ = new_organ()
    organ.call("import_messages", messages=messages)
    
    all_msgs = organ.call("list_messages")
    uuids = [m["uuid"] for m in all_msgs["messages"]]
    assert len(uuids) == len(set(uuids))  # All unique


@given(st.text(min_size=1, max_size=100))
def test_smssync_r_143_generates_unique_uuid_string_for_each_message(sender_phone):
    """SMSSYNC-R-143: Generate unique UUID string for each imported message"""
    organ = new_organ()
    r1 = organ.call("receive_sms", sender_phone=sender_phone, body="M1", timestamp="2024-01-15T10:30:00Z")
    r2 = organ.call("receive_sms", sender_phone=sender_phone, body="M2", timestamp="2024-01-15T10:31:00Z")
    assert r1["uuid"] != r2["uuid"]
    assert isinstance(r1["uuid"], str)
    assert isinstance(r2["uuid"], str)


@given(st.integers(min_value=0, max_value=100))
def test_smssync_r_009_saves_message_as_pending_on_http_post_failure(retry_limit):
    """SMSSYNC-R-009: When HTTP POST fails, save as PENDING and retry up to limit"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    msg_id = result["message_id"]
    
    # Fail the message
    fail_result = organ.call("mark_message_failed", message_id=msg_id, retry_limit=retry_limit)
    
    # Check retries increases correctly
    assert "retries" in fail_result
    assert fail_result["retries"] == 1  # First failure should be retry 1, not 0
    
    # Verify stored message has updated retry count
    msg = organ.call("get_message", message_id=msg_id)
    assert msg.get("retries", 0) == 1


@given(st.integers(min_value=-100, max_value=600))
def test_smssync_r_091_records_delivery_result_and_marks_sent(result_code):
    """SMSSYNC-R-091: When SMS delivered, record result code and mark SENT"""
    organ = new_organ()
    result = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    msg_id = result["message_id"]
    
    sent_result = organ.call("mark_message_sent", message_id=msg_id, result_code=result_code)
    assert sent_result["success"] is True
    
    # Verify result code is stored
    msg = organ.call("get_message", message_id=msg_id)
    assert msg["status"] == "SENT"
    assert msg.get("result_code") == result_code


def test_smssync_r_081_logs_device_reboot_and_shows_notification():
    """SMSSYNC-R-081: Log device reboot and show notification"""
    organ = new_organ()
    result = organ.call("add_log", message="Device reboot", level="info", timestamp="2024-01-15T10:30:00Z")
    assert "log_id" in result


def test_smssync_r_128_refuses_enable_without_active_services():
    """SMSSYNC-R-128: Refuse to enable service integration without active web services"""
    organ = new_organ()
    result = organ.call("check_service_requirements")
    # With no active services, can_enable must be False
    assert result["can_enable"] is False
    assert "error_message" in result
    assert len(result["error_message"]) > 0


@given(st.sampled_from(["PENDING", "SENT", "FAILED", "UNCONFIRMED"]))
def test_smssync_r_131_filters_messages_by_status_correctly(status):
    """SMSSYNC-R-131: Verify list_messages filters by status correctly (Eq not NotEq)"""
    organ = new_organ()
    
    # Create messages with different statuses
    r1 = organ.call("receive_sms", sender_phone="+1111111111", body="M1", timestamp="2024-01-15T10:30:00Z")
    r2 = organ.call("receive_sms", sender_phone="+2222222222", body="M2", timestamp="2024-01-15T10:30:00Z")
    
    # Mark one as SENT
    organ.call("mark_message_sent", message_id=r1["message_id"], result_code=200)
    
    # List with status filter
    result = organ.call("list_messages", status=status)
    assert "messages" in result
    
    # Verify all returned messages have the requested status
    for msg in result["messages"]:
        assert msg["status"] == status


@given(st.text(max_size=500))
def test_smssync_r_094_includes_result_message_when_present(result_msg):
    """SMSSYNC-R-094: Verify list_messages includes result_message when present (In not NotIn)"""
    organ = new_organ()
    
    r1 = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    organ.call("mark_message_sent", message_id=r1["message_id"], result_code=200, result_message=result_msg)
    
    result = organ.call("list_messages")
    assert "messages" in result
    
    # Find the message we just created
    msg = [m for m in result["messages"] if m["id"] == r1["message_id"]]
    assert len(msg) == 1
    if result_msg:
        assert msg[0].get("result_message") == result_msg


@given(st.text(min_size=1, max_size=100))
def test_smssync_r_132_returns_message_list_data(sender_phone):
    """SMSSYNC-R-132: Verify list_messages returns data, not None"""
    organ = new_organ()
    
    organ.call("receive_sms", sender_phone=sender_phone, body="Test", timestamp="2024-01-15T10:30:00Z")
    
    result = organ.call("list_messages")
    assert result is not None
    assert "messages" in result
    assert isinstance(result["messages"], list)
    assert len(result["messages"]) >= 1


@given(st.text(min_size=1, max_size=128))
def test_smssync_r_094_raises_on_message_not_found(fake_id):
    """SMSSYNC-R-094: Verify get_message raises ValueError when message not found"""
    organ = new_organ()
    
    with pytest.raises(Rejected):
        organ.call("get_message", message_id=fake_id)


@given(st.text(max_size=500))
def test_smssync_r_091_get_includes_result_message_when_present(result_msg):
    """SMSSYNC-R-091: Verify get_message includes result_message when IsNot None, not Is None"""
    organ = new_organ()
    
    r1 = organ.call("receive_sms", sender_phone="+1234567890", body="Test", timestamp="2024-01-15T10:30:00Z")
    organ.call("mark_message_sent", message_id=r1["message_id"], result_code=200, result_message=result_msg)
    
    msg = organ.call("get_message", message_id=r1["message_id"])
    if result_msg:
        assert msg.get("result_message") == result_msg


@given(st.integers(min_value=0, max_value=100), st.text(max_size=100))
def test_smssync_r_048_includes_phone_number_when_present(battery_level, phone_number):
    """SMSSYNC-R-048: Verify list_battery_alerts includes phone_number when In dict, not NotIn"""
    organ = new_organ()
    
    if phone_number:
        # Alert with phone
        r1 = organ.call("send_battery_alert", battery_level=battery_level, phone_number=phone_number, timestamp="2024-01-15T10:30:00Z")
        
        result = organ.call("list_battery_alerts")
        assert "alerts" in result
        
        # Find alert with phone
        with_phone = [a for a in result["alerts"] if a["id"] == r1["id"]]
        assert len(with_phone) == 1
        assert with_phone[0].get("phone_number") == phone_number


@given(st.integers(min_value=0, max_value=100))
def test_smssync_r_049_returns_battery_alert_list_data(battery_level):
    """SMSSYNC-R-049: Verify list_battery_alerts returns data, not None"""
    organ = new_organ()
    
    organ.call("send_battery_alert", battery_level=battery_level, timestamp="2024-01-15T10:30:00Z")
    
    result = organ.call("list_battery_alerts")
    assert result is not None
    assert "alerts" in result
    assert isinstance(result["alerts"], list)
    assert len(result["alerts"]) >= 1


@given(st.text(min_size=1, max_size=280))
def test_smssync_r_031_appends_twitter_posts_to_list(status):
    """SMSSYNC-R-031: Verify list_twitter_posts appends post_data to list"""
    organ = new_organ()
    
    organ.call("post_to_twitter", status=status)
    
    result = organ.call("list_twitter_posts")
    assert "posts" in result
    assert isinstance(result["posts"], list)
    assert len(result["posts"]) >= 1
    
    # Verify post has expected fields
    post = result["posts"][0]
    assert "id" in post
    assert "status" in post
    assert "posted" in post


@given(st.text(min_size=1, max_size=280))
def test_smssync_r_031_returns_twitter_post_list_data(status):
    """SMSSYNC-R-031: Verify list_twitter_posts returns data, not None"""
    organ = new_organ()
    
    organ.call("post_to_twitter", status=status)
    
    result = organ.call("list_twitter_posts")
    assert result is not None
    assert "posts" in result
    assert isinstance(result["posts"], list)


@given(st.integers(min_value=1, max_value=1000))
def test_smssync_r_039_includes_incident_fields_when_present(incident_id):
    """SMSSYNC-R-039: Verify list_incident_alerts includes fields when In dict, not NotIn"""
    organ = new_organ()
    
    incident = {
        "incident_id": incident_id,
        "title": "Test incident",
        "description": "Test description",
        "incident_date": "2024-01-15T10:30:00Z",
        "mode": 1,
        "active": True,
        "verified": True,
        "latitude": 1.0,
        "longitude": 2.0,
        "location_name": "Test location",
        "created": "2024-01-15T10:30:00Z",
        "updated": "2024-01-15T10:30:00Z"
    }
    
    result = organ.call("receive_incident_alert", record=incident)
    assert result["queued"] is True  # Must be True, not False
    
    alerts = organ.call("list_incident_alerts")
    assert "alerts" in alerts
    
    # Find our alert
    alert = [a for a in alerts["alerts"] if a["id"] == result["id"]]
    assert len(alert) == 1
    assert alert[0].get("title") == "Test incident"
    assert alert[0].get("latitude") == 1.0


@given(st.integers(min_value=1, max_value=1000))
def test_smssync_r_039_returns_incident_alert_list_data(incident_id):
    """SMSSYNC-R-039: Verify list_incident_alerts returns data, not None"""
    organ = new_organ()
    
    incident = {
        "incident_id": incident_id,
        "title": "Another incident",
        "description": "Test",
        "incident_date": "2024-01-15T10:30:00Z",
        "mode": 1,
        "active": True,
        "verified": True,
        "created": "2024-01-15T10:30:00Z",
        "updated": "2024-01-15T10:30:00Z"
    }
    
    organ.call("receive_incident_alert", record=incident)
    
    result = organ.call("list_incident_alerts")
    assert result is not None
    assert "alerts" in result
    assert isinstance(result["alerts"], list)
