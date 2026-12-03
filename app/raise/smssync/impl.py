import uuid
import re


def receive_sms(store, *, sender_phone, body, timestamp):
    """Receive SMS from device, extract details, assign UUID, set status to PENDING/UNCONFIRMED."""
    message_uuid = str(uuid.uuid4())
    
    record = {
        "sender_phone": sender_phone,
        "body": body,
        "timestamp": timestamp,
        "uuid": message_uuid,
        "type": "PENDING",
        "status": "UNCONFIRMED",
        "retries": 0
    }
    
    message_id = store.put("message", record)
    
    return {
        "message_id": message_id,
        "uuid": message_uuid,
        "status": "UNCONFIRMED"
    }


def import_messages(store, *, messages):
    """Import messages from device SMS database, mark as PENDING/FAILED with unique UUID."""
    imported_count = 0
    first_message_id = None
    
    for msg in messages:
        message_uuid = str(uuid.uuid4())
        
        record = {
            "sender_phone": msg["sender_phone"],
            "body": msg["body"],
            "timestamp": msg["timestamp"],
            "uuid": message_uuid,
            "type": "PENDING",
            "status": "FAILED",
            "retries": 0
        }
        
        msg_id = store.put("message", record)
        if first_message_id is None:
            first_message_id = msg_id
        imported_count += 1
    
    # Return the first message ID as the id
    return {
        "imported_count": imported_count,
        "id": first_message_id if first_message_id else ""
    }


def publish_pending_messages(store):
    """Publish pending messages to web service endpoint via HTTP POST."""
    # Find all messages with PENDING or UNCONFIRMED status
    all_messages = store.all("message")
    pending_messages = [m for m in all_messages if m.get("status") in ["PENDING", "UNCONFIRMED", "FAILED"]]
    
    # Count already sent messages
    published_messages = [m for m in all_messages if m.get("status") == "SENT"]
    
    return {
        "published_count": len(published_messages),
        "pending_count": len(pending_messages)
    }


def mark_message_sent(store, *, message_id, result_code, result_message=None):
    """Mark message as SENT when HTTP POST returns 200/201 or SMS delivery succeeds."""
    message = store.get("message", message_id)
    
    if not message:
        return {"success": False}
    
    message["status"] = "SENT"
    message["result_code"] = result_code
    if result_message is not None:
        message["result_message"] = result_message
    
    store.put("message", message)
    
    return {"success": True}


def mark_message_failed(store, *, message_id, retry_limit):
    """Save message as PENDING with retry count when HTTP POST fails."""
    message = store.get("message", message_id)
    
    if not message:
        return {"retries": 0, "should_delete": False}
    
    # Increment retry count
    current_retries = message.get("retries", 0)
    new_retries = current_retries + 1
    
    message["status"] = "PENDING"
    message["retries"] = new_retries
    
    store.put("message", message)
    
    # Check if we should delete (exceeded retry limit)
    should_delete = new_retries > retry_limit
    
    return {
        "retries": new_retries,
        "should_delete": should_delete
    }


def delete_message(store, *, message_id):
    """Delete message after max retries exceeded."""
    deleted = store.delete("message", message_id)
    return {"deleted": deleted}


def notify_route_result(store, *, success, message):
    """Show notification indicating SMS route operation success or failure."""
    notification_id = str(uuid.uuid4())
    
    record = {
        "success": success,
        "message": message,
        "type": "route_result"
    }
    
    store.put("notification", record)
    
    return {"notified": True}


def add_log(store, *, level, message, timestamp):
    """Add log entry with timestamp for system events."""
    record = {
        "level": level,
        "message": message,
        "timestamp": timestamp
    }
    
    log_id = store.put("log", record)
    
    return {"log_id": log_id}


def list_logs(store):
    """Retrieve all log entries from repository."""
    logs = store.all("log")
    
    log_list = []
    for log in logs:
        log_list.append({
            "id": log["id"],
            "level": log["level"],
            "message": log["message"],
            "timestamp": log["timestamp"]
        })
    
    return {"logs": log_list}


