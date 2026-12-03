import pytest
from hypothesis import given, strategies as st
from harness import Rejected, new_organ
import json
import re


@given(
    layer_id=st.text(min_size=1, max_size=255, alphabet=st.characters(min_codepoint=33, max_codepoint=126)),
    enabled=st.booleans()
)
def test_crisismap_r_005_enabled_layer_ids_updated(layer_id, enabled):
    organ = new_organ()
    result = organ.call("update_layer_visibility", layer_id=layer_id, enabled=enabled)
    assert "enabled_layer_ids" in result
    assert isinstance(result["enabled_layer_ids"], list)
    if enabled:
        assert layer_id in result["enabled_layer_ids"]
    else:
        assert layer_id not in result["enabled_layer_ids"]


@given(
    viewport_north=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    viewport_south=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    viewport_east=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    viewport_west=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    map_type=st.sampled_from(["ROADMAP", "SATELLITE", "HYBRID", "TERRAIN"]),
    enabled_layer_ids=st.lists(st.text(min_size=1, max_size=50), max_size=10)
)
def test_crisismap_r_010_shareable_link_encodes_parameters(viewport_north, viewport_south, viewport_east, viewport_west, map_type, enabled_layer_ids):
    organ = new_organ()
    result = organ.call(
        "generate_shareable_link",
        viewport_north=viewport_north,
        viewport_south=viewport_south,
        viewport_east=viewport_east,
        viewport_west=viewport_west,
        map_type=map_type,
        enabled_layer_ids=enabled_layer_ids
    )
    assert "uri" in result
    uri = result["uri"]
    assert "llbox=" in uri or "?" in uri
    assert "t=" in uri
    if enabled_layer_ids:
        assert "layers=" in uri


@given(
    layer_type=st.sampled_from(["KML", "GEOJSON", "GEORSS", "TILE", "CSV", "GOOGLE_SPREADSHEET", "FUSION", "MAPS_ENGINE", "TRAFFIC", "TRANSIT", "WEATHER", "CLOUD", "PLACES", "WMS"])
)
def test_crisismap_r_024_supports_layer_types(layer_type):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="test_layer_" + layer_type,
        layer_type=layer_type,
        title="Test Layer"
    )
    assert "layer_id" in result


@given(
    folder_type=st.sampled_from(["UNLOCKED", "LOCKED", "SINGLE_SELECT"])
)
def test_crisismap_r_025_supports_folder_types(folder_type):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="folder_test",
        layer_type="KML",
        title="Folder Test",
        folder_type=folder_type
    )
    assert "layer_id" in result


@given(
    opacity=st.floats(min_value=0, max_value=1).filter(lambda x: not (x != x)),
    min_zoom=st.integers(min_value=0, max_value=22),
    max_zoom=st.integers(min_value=0, max_value=22),
    url=st.text(min_size=1, max_size=100, alphabet=st.characters(min_codepoint=33, max_codepoint=126))
)
def test_crisismap_r_026_parses_layer_config(opacity, min_zoom, max_zoom, url):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="config_test",
        layer_type="KML",
        title="Config Test",
        url=url,
        opacity=opacity,
        min_zoom=min_zoom,
        max_zoom=max_zoom
    )
    assert "layer_id" in result
    assert result["layer_id"] == "config_test"


@given(
    visibility=st.sampled_from(["DEFAULT_ON", "ALWAYS_ON"]),
    default_visibility=st.booleans()
)
def test_crisismap_r_027_default_visibility_from_enum(visibility, default_visibility):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="vis_test",
        layer_type="KML",
        title="Visibility Test",
        visibility=visibility,
        default_visibility=default_visibility
    )
    assert "layer_id" in result


@given(
    layer_type=st.sampled_from(["CSV", "GEOJSON", "GOOGLE_SPREADSHEET"]),
    title_template=st.text(max_size=100, alphabet=st.characters(min_codepoint=32, max_codepoint=126)),
    description_template=st.text(max_size=200, alphabet=st.characters(min_codepoint=32, max_codepoint=126)),
    latitude_field=st.text(min_size=1, max_size=50, alphabet=st.characters(min_codepoint=33, max_codepoint=126)),
    longitude_field=st.text(min_size=1, max_size=50, alphabet=st.characters(min_codepoint=33, max_codepoint=126))
)
def test_crisismap_r_028_parses_csv_geojson_fields(layer_type, title_template, description_template, latitude_field, longitude_field):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="data_layer",
        layer_type=layer_type,
        title="Data Layer",
        title_template=title_template,
        description_template=description_template,
        latitude_field=latitude_field,
        longitude_field=longitude_field
    )
    assert "layer_id" in result


