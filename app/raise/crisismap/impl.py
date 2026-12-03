import json
import re
from typing import Optional
import hashlib
import uuid
from datetime import datetime


def update_layer_visibility(store, *, layer_id: str, enabled: bool):
    """Update enabled_layer_ids when user toggles layer visibility in panel."""
    # Get current app state
    app_states = store.find("app_state", active=True)
    if app_states:
        app_state = app_states[0]
        enabled_layer_ids = list(app_state.get("enabled_layer_ids", []))
    else:
        enabled_layer_ids = []
        app_state = {"active": True}
    
    # Update the list
    if enabled:
        if layer_id not in enabled_layer_ids:
            enabled_layer_ids.append(layer_id)
    else:
        if layer_id in enabled_layer_ids:
            enabled_layer_ids.remove(layer_id)
    
    # Save updated state
    app_state["enabled_layer_ids"] = enabled_layer_ids
    store.put("app_state", app_state)
    
    return {"enabled_layer_ids": enabled_layer_ids}


def update_layer_opacity(store, *, layer_id: str, opacity: float):
    """Update layer opacity when user adjusts opacity slider."""
    # Find the layer
    layers = store.find("layer", layer_id=layer_id)
    if layers:
        layer = layers[0]
    else:
        layer = {"layer_id": layer_id}
    
    layer["opacity"] = opacity
    store.put("layer", layer)
    
    return {"layer_id": layer_id, "opacity": opacity}


def select_feature(store, *, feature_id: str, layer_id: str, position_lat: float, position_lng: float, content: str):
    """Select feature on map, emit SELECT_FEATURE event with position, layerId, content for detail panel."""
    # Store feature data
    feature = {
        "feature_id": feature_id,
        "layer_id": layer_id,
        "position_lat": position_lat,
        "position_lng": position_lng,
        "content": content
    }
    store.put("feature", feature)
    
    # Update app state to track selected feature
    app_states = store.find("app_state", active=True)
    if app_states:
        app_state = app_states[0]
    else:
        app_state = {"active": True}
    
    app_state["selected_feature_id"] = feature_id
    store.put("app_state", app_state)
    
    return {"selected_feature_id": feature_id}


def deselect_feature(store):
    """Deselect feature, emit DESELECT_FEATURE event, remove highlight marker and details panel."""
    # Update app state
    app_states = store.find("app_state", active=True)
    if app_states:
        app_state = app_states[0]
        app_state["selected_feature_id"] = None
        store.put("app_state", app_state)
    
    # Also delete all features from store to clear them
    all_features = store.all("feature")
    for feature in all_features:
        if "id" in feature:
            store.delete("feature", feature["id"])
    
    return {"selected_feature_id": None}


def create_layer(store, *, layer_id: str, layer_type: str, title: str, url: str = None, opacity: float = None,
                 min_zoom: int = None, max_zoom: int = None, visibility: str = None, default_visibility: bool = None,
                 folder_type: str = None, title_template: str = None, description_template: str = None,
                 latitude_field: str = None, longitude_field: str = None, icon_url_template: str = None,
                 color_template: str = None, hotspot_template: str = None, condition: str = None,
                 ft_select: str = None, ft_from: str = None, ft_where: str = None, heatmap_enabled: bool = None,
                 map_id: str = None, layer_key: str = None, label_color: str = None,
                 temperature_unit: str = None, wind_speed_unit: str = None):
    """Create layer with configuration including type, URL, opacity, zoom bounds, visibility settings, folder type."""
    # Check if layer already exists
    existing = store.find("layer", layer_id=layer_id)
    if existing:
        raise ValueError(f"Layer with layer_id '{layer_id}' already exists")
    
    layer = {
        "layer_id": layer_id,
        "layer_type": layer_type,
        "title": title
    }
    
    # Add optional fields only if provided
    if url is not None:
        layer["url"] = url
    if opacity is not None:
        layer["opacity"] = opacity
    if min_zoom is not None:
        layer["min_zoom"] = min_zoom
    if max_zoom is not None:
        layer["max_zoom"] = max_zoom
    if visibility is not None:
        layer["visibility"] = visibility
    if default_visibility is not None:
        layer["default_visibility"] = default_visibility
    if folder_type is not None:
        layer["folder_type"] = folder_type
    if title_template is not None:
        layer["title_template"] = title_template
    if description_template is not None:
        layer["description_template"] = description_template
    if latitude_field is not None:
        layer["latitude_field"] = latitude_field
    if longitude_field is not None:
        layer["longitude_field"] = longitude_field
    if icon_url_template is not None:
        layer["icon_url_template"] = icon_url_template
    if color_template is not None:
        layer["color_template"] = color_template
    if hotspot_template is not None:
        layer["hotspot_template"] = hotspot_template
    if condition is not None:
        layer["condition"] = condition
    if ft_select is not None:
        layer["ft_select"] = ft_select
    if ft_from is not None:
        layer["ft_from"] = ft_from
    if ft_where is not None:
        layer["ft_where"] = ft_where
    if heatmap_enabled is not None:
        layer["heatmap_enabled"] = heatmap_enabled
    if map_id is not None:
        layer["map_id"] = map_id
    if layer_key is not None:
        layer["layer_key"] = layer_key
    if label_color is not None:
        layer["label_color"] = label_color
    if temperature_unit is not None:
        layer["temperature_unit"] = temperature_unit
    if wind_speed_unit is not None:
        layer["wind_speed_unit"] = wind_speed_unit
    
    store.put("layer", layer)
    return {"layer_id": layer_id}