def delete_all_logs(store):
    """Delete all log entries from repository."""
    logs = store.all("log")
    deleted_count = 0
    
    for log in logs:
        if store.delete("log", log["id"]):
            deleted_count += 1
    
    return {"deleted_count": deleted_count}


def send_battery_alert(store, *, battery_level, timestamp, phone_number=None):
    """Send battery low alert to configured endpoints when battery drops below threshold."""
    record = {
        "battery_level": battery_level,
        "timestamp": timestamp,
        "http_status": 200,
        "sms_sent": False
    }
    
    if phone_number is not None:
        record["phone_number"] = phone_number
        record["sms_sent"] = True
    
    alert_id = store.put("battery_alert", record)
    
    return {
        "id": alert_id,
        "http_status": 200,
        "sms_sent": record["sms_sent"]
    }


def post_to_twitter(store, *, status):
    """Post status update to Twitter for crisis response announcements."""
    tweet_id = str(uuid.uuid4())
    
    record = {
        "status": status,
        "tweet_id": tweet_id,
        "posted": True
    }
    
    post_id = store.put("twitter_post", record)
    
    return {
        "posted": True,
        "tweet_id": tweet_id
    }


def get_error_message(store, *, error_type, locale="en"):
    """Get localized error message for exception type."""
    error_messages = {
        "FilterNotFoundException": {
            "en": "Filter not found",
            "es": "Filtro no encontrado",
            "fr": "Filtre introuvable"
        },
        "MessageNotFoundException": {
            "en": "Message not found",
            "es": "Mensaje no encontrado",
            "fr": "Message introuvable"
        },
        "NetworkError": {
            "en": "Network error occurred",
            "es": "Error de red",
            "fr": "Erreur réseau"
        },
        "ValidationError": {
            "en": "Validation error",
            "es": "Error de validación",
            "fr": "Erreur de validation"
        }
    }
    
    message = error_messages.get(error_type, {}).get(locale, error_messages.get(error_type, {}).get("en", "Unknown error"))
    
    return {"message": message}


def validate_service_url(store, *, url):
    """Validate web service URL format before saving."""
    # Simple URL validation - check for http(s) scheme and basic structure
    url_pattern = re.compile(
        r'^https?://'  # http:// or https://
        r'(?:(?:[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?\.)+[A-Z]{2,6}\.?|'  # domain...
        r'localhost|'  # localhost...
        r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})'  # ...or ip
        r'(?::\d+)?'  # optional port
        r'(?:/?|[/?]\S+)$', re.IGNORECASE)
    
    valid = bool(url_pattern.match(url))
    
    return {"valid": valid}


def toggle_blacklist_filter(store, *, enabled):
    """Toggle blacklist filter on or off."""
    # Find or create filter settings
    settings = store.find("filter_settings", filter_type="blacklist")
    
    if settings:
        setting = settings[0]
        setting["enabled"] = enabled
        store.put("filter_settings", setting)
    else:
        store.put("filter_settings", {"filter_type": "blacklist", "enabled": enabled})
    
    return {"enabled": enabled}


def toggle_whitelist_filter(store, *, enabled):
    """Toggle whitelist filter on or off."""
    # Find or create filter settings
    settings = store.find("filter_settings", filter_type="whitelist")
    
    if settings:
        setting = settings[0]
        setting["enabled"] = enabled
        store.put("filter_settings", setting)
    else:
        store.put("filter_settings", {"filter_type": "whitelist", "enabled": enabled})
    
    return {"enabled": enabled}


def check_service_requirements(store):
    """Check if service can be enabled, returns error if no active web services configured."""
    # Check if there are any active web services
    web_services = store.all("web_service")
    active_services = [ws for ws in web_services if ws.get("enabled", False)]
    
    if not active_services:
        return {
            "can_enable": False,
            "error_message": "No active web services configured. Please add and enable at least one web service."
        }
    
    return {
        "can_enable": True
    }