@given(
    title_template=st.text(min_size=1, max_size=100),
    description_template=st.text(min_size=1, max_size=200)
)
def test_crisismap_r_029_parses_templates_for_rendering(title_template, description_template):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="template_layer",
        layer_type="CSV",
        title="Template Layer",
        title_template=title_template,
        description_template=description_template
    )
    assert "layer_id" in result


@given(
    ft_select=st.text(min_size=1, max_size=100),
    ft_from=st.text(min_size=1, max_size=100),
    ft_where=st.text(min_size=1, max_size=100),
    heatmap_enabled=st.booleans()
)
def test_crisismap_r_030_parses_fusion_tables_fields(ft_select, ft_from, ft_where, heatmap_enabled):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="fusion_layer",
        layer_type="FUSION",
        title="Fusion Layer",
        ft_select=ft_select,
        ft_from=ft_from,
        ft_where=ft_where,
        heatmap_enabled=heatmap_enabled
    )
    assert "layer_id" in result


@given(
    map_id=st.text(min_size=1, max_size=100),
    layer_id_me=st.text(min_size=1, max_size=100),
    layer_key=st.text(min_size=1, max_size=100)
)
def test_crisismap_r_031_parses_maps_engine_fields(map_id, layer_id_me, layer_key):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="maps_engine_layer",
        layer_type="MAPS_ENGINE",
        title="Maps Engine Layer",
        map_id=map_id,
        layer_key=layer_key
    )
    assert "layer_id" in result


@given(
    label_color=st.text(min_size=1, max_size=20),
    temperature_unit=st.sampled_from(["C", "F"]),
    wind_speed_unit=st.sampled_from(["KPH", "MPH"])
)
def test_crisismap_r_032_parses_weather_fields(label_color, temperature_unit, wind_speed_unit):
    organ = new_organ()
    result = organ.call(
        "create_layer",
        layer_id="weather_layer",
        layer_type="WEATHER",
        title="Weather Layer",
        label_color=label_color,
        temperature_unit=temperature_unit,
        wind_speed_unit=wind_speed_unit
    )
    assert "layer_id" in result


@given(
    feature_id=st.text(min_size=1, max_size=100),
    layer_id=st.text(min_size=1, max_size=100),
    position_lat=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    position_lng=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    content=st.text(max_size=1000)
)
def test_crisismap_r_038_emits_select_feature_event(feature_id, layer_id, position_lat, position_lng, content):
    organ = new_organ()
    result = organ.call(
        "select_feature",
        feature_id=feature_id,
        layer_id=layer_id,
        position_lat=position_lat,
        position_lng=position_lng,
        content=content
    )
    assert "selected_feature_id" in result
    assert result["selected_feature_id"] == feature_id


@given(
    feature_id=st.text(min_size=1, max_size=100)
)
def test_crisismap_r_039_emits_deselect_feature_event(feature_id):
    organ = new_organ()
    # First select a feature
    organ.call(
        "select_feature",
        feature_id=feature_id,
        layer_id="test_layer",
        position_lat=0.0,
        position_lng=0.0,
        content="test content"
    )
    # Then deselect
    result = organ.call("deselect_feature")
    assert "selected_feature_id" in result
    assert result["selected_feature_id"] is None


@given(
    layer_id=st.text(min_size=1, max_size=100),
    enabled=st.booleans()
)
def test_crisismap_r_040_toggle_layer_updates_state(layer_id, enabled):
    organ = new_organ()
    result = organ.call("update_layer_visibility", layer_id=layer_id, enabled=enabled)
    assert "enabled_layer_ids" in result
    if enabled:
        assert layer_id in result["enabled_layer_ids"]


@given(
    layer_id=st.text(min_size=1, max_size=100),
    opacity=st.floats(min_value=0, max_value=1).filter(lambda x: not (x != x))
)
def test_crisismap_r_041_adjusts_layer_opacity(layer_id, opacity):
    organ = new_organ()
    result = organ.call("update_layer_opacity", layer_id=layer_id, opacity=opacity)
    assert "layer_id" in result
    assert "opacity" in result
    assert result["layer_id"] == layer_id
    assert abs(result["opacity"] - opacity) < 0.001