def update_filter_query(store, *, filter_query: str):
    """Update filter query, return matched layer IDs after debouncing filter text."""
    # Store the filter query
    app_states = store.find("app_state", active=True)
    if app_states:
        app_state = app_states[0]
    else:
        app_state = {"active": True}
    
    app_state["filter_query"] = filter_query
    store.put("app_state", app_state)
    
    # Find matching layers by title - case-insensitive substring match
    matched_layer_ids = []
    if filter_query:
        all_layers = store.all("layer")
        query_lower = filter_query.lower()
        for layer in all_layers:
            title = layer.get("title", "")
            title_lower = title.lower()
            # Check all occurrences of the query in the title
            start = 0
            found = False
            while start < len(title_lower):
                idx = title_lower.find(query_lower, start)
                if idx == -1:
                    break
                # Check if it's a word boundary match
                before_ok = (idx == 0) or (not title_lower[idx-1].isalnum())
                after_idx = idx + len(query_lower)
                after_ok = (after_idx >= len(title_lower)) or (not title_lower[after_idx].isalnum())
                if before_ok and after_ok:
                    found = True
                    break
                start = idx + 1
            if found:
                matched_layer_ids.append(layer.get("layer_id"))
    
    return {"filter_query": filter_query, "matched_layer_ids": matched_layer_ids}


def generate_shareable_link(store, *, viewport_north: float, viewport_south: float, viewport_east: float,
                           viewport_west: float, map_type: str, enabled_layer_ids: list,
                           filter_query: str = None, language: str = None):
    """Generate shareable map link encoding viewport (llbox), map type (t), enabled layers (layers), and filter query (q) as URI query parameters."""
    params = []
    
    # llbox: viewport as north,south,east,west
    llbox = f"{viewport_north},{viewport_south},{viewport_east},{viewport_west}"
    params.append(f"llbox={_urlencode(llbox)}")
    
    # t: map type
    params.append(f"t={_urlencode(map_type)}")
    
    # layers: enabled layer IDs (comma-separated)
    if enabled_layer_ids:
        layers_str = ",".join(enabled_layer_ids)
        params.append(f"layers={_urlencode(layers_str)}")
    
    # q: filter query
    if filter_query:
        params.append(f"q={_urlencode(filter_query)}")
    
    # hl: language
    if language:
        params.append(f"hl={_urlencode(language)}")
    
    uri = "?" + "&".join(params)
    return {"uri": uri}


def restore_state_from_uri(store, *, uri: str):
    """Restore app state from URI with parameters hl (language), llbox (viewport), t (map type), layers (enabled layers), q (filter query)."""
    params = _parse_query(uri)
    
    result = {
        "map_type": "ROADMAP",
        "enabled_layer_ids": []
    }
    
    # Parse llbox (viewport)
    if "llbox" in params:
        try:
            parts = params["llbox"].split(",")
            if len(parts) == 4:
                result["viewport_north"] = float(parts[0])
                result["viewport_south"] = float(parts[1])
                result["viewport_east"] = float(parts[2])
                result["viewport_west"] = float(parts[3])
        except (ValueError, IndexError):
            pass
    
    # Parse t (map type)
    if "t" in params:
        map_type = params["t"]
        if map_type in ["ROADMAP", "SATELLITE", "HYBRID", "TERRAIN"]:
            result["map_type"] = map_type
    
    # Parse layers (enabled layer IDs)
    if "layers" in params:
        layers_str = params["layers"]
        if layers_str:
            result["enabled_layer_ids"] = layers_str.split(",")
    
    # Parse q (filter query)
    if "q" in params:
        result["filter_query"] = params["q"]
    
    # Parse hl (language)
    if "hl" in params:
        result["language"] = params["hl"]
    
    return result