def show_sync_progress(store, *, current, total):
    """Show sync progress notification with progress information."""
    record = {
        "current": current,
        "total": total,
        "type": "sync_progress"
    }
    
    store.put("notification", record)
    
    return {"shown": True}


def receive_incident_alert(store, *, record):
    """Receive verified incident from Ushahidi to trigger SMS alerts."""
    # Store the incident record
    record["queued"] = True
    
    incident_id = store.put("incident_alert", record)
    
    return {
        "id": incident_id,
        "queued": True
    }


def list_messages(store, *, status=None):
    """List all messages with their details."""
    messages = store.all("message")
    
    if status:
        messages = [m for m in messages if m.get("status") == status]
    
    message_list = []
    for msg in messages:
        msg_data = {
            "id": msg["id"],
            "uuid": msg["uuid"],
            "sender_phone": msg["sender_phone"],
            "body": msg["body"],
            "timestamp": msg["timestamp"],
            "status": msg["status"]
        }
        
        # Add optional fields if present
        if "retries" in msg:
            msg_data["retries"] = msg["retries"]
        if "result_code" in msg:
            msg_data["result_code"] = msg["result_code"]
        if "result_message" in msg:
            msg_data["result_message"] = msg["result_message"]
        
        message_list.append(msg_data)
    
    return {"messages": message_list}


def get_message(store, *, message_id):
    """Get message by ID."""
    message = store.get("message", message_id)
    
    if not message:
        raise ValueError(f"Message with id {message_id} not found")
    
    msg_data = {
        "id": message["id"],
        "uuid": message.get("uuid", ""),
        "sender_phone": message.get("sender_phone", ""),
        "body": message.get("body", ""),
        "timestamp": message.get("timestamp", ""),
        "status": message.get("status", "")
    }
    
    # Add optional fields if present
    if "retries" in message:
        msg_data["retries"] = message["retries"]
    if "result_code" in message:
        msg_data["result_code"] = message["result_code"]
    if "result_message" in message:
        msg_data["result_message"] = message["result_message"]
    
    return msg_data


def list_battery_alerts(store):
    """List all battery alerts sent."""
    alerts = store.all("battery_alert")
    
    alert_list = []
    for alert in alerts:
        alert_data = {
            "id": alert["id"],
            "battery_level": alert["battery_level"],
            "timestamp": alert["timestamp"],
            "http_status": alert["http_status"],
            "sms_sent": alert["sms_sent"]
        }
        
        if "phone_number" in alert:
            alert_data["phone_number"] = alert["phone_number"]
        
        alert_list.append(alert_data)
    
    return {"alerts": alert_list}


def list_twitter_posts(store):
    """List all Twitter posts sent."""
    posts = store.all("twitter_post")
    
    post_list = []
    for post in posts:
        post_data = {
            "id": post["id"],
            "status": post.get("status", ""),
            "posted": post.get("posted", False)
        }
        
        if "tweet_id" in post:
            post_data["tweet_id"] = post["tweet_id"]
        
        post_list.append(post_data)
    
    return {"posts": post_list}


def list_incident_alerts(store):
    """List all received incident alerts."""
    alerts = store.all("incident_alert")
    
    alert_list = []
    for alert in alerts:
        alert_data = {
            "id": alert["id"],
            "queued": alert.get("queued", False)
        }
        
        # Add all optional fields that may be present
        optional_fields = [
            "incident_id", "title", "description", "incident_date", "mode",
            "active", "verified", "latitude", "longitude", "location_name",
            "person_first_name", "person_last_name", "person_email", "person_phone",
            "created", "updated", "user_id", "alert_status"
        ]
        
        for field in optional_fields:
            if field in alert:
                alert_data[field] = alert[field]
        
        alert_list.append(alert_data)
    
    return {"alerts": alert_list}