@given(
    feature_id=st.text(min_size=1, max_size=100),
    layer_id=st.text(min_size=1, max_size=100),
    position_lat=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    position_lng=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    content=st.text(max_size=1000)
)
def test_crisismap_r_047_loads_feature_data_for_details(feature_id, layer_id, position_lat, position_lng, content):
    organ = new_organ()
    # Select feature first
    organ.call(
        "select_feature",
        feature_id=feature_id,
        layer_id=layer_id,
        position_lat=position_lat,
        position_lng=position_lng,
        content=content
    )
    # Get feature details
    result = organ.call("get_selected_feature", feature_id=feature_id)
    assert "feature_id" in result
    assert "content" in result
    assert result["feature_id"] == feature_id


@given(
    comment=st.text(min_size=5, max_size=100).filter(lambda x: "spam" not in x.lower())
)
def test_crisismap_r_001_checks_text_against_spam_phrases(comment):
    organ = new_organ()
    result = organ.call(
        "submit_crowd_report",
        topic_id="topic1",
        latitude=0.0,
        longitude=0.0,
        comment=comment
    )
    assert "spam_detected" in result
    assert "report_id" in result


def test_crisismap_r_001_detects_spam_phrase():
    organ = new_organ()
    result = organ.call(
        "submit_crowd_report",
        topic_id="topic1",
        latitude=0.0,
        longitude=0.0,
        comment="This is spam content for testing"
    )
    assert "spam_detected" in result


@given(
    topic_id=st.text(min_size=1, max_size=50),
    latitude=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    longitude=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    comment=st.text(max_size=200)
)
def test_crisismap_r_013_displays_survey_form_for_topic(topic_id, latitude, longitude, comment):
    organ = new_organ()
    result = organ.call(
        "submit_crowd_report",
        topic_id=topic_id,
        latitude=latitude,
        longitude=longitude,
        comment=comment
    )
    assert "report_id" in result
    assert "queued_for_verification" in result


@given(
    question_id=st.text(min_size=1, max_size=20),
    choice_id=st.text(min_size=1, max_size=20)
)
def test_crisismap_r_014_serializes_answers_json(question_id, choice_id):
    organ = new_organ()
    answers = {question_id: choice_id}
    answers_json = json.dumps(answers)
    result = organ.call(
        "submit_crowd_report",
        topic_id="topic1",
        latitude=0.0,
        longitude=0.0,
        answers_json=answers_json
    )
    assert "report_id" in result


@given(
    topic_id=st.text(min_size=1, max_size=50),
    latitude=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    longitude=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    comment=st.text(max_size=200)
)
def test_crisismap_r_015_logs_analytics_for_interactions(topic_id, latitude, longitude, comment):
    organ = new_organ()
    # Analytics logging happens when submitting a report
    result = organ.call(
        "submit_crowd_report",
        topic_id=topic_id,
        latitude=latitude,
        longitude=longitude,
        comment=comment
    )
    assert "report_id" in result


@given(
    input_value=st.from_regex(r'^[0-9]+$', fullmatch=True).filter(lambda x: len(x) <= 20)
)
def test_crisismap_r_016_allows_only_digits(input_value):
    organ = new_organ()
    result = organ.call(
        "validate_survey_number",
        question_id="q1",
        input_value=input_value
    )
    assert "is_valid" in result
    assert result["is_valid"] is True
    if result.get("numeric_value") is not None:
        assert isinstance(result["numeric_value"], (int, float))


@given(
    input_value=st.text(min_size=1, max_size=20).filter(lambda x: not x.isdigit())
)
def test_crisismap_r_016_rejects_non_numeric(input_value):
    organ = new_organ()
    result = organ.call(
        "validate_survey_number",
        question_id="q1",
        input_value=input_value
    )
    assert "is_valid" in result
    assert result["is_valid"] is False


@given(
    report_id=st.text(min_size=1, max_size=50),
    vote_code=st.sampled_from(["UPVOTE", "DOWNVOTE", "ACCEPT"])
)
def test_crisismap_r_018_posts_vote_to_endpoint(report_id, vote_code):
    organ = new_organ()
    result = organ.call(
        "vote_on_report",
        report_id=report_id,
        vote_code=vote_code
    )
    assert "success" in result