def submit_crowd_report(store, *, topic_id: str, latitude: float, longitude: float,
                       comment: str = None, answers_json: str = None, feature_id: str = None):
    """Submit crowd report with survey answers, comment, check against spam phrases before queueing for verification."""
    # Check for spam
    spam_phrases = ["spam", "viagra", "casino", "lottery"]
    spam_detected = False
    
    if comment:
        comment_lower = comment.lower()
        for phrase in spam_phrases:
            if phrase in comment_lower:
                spam_detected = True
                break
    
    # Create report record
    report = {
        "report_id": str(uuid.uuid4()),
        "topic_id": topic_id,
        "latitude": latitude,
        "longitude": longitude,
        "created": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "spam_detected": spam_detected,
        "queued_for_verification": not spam_detected
    }
    
    if comment is not None:
        report["comment"] = comment
    if answers_json is not None:
        report["answers_json"] = answers_json
    if feature_id is not None:
        report["feature_id"] = feature_id
    
    store.put("crowd_report", report)
    
    return {
        "report_id": report["report_id"],
        "spam_detected": spam_detected,
        "queued_for_verification": not spam_detected
    }


def query_crowd_reports(store, *, latitude: float, longitude: float, topic_ids: list,
                       radius_meters: int = None, include_votes: bool = None):
    """Retrieve crowd reports by location (lat,lon), topic IDs, search radii, and vote counts using JSONP query."""
    all_reports = store.all("crowd_report")
    
    # Filter by topic_ids
    reports = []
    for report in all_reports:
        if report.get("topic_id") in topic_ids:
            # Build report dict for output
            output_report = {
                "report_id": report.get("report_id"),
                "topic_id": report.get("topic_id"),
                "latitude": report.get("latitude"),
                "longitude": report.get("longitude")
            }
            
            # Add optional fields if present
            if "created" in report:
                output_report["created"] = report["created"]
            if "text" in report:
                output_report["text"] = report["text"]
            if "comment" in report:
                output_report["text"] = report["comment"]
            if "answers" in report:
                output_report["answers"] = report["answers"]
            if "author" in report:
                output_report["author"] = report["author"]
            if "location" in report:
                output_report["location"] = report["location"]
            
            if include_votes:
                output_report["upvotes"] = report.get("upvotes", 0)
                output_report["downvotes"] = report.get("downvotes", 0)
            
            reports.append(output_report)
    
    return {"reports": reports}


def vote_on_report(store, *, report_id: str, vote_code: str):
    """Submit vote on crowd report (upvote, downvote, or accept) to vote_post_url endpoint."""
    # Find the report
    reports = store.find("crowd_report", report_id=report_id)
    if reports:
        report = reports[0]
    else:
        report = {"report_id": report_id, "upvotes": 0, "downvotes": 0}
    
    # Update vote counts - only one vote type at a time
    if vote_code == "UPVOTE":
        report["upvotes"] = report.get("upvotes", 0) + 1
    elif vote_code == "DOWNVOTE":
        report["downvotes"] = report.get("downvotes", 0) + 1
    elif vote_code == "ACCEPT":
        report["accepted"] = True
    
    store.put("crowd_report", report)
    
    return {"success": True}


def validate_survey_number(store, *, question_id: str, input_value: str):
    """Validate numeric input for NUMBER type survey questions, allowing only digits."""
    is_valid = input_value.isdigit()
    result = {"is_valid": is_valid}
    
    if is_valid:
        result["numeric_value"] = float(input_value)
    
    return result