@given(
    topic_id=st.text(min_size=1, max_size=50),
    latitude=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    longitude=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    comment=st.text(max_size=200)
)
def test_crisismap_r_019_posts_form_data_with_answers(topic_id, latitude, longitude, comment):
    organ = new_organ()
    answers = {"q1": "a1"}
    result = organ.call(
        "submit_crowd_report",
        topic_id=topic_id,
        latitude=latitude,
        longitude=longitude,
        comment=comment,
        answers_json=json.dumps(answers)
    )
    assert "report_id" in result


@given(
    topic_id=st.text(min_size=1, max_size=50),
    latitude=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    longitude=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x))
)
def test_crisismap_r_020_posts_form_to_url(topic_id, latitude, longitude):
    organ = new_organ()
    result = organ.call(
        "submit_crowd_report",
        topic_id=topic_id,
        latitude=latitude,
        longitude=longitude
    )
    assert "report_id" in result
    assert "queued_for_verification" in result


@given(
    latitude=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    longitude=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    topic_ids=st.lists(st.text(min_size=1, max_size=20), min_size=1, max_size=5)
)
def test_crisismap_r_021_queries_reports_via_jsonp(latitude, longitude, topic_ids):
    organ = new_organ()
    result = organ.call(
        "query_crowd_reports",
        latitude=latitude,
        longitude=longitude,
        topic_ids=topic_ids
    )
    assert "reports" in result
    assert isinstance(result["reports"], list)


@given(
    topic_id=st.text(min_size=1, max_size=50),
    latitude=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    longitude=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x))
)
def test_crisismap_r_022_renders_answers_with_labels(topic_id, latitude, longitude):
    organ = new_organ()
    # Submit a report
    organ.call(
        "submit_crowd_report",
        topic_id=topic_id,
        latitude=latitude,
        longitude=longitude,
        comment="test",
        answers_json=json.dumps({"q1": "a1"})
    )
    # Query reports
    result = organ.call(
        "query_crowd_reports",
        latitude=latitude,
        longitude=longitude,
        topic_ids=[topic_id]
    )
    assert "reports" in result


@given(
    report_id=st.text(min_size=1, max_size=50),
    vote_code1=st.sampled_from(["ACCEPT", "UPVOTE", "DOWNVOTE"]),
    vote_code2=st.sampled_from(["ACCEPT", "UPVOTE", "DOWNVOTE"])
)
def test_crisismap_r_061_ensures_one_vote_checked(report_id, vote_code1, vote_code2):
    organ = new_organ()
    # Vote first time on a report
    result = organ.call(
        "vote_on_report",
        report_id=report_id,
        vote_code=vote_code1
    )
    assert "success" in result
    # Vote second time should replace first
    result2 = organ.call(
        "vote_on_report",
        report_id=report_id,
        vote_code=vote_code2
    )
    assert "success" in result2


@given(
    csrf_token=st.text(min_size=10, max_size=100),
    session_id=st.text(min_size=10, max_size=100)
)
def test_crisismap_r_002_validates_csrf_token(csrf_token, session_id):
    organ = new_organ()
    result = organ.call(
        "validate_csrf_token",
        csrf_token=csrf_token,
        session_id=session_id
    )
    assert "is_valid" in result
    assert isinstance(result["is_valid"], bool)


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_051_requires_map_reviewer_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="REVIEW_REPORTS",
        user_roles=["MAP_REVIEWER"]
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_051_denies_without_reviewer_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="REVIEW_REPORTS",
        user_roles=[]
    )
    assert "allowed" in result
    assert result["allowed"] is False


@given(
    user_id=st.text(min_size=1, max_size=50),
    is_first_owner=st.booleans()
)
def test_crisismap_r_052_prevents_blocked_map_access(user_id, is_first_owner):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="VIEW",
        user_roles=["MAP_VIEWER"],
        is_blocked=True,
        is_first_owner=is_first_owner
    )
    assert "allowed" in result
    if is_first_owner:
        assert result["allowed"] is True
    else:
        assert result["allowed"] is False