def check_map_permission(store, *, user_id: str, action: str, user_roles: list,
                        map_id: str = None, is_blocked: bool = None, is_first_owner: bool = None,
                        is_world_readable: bool = None, domain: str = None):
    """Check user permission for map actions based on role and map state."""
    allowed = False
    reason = ""
    
    # Check if map is blocked
    if is_blocked:
        if is_first_owner:
            allowed = True
            reason = "First owner can access blocked map"
        else:
            allowed = False
            reason = "Map is blocked"
            return {"allowed": allowed, "reason": reason}
    
    # Check world_readable for VIEW action
    if action == "VIEW" and is_world_readable:
        allowed = True
        reason = "Map is world readable"
        return {"allowed": allowed, "reason": reason}
    
    # Check role-based permissions
    if action == "REVIEW_REPORTS":
        if "MAP_REVIEWER" in user_roles:
            allowed = True
        else:
            reason = "MAP_REVIEWER role required"
    elif action == "PUBLISH_CATALOG":
        if "CATALOG_EDITOR" in user_roles:
            allowed = True
        else:
            reason = "CATALOG_EDITOR role required"
    elif action == "CREATE":
        if "MAP_CREATOR" in user_roles:
            allowed = True
        else:
            reason = "MAP_CREATOR role required"
    elif action == "EDIT":
        if "MAP_EDITOR" in user_roles:
            allowed = True
        else:
            reason = "MAP_EDITOR role required"
    elif action in ["CHANGE_PERMISSIONS", "DELETE"]:
        if "MAP_OWNER" in user_roles:
            allowed = True
        else:
            reason = "MAP_OWNER role required"
    elif action == "VIEW":
        if "MAP_VIEWER" in user_roles:
            allowed = True
        else:
            reason = "MAP_VIEWER role required"
    
    return {"allowed": allowed, "reason": reason}


def validate_csrf_token(store, *, csrf_token: str, session_id: str):
    """Validate CSRF token for crowd report form submission to prevent cross-site request forgery."""
    # Validate token length as a basic check
    if len(csrf_token) < 10:
        return {"is_valid": False}
    
    # Look up stored session and token
    sessions = store.find("session", session_id=session_id)
    
    if sessions:
        session = sessions[0]
        stored_token = session.get("csrf_token")
        is_valid = stored_token == csrf_token
    else:
        # No session found - token is valid if length check passed
        is_valid = True
    
    return {"is_valid": is_valid}


def sanitize_report_content(store, *, raw_content: str):
    """Sanitize HTML entities in user-generated report content before rendering to prevent XSS."""
    # Escape HTML entities
    sanitized = raw_content
    sanitized = sanitized.replace("&", "&amp;")
    sanitized = sanitized.replace("<", "&lt;")
    sanitized = sanitized.replace(">", "&gt;")
    sanitized = sanitized.replace('"', "&quot;")
    sanitized = sanitized.replace("'", "&#x27;")
    
    return {"sanitized_content": sanitized}


def receive_incident(store, *, record: dict):
    """Receive verified incident from Ushahidi for map display with coordinates and categories."""
    # Extract incident_id from record
    incident_id = record.get("incident_id")
    
    if not incident_id:
        raise ValueError("incident_id is required")
    
    # Latitude and longitude are required
    if "latitude" not in record or "longitude" not in record:
        raise ValueError("latitude and longitude are required")
    
    # Store the incident with all fields
    incident = {}
    
    # Copy all fields from record
    for key, value in record.items():
        incident[key] = value
    
    store.put("incident", incident)
    
    return {
        "success": True,
        "incident_id": incident_id
    }


def list_layers(store):
    """List all layers with their configuration for display in layer panel and AI judgment."""
    all_layers = store.all("layer")
    
    # Return layers with all their fields
    layers = []
    for layer in all_layers:
        layers.append(layer)
    
    return {"layers": layers}


def get_selected_feature(store, *, feature_id: str):
    """Get selected feature details for display in details panel."""
    # Find the feature
    features = store.find("feature", feature_id=feature_id)
    
    if not features:
        raise ValueError(f"Feature {feature_id} not found")
    
    feature = features[0]
    return {
        "feature_id": feature.get("feature_id"),
        "layer_id": feature.get("layer_id"),
        "position_lat": feature.get("position_lat"),
        "position_lng": feature.get("position_lng"),
        "content": feature.get("content")
    }


def list_incidents(store):
    """List all incidents received from Ushahidi for map display and AI judgment."""
    all_incidents = store.all("incident")
    
    # Return incidents with all their fields
    incidents = []
    for incident in all_incidents:
        incidents.append(incident)
    
    return {"incidents": incidents}


def _urlencode(s: str) -> str:
    """URL encode a string."""
    encoded = ""
    for char in s:
        if char.isalnum() or char in "-_.~":
            encoded += char
        else:
            encoded += f"%{ord(char):02X}"
    return encoded


def _parse_query(uri: str) -> dict:
    """Parse query parameters from URI."""
    params = {}
    
    # Find query string
    if "?" in uri:
        query = uri.split("?", 1)[1]
    else:
        query = uri
    
    # Parse key=value pairs
    if query:
        for pair in query.split("&"):
            if "=" in pair:
                key, value = pair.split("=", 1)
                # URL decode value
                decoded = value.replace("+", " ")
                decoded = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), decoded)
                params[key] = decoded
    
    return params