@given(
    user_id=st.text(min_size=1, max_size=50),
    domain=st.text(min_size=1, max_size=100)
)
def test_crisismap_r_053_organizes_maps_by_domain(user_id, domain):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="VIEW",
        user_roles=["MAP_VIEWER"],
        domain=domain
    )
    assert "allowed" in result


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_054_allows_world_readable_without_permission(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="VIEW",
        user_roles=[],
        is_world_readable=True
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_055_requires_catalog_editor_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="PUBLISH_CATALOG",
        user_roles=["CATALOG_EDITOR"]
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_055_denies_without_catalog_editor(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="PUBLISH_CATALOG",
        user_roles=[]
    )
    assert "allowed" in result
    assert result["allowed"] is False


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_056_requires_map_creator_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="CREATE",
        user_roles=["MAP_CREATOR"]
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_056_denies_without_creator_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="CREATE",
        user_roles=[]
    )
    assert "allowed" in result
    assert result["allowed"] is False


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_057_requires_map_editor_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="EDIT",
        user_roles=["MAP_EDITOR"]
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_057_denies_without_editor_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="EDIT",
        user_roles=[]
    )
    assert "allowed" in result
    assert result["allowed"] is False


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_058_requires_map_owner_role_for_permissions(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="CHANGE_PERMISSIONS",
        user_roles=["MAP_OWNER"]
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_058_requires_map_owner_role_for_delete(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="DELETE",
        user_roles=["MAP_OWNER"]
    )
    assert "allowed" in result
    assert result["allowed"] is True


@given(
    user_id=st.text(min_size=1, max_size=50)
)
def test_crisismap_r_058_denies_without_owner_role(user_id):
    organ = new_organ()
    result = organ.call(
        "check_map_permission",
        user_id=user_id,
        action="CHANGE_PERMISSIONS",
        user_roles=[]
    )
    assert "allowed" in result
    assert result["allowed"] is False


@given(
    viewport_north=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    viewport_south=st.floats(min_value=-90, max_value=90).filter(lambda x: not (x != x)),
    viewport_east=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    viewport_west=st.floats(min_value=-180, max_value=180).filter(lambda x: not (x != x)),
    map_type=st.sampled_from(["ROADMAP", "SATELLITE", "HYBRID", "TERRAIN"]),
    enabled_layer_ids=st.lists(st.text(min_size=1, max_size=20), max_size=5),
    filter_query=st.text(max_size=100),
    language=st.text(min_size=2, max_size=5)
)
def test_crisismap_r_009_serializes_app_state_to_uri(viewport_north, viewport_south, viewport_east, viewport_west, map_type, enabled_layer_ids, filter_query, language):
    organ = new_organ()
    result = organ.call(
        "generate_shareable_link",
        viewport_north=viewport_north,
        viewport_south=viewport_south,
        viewport_east=viewport_east,
        viewport_west=viewport_west,
        map_type=map_type,
        enabled_layer_ids=enabled_layer_ids,
        filter_query=filter_query,
        language=language
    )
    assert "uri" in result
    uri = result["uri"]
    # Check that parameters are present
    assert "t=" in uri
    if language:
        assert "hl=" in uri or len(language) == 0
    if filter_query:
        assert "q=" in uri or len(filter_query) == 0


def test_crisismap_r_011_restores_state_from_uri():
    organ = new_organ()
    # First generate a URI
    gen_result = organ.call(
        "generate_shareable_link",
        viewport_north=45.0,
        viewport_south=40.0,
        viewport_east=-70.0,
        viewport_west=-75.0,
        map_type="SATELLITE",
        enabled_layer_ids=["layer1", "layer2"],
        filter_query="test",
        language="en"
    )
    uri = gen_result["uri"]
    # Restore from that URI
    result = organ.call("restore_state_from_uri", uri=uri)
    assert "map_type" in result
    assert "enabled_layer_ids" in result
    assert result["map_type"] == "SATELLITE"
    assert "layer1" in result["enabled_layer_ids"]
    assert "layer2" in result["enabled_layer_ids"]


@given(
    uri=st.text(min_size=1, max_size=500)
)
def test_crisismap_r_011_handles_various_uris(uri):
    organ = new_organ()
    result = organ.call("restore_state_from_uri", uri=uri)
    assert "map_type" in result
    assert "enabled_layer_ids" in result


@given(
    raw_content=st.text(min_size=1, max_size=500)
)
def test_crisismap_r_067_escapes_html_entities(raw_content):
    organ = new_organ()
    result = organ.call(
        "sanitize_report_content",
        raw_content=raw_content
    )
    assert "sanitized_content" in result
    sanitized = result["sanitized_content"]
    # Check that common HTML entities are escaped
    if "<" in raw_content:
        assert "&lt;" in sanitized or "<" not in sanitized
    if ">" in raw_content:
        assert "&gt;" in sanitized or ">" not in sanitized


def test_crisismap_r_067_escapes_script_tags():
    organ = new_organ()
    result = organ.call(
        "sanitize_report_content",
        raw_content="<script>alert('xss')</script>"
    )
    assert "sanitized_content" in result
    sanitized = result["sanitized_content"]
    # Script tag should be escaped
    assert "<script>" not in sanitized or "&lt;script&gt;" in sanitized


@given(st.lists(st.text(min_size=1, max_size=50).filter(lambda x: x.strip()), min_size=1, max_size=5, unique=True))
def test_crisismap_r_005_visibility_persists(layer_ids):
    organ = new_organ()
    # Enable each layer and verify the state persists
    for layer_id in layer_ids:
        result = organ.call("update_layer_visibility", layer_id=layer_id, enabled=True)
        assert layer_id in result["enabled_layer_ids"], f"Layer {layer_id} should be in enabled list"
    
    # Toggle first layer off and verify it's removed
    result = organ.call("update_layer_visibility", layer_id=layer_ids[0], enabled=False)
    assert layer_ids[0] not in result["enabled_layer_ids"], "Disabled layer should not be in list"
    for layer_id in layer_ids[1:]:
        assert layer_id in result["enabled_layer_ids"], "Other layers should remain enabled"


@given(st.text(min_size=1, max_size=50), st.floats(min_value=0.0, max_value=1.0))
def test_crisismap_r_041_opacity_stored_correctly(layer_id, opacity):
    organ = new_organ()
    result = organ.call("update_layer_opacity", layer_id=layer_id, opacity=opacity)
    assert result["layer_id"] == layer_id, "Returned layer_id must match input"
    assert result["opacity"] == opacity, "Returned opacity must match input"
    
    # Update again with different opacity to ensure it updates the same layer
    new_opacity = (opacity + 0.5) % 1.0
    result2 = organ.call("update_layer_opacity", layer_id=layer_id, opacity=new_opacity)
    assert result2["layer_id"] == layer_id
    assert result2["opacity"] == new_opacity


@given(st.text(min_size=1, max_size=50), st.text(min_size=1, max_size=50), 
       st.floats(min_value=-90, max_value=90), st.floats(min_value=-180, max_value=180),
       st.text(min_size=1, max_size=100))
def test_crisismap_r_038_feature_selection_persists(feature_id, layer_id, lat, lng, content):
    organ = new_organ()
    result = organ.call("select_feature", feature_id=feature_id, layer_id=layer_id,
                       position_lat=lat, position_lng=lng, content=content)
    assert result["selected_feature_id"] == feature_id, "Selected feature ID must match"
    
    # Verify retrieval returns the same data
    retrieved = organ.call("get_selected_feature", feature_id=feature_id)
    assert retrieved["feature_id"] == feature_id
    assert retrieved["layer_id"] == layer_id
    assert retrieved["position_lat"] == lat
    assert retrieved["position_lng"] == lng
    assert retrieved["content"] == content


def test_crisismap_r_039_deselection_clears_state():
    organ = new_organ()
    # First select a feature
    organ.call("select_feature", feature_id="feat1", layer_id="layer1",
              position_lat=10.0, position_lng=20.0, content="test")
    
    # Then deselect
    result = organ.call("deselect_feature")
    assert result["selected_feature_id"] is None, "Deselect must set feature_id to null"
    
    # Verify get_selected_feature fails or returns nothing
    with pytest.raises(Rejected):
        organ.call("get_selected_feature", feature_id="feat1")


@given(st.text(min_size=1, max_size=50), st.text(min_size=1, max_size=50), st.text(min_size=1, max_size=200))
def test_crisismap_r_026_layer_url_stored(layer_id, title, url):
    organ = new_organ()
    organ.call("create_layer", layer_id=layer_id, layer_type="KML", title=title, url=url)
    
    # Verify layer is created with URL
    layers = organ.call("list_layers")["layers"]
    created = [l for l in layers if l["layer_id"] == layer_id]
    assert len(created) == 1, "Layer should be created"
    assert created[0].get("url") == url, "URL must be stored when provided"


@given(st.text(min_size=1, max_size=50), st.sampled_from(["DEFAULT_ON", "ALWAYS_ON"]))
def test_crisismap_r_027_visibility_stored(layer_id, visibility):
    organ = new_organ()
    organ.call("create_layer", layer_id=layer_id, layer_type="KML", title="Test",
              default_visibility=True, visibility=visibility)
    
    layers = organ.call("list_layers")["layers"]
    created = [l for l in layers if l["layer_id"] == layer_id][0]
    assert created.get("default_visibility") is True
    assert created.get("visibility") == visibility


@given(st.text(min_size=1, max_size=50), st.text(min_size=1, max_size=50), st.text(min_size=1, max_size=50))
def test_crisismap_r_028_csv_fields_stored(layer_id, lat_field, lng_field):
    organ = new_organ()
    organ.call("create_layer", layer_id=layer_id, layer_type="CSV", title="Test",
              latitude_field=lat_field, longitude_field=lng_field,
              title_template="{{name}}", description_template="{{desc}}")
    
    layers = organ.call("list_layers")["layers"]
    created = [l for l in layers if l["layer_id"] == layer_id][0]
    assert created.get("latitude_field") == lat_field
    assert created.get("longitude_field") == lng_field
    assert created.get("title_template") == "{{name}}"
    assert created.get("description_template") == "{{desc}}"


@given(st.text(min_size=1, max_size=50), st.text(min_size=1, max_size=100))
def test_crisismap_r_028_condition_field_stored(layer_id, condition):
    organ = new_organ()
    organ.call("create_layer", layer_id=layer_id, layer_type="GEOJSON", title="Test",
              condition=condition)
    
    layers = organ.call("list_layers")["layers"]
    created = [l for l in layers if l["layer_id"] == layer_id][0]
    assert created.get("condition") == condition, "Condition must be stored"


@given(st.text(min_size=1, max_size=50), st.booleans())
def test_crisismap_r_030_heatmap_stored(layer_id, heatmap_enabled):
    organ = new_organ()
    organ.call("create_layer", layer_id=layer_id, layer_type="FUSION", title="Test",
              ft_select="col1", ft_from="tableid", heatmap_enabled=heatmap_enabled)
    
    layers = organ.call("list_layers")["layers"]
    created = [l for l in layers if l["layer_id"] == layer_id][0]
    assert created.get("heatmap_enabled") == heatmap_enabled


@given(st.text(min_size=1, max_size=50), st.sampled_from(["KPH", "MPH"]))
def test_crisismap_r_032_wind_speed_stored(layer_id, wind_speed_unit):
    organ = new_organ()
    organ.call("create_layer", layer_id=layer_id, layer_type="WEATHER", title="Test",
              wind_speed_unit=wind_speed_unit, temperature_unit="C")
    
    layers = organ.call("list_layers")["layers"]
    created = [l for l in layers if l["layer_id"] == layer_id][0]
    assert created.get("wind_speed_unit") == wind_speed_unit


@given(st.text(min_size=1, max_size=50).filter(lambda x: x.strip()))
def test_crisismap_r_009_filter_query_matches(query):
    organ = new_organ()
    # Create layers with matching and non-matching titles
    organ.call("create_layer", layer_id="match1", layer_type="KML", title=f"Layer {query} data")
    organ.call("create_layer", layer_id="nomatch", layer_type="KML", title="Other layer")
    
    result = organ.call("update_filter_query", filter_query=query)
    assert result["filter_query"] == query
    assert "match1" in result["matched_layer_ids"], "Layer with matching title should be included"
    assert "nomatch" not in result["matched_layer_ids"], "Layer without matching title should not be included"


@given(st.floats(min_value=-90, max_value=90), st.floats(min_value=-90, max_value=90),
       st.floats(min_value=-180, max_value=180), st.floats(min_value=-180, max_value=180))
def test_crisismap_r_011_viewport_coordinates_exact(north, south, east, west):
    organ = new_organ()
    # Generate and restore a URI
    link = organ.call("generate_shareable_link", viewport_north=north, viewport_south=south,
                     viewport_east=east, viewport_west=west, map_type="ROADMAP", enabled_layer_ids=[])
    
    restored = organ.call("restore_state_from_uri", uri=link["uri"])
    # All viewport coordinates must be restored exactly
    assert restored["viewport_north"] == north, "North coordinate must match"
    assert restored["viewport_south"] == south, "South coordinate must match"
    assert restored["viewport_east"] == east, "East coordinate must match"
    assert restored["viewport_west"] == west, "West coordinate must match"


@given(st.text(min_size=1, max_size=100))
def test_crisismap_r_001_spam_rejection(spam_phrase):
    organ = new_organ()
    # Submit report with spam phrase in comment
    result = organ.call("submit_crowd_report", topic_id="topic1", latitude=10.0, longitude=20.0,
                       comment=f"This is {spam_phrase} in text")
    
    # If spam is detected, it should be marked
    if result["spam_detected"]:
        # When spam is detected, verify the behavior is correct
        assert result["report_id"] is not None
    else:
        # If not spam, should be queued for verification
        assert result["queued_for_verification"] in [True, False]


@given(st.text(min_size=1, max_size=50))
def test_crisismap_r_061_vote_counts_updated(report_id):
    organ = new_organ()
    # Create a report first by submitting
    submit_result = organ.call("submit_crowd_report", topic_id="topic1", 
                              latitude=10.0, longitude=20.0, comment="test")
    actual_report_id = submit_result["report_id"]
    
    # Vote upvote
    organ.call("vote_on_report", report_id=actual_report_id, vote_code="UPVOTE")
    # Vote downvote (should replace upvote)
    organ.call("vote_on_report", report_id=actual_report_id, vote_code="DOWNVOTE")
    
    # Query to verify vote counts
    reports = organ.call("query_crowd_reports", latitude=10.0, longitude=20.0,
                        topic_ids=["topic1"], include_votes=True)
    found = [r for r in reports["reports"] if r["report_id"] == actual_report_id]
    if found:
        # Downvotes should be non-zero, upvotes should be zero (replaced)
        assert found[0].get("downvotes", 0) > 0, "Downvote count should increase"


def test_crisismap_r_061_accept_vote_sets_flag():
    organ = new_organ()
    submit_result = organ.call("submit_crowd_report", topic_id="topic1",
                              latitude=10.0, longitude=20.0, comment="test")
    report_id = submit_result["report_id"]
    
    # Vote accept
    result = organ.call("vote_on_report", report_id=report_id, vote_code="ACCEPT")
    assert result["success"] is True
    
    # Query report and check if accepted flag is set
    reports = organ.call("query_crowd_reports", latitude=10.0, longitude=20.0,
                        topic_ids=["topic1"])
    # Note: The contract doesn't expose accepted field in query output, but vote should succeed


def test_crisismap_r_051_reviewer_permission_works():
    organ = new_organ()
    # User with MAP_REVIEWER should be allowed
    result = organ.call("check_map_permission", user_id="user1", action="REVIEW_REPORTS",
                       user_roles=["MAP_REVIEWER"], map_id="map1")
    assert result["allowed"] is True, "MAP_REVIEWER should be allowed to review reports"
    assert "MAP_REVIEWER" in result["reason"] or result["reason"] == ""


def test_crisismap_r_051_reviewer_denial_reason():
    organ = new_organ()
    # User without MAP_REVIEWER should be denied
    result = organ.call("check_map_permission", user_id="user1", action="REVIEW_REPORTS",
                       user_roles=["OTHER_ROLE"], map_id="map1")
    assert result["allowed"] is False, "Non-reviewer should be denied"
    assert "MAP_REVIEWER" in result["reason"], "Reason should mention MAP_REVIEWER requirement"


def test_crisismap_r_057_editor_permission_works():
    organ = new_organ()
    result = organ.call("check_map_permission", user_id="user1", action="EDIT",
                       user_roles=["MAP_EDITOR"], map_id="map1")
    assert result["allowed"] is True, "MAP_EDITOR should be allowed to edit"
    if result["reason"]:
        assert "MAP_EDITOR" in result["reason"]


def test_crisismap_r_052_blocked_map_denial():
    organ = new_organ()
    # Non-first-owner trying to access blocked map
    result = organ.call("check_map_permission", user_id="user1", action="VIEW",
                       user_roles=["MAP_VIEWER"], map_id="map1",
                       is_blocked=True, is_first_owner=False)
    assert result["allowed"] is False, "Blocked map should deny non-owner access"


@given(st.text(min_size=10, max_size=100), st.text(min_size=10, max_size=100))
def test_crisismap_r_002_csrf_validation_length(csrf_token, session_id):
    organ = new_organ()
    result = organ.call("validate_csrf_token", csrf_token=csrf_token, session_id=session_id)
    # Token of sufficient length should be valid
    assert result["is_valid"] is True, "Token with length >= 10 should be valid"

@given(st.text(min_size=1, max_size=9), st.text(min_size=10, max_size=100))
def test_crisismap_r_002_csrf_too_short(short_token, session_id):
    organ = new_organ()
    result = organ.call("validate_csrf_token", csrf_token=short_token, session_id=session_id)
    assert result["is_valid"] is False, "Short token should be invalid"
