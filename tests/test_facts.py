"""Facts read from code without a model (pre-AI B1, B2, B3, B5). Samples follow the real organs' shapes."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from pathlib import Path

from conftest import ENV, _git, make_repo
from kodoku import facts as F
from kodoku.drain import drain_organ
from kodoku.gitrepo import Git
from kodoku.jar import Organ

USHAHIDI_SQL = b"""-- Ushahidi style dump
DROP TABLE IF EXISTS `incident`;
CREATE TABLE IF NOT EXISTS `incident` (
  `id` bigint(20) unsigned NOT NULL AUTO_INCREMENT,
  `incident_title` varchar(255) NOT NULL,
  `incident_mode` tinyint(4) NOT NULL DEFAULT '1' COMMENT '1 - WEB; 2 - SMS',
  `status` enum('open','closed') NOT NULL,
  `location_id` bigint(20) DEFAULT NULL,
  PRIMARY KEY (`id`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `incident` VALUES (1,'a; b (c)',1,'open',NULL);
/*!50001 CREATE TABLE `person_search` (
  `p_uuid` varchar(128),
  `full_name` varchar(100)
) ENGINE=MyISAM */;
DELIMITER $$
CREATE TABLE IF NOT EXISTS `AIDR_COLLECTION_LOG` (
  `id` INT(11) NOT NULL AUTO_INCREMENT,
  `track` longtext NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=INNODB AUTO_INCREMENT=8 DEFAULT CHARSET=utf8$$
DELIMITER ;
"""


def by_name(items, key="name"):
    return {i[key]: i for i in items}


def test_sql_tables_fields_and_citations():
    ents = by_name(F.sql_entities("sql/ushahidi.sql", USHAHIDI_SQL.decode()))
    assert set(ents) == {"incident", "person_search", "AIDR_COLLECTION_LOG"}
    inc = ents["incident"]
    assert (inc["line"], inc["quote"]) == (3, "CREATE TABLE IF NOT EXISTS `incident` (")
    f = by_name(inc["fields"])
    assert f["incident_title"]["required"] and f["incident_title"]["max_length"] == 255
    assert not f["id"]["required"]                       # auto increment
    assert not f["incident_mode"]["required"] and f["incident_mode"]["default"] == "1"
    assert f["status"]["choices"] == ["open", "closed"] and f["status"]["required"]
    assert not f["location_id"]["required"] and "default" not in f["location_id"]
    assert inc["primary_key"] == ["id"]
    assert f["incident_title"]["line"] == 5
    assert by_name(ents["AIDR_COLLECTION_LOG"]["fields"])["track"]["required"]
    assert [x["name"] for x in ents["person_search"]["fields"]] == ["p_uuid", "full_name"]


def test_sql_garbage_is_skipped_not_fatal():
    fx = F.Facts()
    F.extract("x.sql", b"CREATE TABLE (((( nonsense ;; CREATE TABLE `ok` (`a` int NOT NULL);", fx)
    assert [e["name"] for e in fx.entities] == ["ok"] and fx.skipped == []


PERSONFINDER_MODEL = b'''from google.appengine.ext import db

class Base(db.Model):
    repo = db.StringProperty(required=True)
    is_expired = db.BooleanProperty(default=False)

class Person(Base):
    given_name = db.StringProperty()
    sex = db.StringProperty(choices=['female', 'male', 'other', ''])
    photo = db.ReferenceProperty(Photo)
    print "python 2 still parses"

class Helper(object):
    x = 1
'''


def test_appengine_models_with_inheritance_and_python2():
    raw = F.python_models("app/model.py", PERSONFINDER_MODEL)
    ents = by_name(F.resolve_inheritance(raw))
    assert set(ents) == {"Base", "Person"}  # Helper is not a model
    person = by_name(ents["Person"]["fields"])
    assert person["sex"]["choices"] == ["female", "male", "other", ""]
    assert person["photo"]["references"] == "Photo"
    assert person["repo"]["required"] and person["repo"]["inherited_from"] == "Base"
    assert person["is_expired"]["default"] is False
    assert ents["Person"]["quote"] == "class Person(Base):"


def test_property_classes_outside_models_are_dropped():
    src = b"class Form(object):\n    name = forms.CharProperty()\n"
    assert F.resolve_inheritance(F.python_models("forms.py", src)) == []


AIDR_JAVA = b'''package qa.qcri.aidr;
@Entity
@Table(name = "conf_data")
public class ConfidenceData {
    @Id
    @Column(name = "crisis_code", nullable = false, length = 64)
    private String crisisCode;
    @Column(nullable = true)
    private Long count;
    @ManyToOne
    private Crisis crisis;
    private static final long serialVersionUID = 1L;
    @Transient
    private String cache;
}

@Path("/confData")
public class GetConfidenceStatistics {
    @GET
    @Path("/getBinCount/{classifierCode}/{bin}")
    public Response getBinCount() { return null; }

    @RequestMapping(value = {"/a", "/b"}, method = RequestMethod.POST)
    public Response save() { return null; }

    public void helper() {}
}
'''


def test_jpa_entities_and_rest_routes():
    ents, routes = F.java_facts("aidr/ConfidenceData.java", AIDR_JAVA)
    assert len(ents) == 1 and ents[0]["name"] == "conf_data" and ents[0]["class"] == "ConfidenceData"
    f = by_name(ents[0]["fields"])
    assert set(f) == {"crisisCode", "count", "crisis"}  # static and @Transient left out
    assert f["crisisCode"]["required"] and f["crisisCode"]["max_length"] == 64 and f["crisisCode"]["primary_key"]
    assert f["crisisCode"]["column"] == "crisis_code" and not f["count"]["required"]
    assert f["crisis"]["relation"] == "ManyToOne"
    r = by_name(routes, "handler")
    assert r["GetConfidenceStatistics.getBinCount"]["path"] == "/confData/getBinCount/{classifierCode}/{bin}"
    assert r["GetConfidenceStatistics.getBinCount"]["method"] == "GET"
    assert r["GetConfidenceStatistics.save"]["path"] == "/confData/a"
    assert r["GetConfidenceStatistics.save"]["method"] == "POST"
    assert "GetConfidenceStatistics.helper" not in r


KOHANA2 = b"""<?php
class Reports_Controller extends Admin_Controller {
    public function index() {}
    public function edit($id = FALSE) {}
    private function _secret() {}
    protected function helper() {}
    function view() {}
}
"""
KOHANA3 = b"""<?php
class Controller_Bucket_Settings extends Controller_Bucket {
    public function action_index() {}
    public function action_collaborators() {}
    public function before() {}
}
"""


def test_kohana_2_and_3_routes():
    k2 = by_name(F.kohana_routes("application/controllers/admin/reports.php", KOHANA2), "path")
    assert set(k2) == {"/admin/reports", "/admin/reports/edit", "/admin/reports/view"}
    k3 = by_name(F.kohana_routes("application/classes/Controller/Bucket/Settings.php", KOHANA3), "path")
    assert set(k3) == {"/bucket/settings", "/bucket/settings/collaborators"}
    assert F.kohana_routes("application/models/report.php", KOHANA2) == []


APP_YAML = b"""application: personfinder
handlers:
- url: /remote_api
  script: google.appengine.ext.remote_api.handler.application
  login: admin
- url: /static
  static_dir: static
- not_a_handler
"""


def test_appengine_yaml_files():
    h = F.appengine_interfaces("app/app.yaml", APP_YAML.decode())
    assert [(x["path"], x["handler"], x.get("login")) for x in h] == [
        ("/remote_api", "google.appengine.ext.remote_api.handler.application", "admin"), ("/static", "static", None)]
    assert h[0]["line"] == 3
    cron = F.appengine_interfaces("app/cron.yaml", "cron:\n- url: /tasks/expire\n  schedule: every 1 hours\n")
    assert cron[0]["kind"] == "cron" and cron[0]["schedule"] == "every 1 hours"
    q = F.appengine_interfaces("app/queue.yaml", "queue:\n- name: send-mail\n  rate: 5/s\n")
    assert q[0]["kind"] == "queue" and q[0]["path"] == "send-mail"
    assert F.appengine_interfaces("app/app.yaml", "- just a list") == []


MANIFEST = b"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="org.addhen.smssync">
  <uses-permission android:name="android.permission.RECEIVE_SMS" />
  <application>
    <receiver android:name=".receivers.SmsReceiver">
      <intent-filter><action android:name="android.provider.Telephony.SMS_RECEIVED" /></intent-filter>
    </receiver>
  </application>
</manifest>
"""


def test_android_manifest_and_entity_bomb():
    items = by_name(F.android_interfaces("AndroidManifest.xml", MANIFEST.decode()), "kind")
    assert items["android-permission"]["path"] == "android.permission.RECEIVE_SMS"
    assert items["android-receiver"]["actions"] == ["android.provider.Telephony.SMS_RECEIVED"]
    assert items["android-receiver"]["line"] == 5
    bomb = '<?xml version="1.0"?><!DOCTYPE m [<!ENTITY a "aaaa">]><manifest>&a;</manifest>'
    assert F.android_interfaces("AndroidManifest.xml", bomb) == []


@pytest.mark.parametrize("path, kind, src, names", [
    ("app/tests/test_model.py", "python", "class T:\n    def test_expiry(self):\n        pass\n    def helper(self): pass\n", ["test_expiry"]),
    ("src/test/java/AppTest.java", "java", "class AppTest {\n  @Test\n  public void savesReport() {}\n  public void testOld() {}\n}\n", ["savesReport", "testOld"]),
    ("tests/ReportTest.php", "php", "<?php class ReportTest { function testSave() {} }", ["testSave"]),
    ("web/map.test.js", "javascript", "it('draws layers', () => {});\ntest(\"zooms\", f);\n", ["draws layers", "zooms"]),
])
def test_old_tests_found(path, kind, src, names):
    assert F.is_test_file(path)
    t = F.old_tests(path, src, kind)
    assert [x["name"] for x in t["tests"]] == names
    assert all(x["quote"] for x in t["tests"])


def test_non_test_files_and_test_models():
    assert not F.is_test_file("app/model.py") and not F.is_test_file("app/contest.py")
    fx = F.Facts()
    F.extract("tests/test_model.py", b"class PersonForTest(db.Model):\n    name = db.StringProperty()\n", fx)
    assert fx.entities[0]["in_test_file"] is True


def test_vendored_files_are_ignored():
    assert F.kind_of("3rd/adodb/sessions.sql") is None and F.kind_of("vendor/x/app.yaml") is None
    assert F.kind_of("sql/install.sql") == "sql" and F.kind_of("AndroidManifest.xml") == "android"


def test_oversized_file_is_skipped():
    fx = F.Facts()
    F.extract("big.sql", b"x" * (F.MAX_FACT_FILE + 1), fx)
    assert fx.skipped == [{"file": "big.sql", "reason": "too-large"}]


def test_one_broken_file_does_not_stop_the_rest(monkeypatch):
    fx = F.Facts()

    def broken(path, text):
        raise RuntimeError("parser exploded")
    monkeypatch.setattr(F, "appengine_interfaces", broken)
    F.extract("app.yaml", b"handlers: []", fx)
    F.extract("x.sql", b"CREATE TABLE `t` (`a` int);", fx)
    assert fx.skipped == [{"file": "app.yaml", "reason": "extractor failed: RuntimeError"}]
    assert [e["name"] for e in fx.entities] == ["t"]


# --- in Drain, with history -------------------------------------------------------------------

def _three_commits(tmp_path):
    url, first = make_repo(tmp_path / "remotes", {"sql/a.sql": b"CREATE TABLE `t` (`a` int NOT NULL);",
                                                  "app/app.yaml": APP_YAML}, name="hist")
    repo = tmp_path / "remotes" / "hist.git"
    tree = _git(repo, "rev-parse", f"{first}^{{tree}}").decode().strip()
    env2 = {**ENV, "GIT_AUTHOR_EMAIL": "second@example.com"}
    second = subprocess.run(["git", "-C", str(repo), "commit-tree", tree, "-p", first, "-m", "fix crash on save"],
                            capture_output=True, check=True, env=env2).stdout.decode().strip()
    third = _git(repo, "commit-tree", tree, "-p", second, "-m", "tidy").decode().strip()
    _git(repo, "update-ref", "refs/heads/main", third)
    return url, third


def test_drain_adds_facts_and_history_only_when_asked(tmp_path):
    (tmp_path / "remotes").mkdir()
    url, sha = _three_commits(tmp_path)
    git = Git(tmp_path / "cache", allow_file=True, timeout=120)
    organ = Organ(id="hist", repo=url, license="MIT", commit=sha)
    d, _ = drain_organ(organ, git, scanner=None)
    assert "facts" in d["stages_done"]
    assert [e["name"] for e in d["facts"]["entities"]] == ["t"]
    assert d["facts"]["interfaces"][0]["path"] == "/remote_api"
    assert d["facts"]["history"] == {"available": False,
                                     "reason": "shallow fetch; run drain with --history to deepen it"}
    d, _ = drain_organ(organ, git, scanner=None, history=True)
    h = d["facts"]["history"]
    assert h["available"] and h["commits"] == 3 and h["contributors"] == 2 and h["fix_commits"] == 1
    assert "dead@example.com" not in str(d) and "second@example.com" not in str(d)  # people are counted, not named


# --- B4 secrets -------------------------------------------------------------------------------

FAKE_GITLEAKS = """import json, sys
args = sys.argv[1:]
assert args[0] == "git" and args[args.index("--report-path") + 1] == "-", args
json.dump([{"RuleID": "aws-access-token", "Description": "AWS key", "File": "config.php", "StartLine": 12,
            "Commit": "a" * 40, "Secret": "AKIAREALKEY1234567", "Match": "key = AKIAREALKEY1234567",
            "Email": "dead@example.com"}], sys.stdout)
"""


def test_secret_scan_keeps_location_never_the_secret(tmp_path):
    import sys
    tool = tmp_path / "fake_gitleaks.py"
    tool.write_text(FAKE_GITLEAKS, encoding="utf-8")
    out = F.secret_scan([sys.executable, str(tool)], tmp_path, "a" * 40)
    assert out["outcome"] == "scanned"
    assert out["findings"] == [{"rule": "aws-access-token", "description": "AWS key", "file": "config.php",
                                "line": 12, "commit": "a" * 40}]
    assert "AKIA" not in str(out) and "example.com" not in str(out)


def test_secret_scan_missing_or_failing_tool(tmp_path):
    import sys
    assert F.secret_scan(None, tmp_path, "a" * 40)["outcome"] == "not-installed"
    bad = tmp_path / "bad.py"
    bad.write_text("import sys; sys.exit(3)", encoding="utf-8")
    assert F.secret_scan([sys.executable, str(bad)], tmp_path, "a" * 40)["outcome"] == "error"
    assert F.secret_scan([str(tmp_path / "nope.exe")], tmp_path, "a" * 40)["outcome"] == "error"
    assert F.find_gitleaks(str(tmp_path / "nope.exe")) is None  # an explicit path is never swapped


# --- regressions: each of these was wrong in the 2026-11-22 audit --------------------------------

def test_column_line_is_not_a_substring_match():
    t = F.sql_entities("a.sql", "CREATE TABLE `incident` (\n `id` int NOT NULL,\n `name` text\n);")[0]
    assert [f["line"] for f in t["fields"]] == [2, 3]


@pytest.mark.parametrize("src", [
    "-- CREATE TABLE ghost (a int);\n", "/* CREATE TABLE ghost (a int); */", "# CREATE TABLE ghost (a int);\n",
    "INSERT INTO t VALUES ('CREATE TABLE ghost (a int);');",
    "INSERT INTO t VALUES ('it\\'s; CREATE TABLE ghost (a int);');",
    "SET search_path = public;\nCOPY t (a) FROM stdin;\nCREATE TABLE ghost (a int);\n\\.\n",
    "SET search_path = public;\nCREATE FUNCTION f() AS $b$ CREATE TABLE ghost (a int); $b$;",
])
def test_no_tables_from_comments_strings_or_data(src):
    assert F.sql_entities("a.sql", src) == []


def test_primary_key_is_required_unless_generated():
    t = F.sql_entities("a.sql", "CREATE TABLE t (a int, b int AUTO_INCREMENT, PRIMARY KEY(a, b));")[0]
    assert [f["required"] for f in t["fields"]] == [True, False]


def test_postgres_dump():
    src = ('SET search_path = public;\nCREATE TABLE public.t (\n id bigserial,\n key character varying(20),\n'
           ' at timestamp with time zone DEFAULT now() NOT NULL,\n tags text[]\n);\n'
           'ALTER TABLE ONLY public.t\n    ADD CONSTRAINT t_pkey PRIMARY KEY (id);\n')
    t = F.sql_entities("a.sql", src)[0]
    f = by_name(t["fields"])
    assert list(f) == ["id", "key", "at", "tags"] and t["primary_key"] == ["id"]
    assert f["key"]["max_length"] == 20 and f["at"]["not_null"] and f["at"]["default"] == "now()"


def test_alter_is_applied_in_file_order():
    src = ("CREATE TABLE t (a int, b int, c int);\nALTER TABLE t ADD d int NOT NULL, DROP COLUMN a;\n"
           "ALTER TABLE t CHANGE b bee varchar(9);\n")
    f = F.sql_entities("a.sql", src)[0]["fields"]
    assert [(x["name"], x["line"]) for x in f] == [("bee", 3), ("c", 1), ("d", 2)]


def test_unread_sql_is_reported():
    skipped = []
    F.sql_entities("a.sql", "CREATE TABLE t (a x(((;\nALTER TABLE other ADD z int;", skipped)
    assert [s["line"] for s in skipped] == [1, 2]


def test_same_named_models_are_not_merged():
    src = (b"class A(db.Model):\n  x = db.StringProperty()\nclass B(A):\n  y = db.StringProperty()\n"
           b"class A(db.Model):\n  z = db.StringProperty()\n")
    b = [e for e in F.resolve_inheritance(F.python_models("m.py", src)) if e["name"] == "B"][0]
    assert {f["name"] for f in b["fields"]} == {"x", "y"}


def test_computed_java_path_is_not_invented():
    _, routes = F.java_facts("R.java", b'@Path(BASE + "/x") class R { @GET public void get(){} }')
    assert [(r["kind"], r["path"]) for r in routes] == [("http-route-unresolved", "")]


def test_dossier_says_what_was_not_read():
    assert F.Facts().as_dict()["not_read"]


# --- each test below kills a planted bug that the suite used to miss ---------------------------

def sql_fields(src):
    return by_name(F.sql_entities("a.sql", src)[0]["fields"])


def test_entity_guard_really_blocks_expansion():
    ns = 'xmlns:android="http://schemas.android.com/apk/res/android"'
    bomb = (f'<!DOCTYPE m [<!ENTITY a "expanded">]><manifest {ns}>'
            '<uses-permission android:name="&a;"/></manifest>')
    assert F.android_interfaces("AndroidManifest.xml", bomb) == []  # without the guard: one permission


def test_jaxrs_options_and_head_are_not_any():
    src = b'@Path("x") class R { @OPTIONS @Path("a") public void o(){} @HEAD @Path("b") public void h(){} }'
    assert [r["method"] for r in F.java_facts("R.java", src)[1]] == ["OPTIONS", "HEAD"]


def test_java_file_goes_through_extract():
    fx = F.Facts()
    F.extract("src/ConfidenceData.java", AIDR_JAVA, fx)
    assert len(fx.entities) == 1 and len(fx.interfaces) == 2


def test_java_single_array_path():
    src = b'class R { @RequestMapping({"/a", "/b"}) public void r(){} }'
    assert F.java_facts("R.java", src)[1][0]["path"] == "/a"


def test_mysql_versioned_comments_and_plain_comments():
    src = "/*!50001 CREATE TABLE a (x int) */;\nCREATE TABLE b (y int /* note, (with commas) */, z int);"
    assert [[f["name"] for f in t["fields"]] for t in F.sql_entities("a.sql", src)] == [["x"], ["y", "z"]]


def test_double_dash_without_space_is_arithmetic_in_mysql():
    f = sql_fields("CREATE TABLE t (a int DEFAULT (1--1), b int);")
    assert set(f) == {"a", "b"}


@pytest.mark.parametrize("line", [
    "KEY k (a)", "INDEX (a)", "UNIQUE (a)", "UNIQUE KEY u (a)", "FULLTEXT KEY f (a)", "CHECK (a > 0)",
    "CONSTRAINT fk FOREIGN KEY (a) REFERENCES o (id)",
])
def test_constraints_are_not_columns(line):
    assert list(sql_fields(f"CREATE TABLE t (a int, {line});")) == ["a"]


@pytest.mark.parametrize("action, names", [
    ("ADD (b int, c int)", ["a", "b", "c"]), ("ADD INDEX i (a)", ["a"]), ("DROP INDEX i", ["a"]),
    ("ENGINE=InnoDB", ["a"]), ("RENAME COLUMN a TO z", ["z"]), ("MODIFY a bigint NOT NULL", ["a"]),
    ("ADD a int", ["a"]),
])
def test_alter_actions(action, names):
    skipped = []
    t = F.sql_entities("a.sql", f"CREATE TABLE t (a int);\nALTER TABLE t {action};", skipped)[0]
    assert [f["name"] for f in t["fields"]] == names and skipped == []


@pytest.mark.parametrize("action", ["DROP COLUMN gone", "CHANGE gone b int", "FROBNICATE a", "RENAME COLUMN gone TO b"])
def test_alter_that_cannot_be_applied_is_reported(action):
    skipped = []
    F.sql_entities("a.sql", f"CREATE TABLE t (a int);\nALTER TABLE t {action};", skipped)
    assert len(skipped) == 1 and skipped[0]["line"] == 2


def test_alter_null_and_default():
    f = sql_fields("CREATE TABLE t (a int, b int);\nALTER TABLE t ALTER a SET NOT NULL, ALTER b SET DEFAULT 7;")
    assert f["a"]["not_null"] and f["b"]["default"] == "7" and not f["b"]["not_null"]
    f = sql_fields("CREATE TABLE t (a int NOT NULL);\nALTER TABLE t ALTER a DROP NOT NULL;")
    assert not f["a"]["not_null"]


def test_primary_key_can_be_dropped():
    t = F.sql_entities("a.sql", "CREATE TABLE t (a int, PRIMARY KEY(a));\nALTER TABLE t DROP PRIMARY KEY;")[0]
    assert t["primary_key"] == []


def test_temporary_tables_are_not_the_data_model():
    skipped = []
    assert F.sql_entities("a.sql", "CREATE TEMPORARY TABLE docs (id int);", skipped) == [] and skipped


def test_model_keywords_and_non_properties():
    src = (b"class M(ndb.Model):\n  a = db.ReferenceProperty(reference_class=O, default='x')\n"
           b"  b = db.BooleanProperty(default=True)\n  c = helper()\n  d = db.StringProperty(choices=VALUES)\n"
           b"class Empty(db.Model):\n  pass\n")
    ents = by_name(F.resolve_inheritance(F.python_models("m.py", src)))
    f = by_name(ents["M"]["fields"])
    assert set(f) == {"a", "b", "d"} and f["a"]["references"] == "O" and f["b"]["default"] is True
    assert "choices" not in f["d"] and "Empty" in ents


def test_limit_is_reported_not_silent():
    fx = F.Facts(entities=[{"file": "a"}] * (F.MAX_PER_KIND + 1))
    d = fx.as_dict()
    assert len(d["entities"]) == F.MAX_PER_KIND and "over the limit" in d["skipped"][0]["reason"]


def test_test_folders_count_whatever_the_file_name():
    assert F.is_test_file("app/tests/helpers.py") and F.is_test_file("spec/report.rb")


def test_gitleaks_from_environment(tmp_path, monkeypatch):
    tool = tmp_path / "gitleaks-here"
    tool.write_text("", encoding="utf-8")
    monkeypatch.setenv("KODOKU_GITLEAKS", str(tool))
    assert F.find_gitleaks() == str(tool)


def test_quote_at_the_last_line():
    assert F._quote(["one", "two"], 2) == "two" and F._quote(["one"], 2) == ""


def test_rename_in_a_later_file_cites_that_file():
    """Found on an unseen repo (Planwise): old file name, new line number, so the line did not exist."""
    fx = F.Facts()
    files = {"db/migrations/001-make.sql": "CREATE TABLE people (id int, nick text);\n",
             "db/migrations/002-rename.sql": "-- better name\n\nALTER TABLE people\n  RENAME COLUMN nick TO alias;\n"}
    for path, body in files.items():
        F.extract(path, body.encode(), fx)
    F.finish(fx)
    [table] = fx.data_model
    got = {f["name"]: (f["file"], f["line"]) for f in table["fields"]}
    assert got == {"id": ("db/migrations/001-make.sql", 1), "alias": ("db/migrations/002-rename.sql", 4)}


def _model(files: dict[str, str]):
    fx = F.Facts()
    for path, body in files.items():
        F.extract(path, body.encode(), fx)
    F.finish(fx)
    return {t["name"]: [f["name"] for f in t["fields"]] for t in fx.data_model}, fx


@pytest.mark.parametrize("down", ["m/002-x.down.sql", "m/002_x/down.sql", "m/002_x_down.sql", "m/rollback/002.sql"])
def test_rollback_scripts_are_not_history(down):
    model, fx = _model({"m/001-a.up.sql": "CREATE TABLE a (id int, kept text);\n",
                        down: "ALTER TABLE a DROP COLUMN kept;\nCREATE TABLE ghost (id int);\n"})
    assert model == {"a": ["id", "kept"]}
    assert any(s["file"] == down and "rollback" in s["reason"] for s in fx.skipped)


@pytest.mark.parametrize("sql", ["DROP TABLE gone;", "drop table if exists public.other, gone cascade;"])
def test_a_table_dropped_later_is_not_in_the_model(sql):
    model, _ = _model({"migrations/001.sql": "CREATE TABLE gone (id int);\nCREATE TABLE stays (id int);\n",
                       "migrations/002.sql": sql})
    assert model == {"stays": ["id"]}


def test_drop_before_create_in_a_script_is_normal():
    model, fx = _model({"migrations/001.sql": "DROP TABLE IF EXISTS a;\nCREATE TABLE a (id int);\n"})
    assert model == {"a": ["id"]}
    assert not fx.skipped


def test_create_then_drop_in_one_file_leaves_nothing():
    assert _model({"migrations/001.sql": "CREATE TABLE a (id int);\nDROP TABLE a;\n"})[0] == {}


@pytest.mark.parametrize("sql", ["ALTER TABLE old RENAME TO new;", "RENAME TABLE old TO new;"])
def test_table_renamed_later_takes_later_changes(sql):
    model, fx = _model({"migrations/001.sql": "CREATE TABLE old (id int);\n",
                        "migrations/002.sql": sql,
                        "migrations/003.sql": "ALTER TABLE new ADD COLUMN extra text;\n"})
    assert model == {"new": ["id", "extra"]}
    assert not fx.skipped


def test_table_renamed_in_its_own_file():
    sql = "CREATE TABLE new_a (id int);\nALTER TABLE new_a RENAME TO a;\n"
    assert _model({"migrations/001.sql": sql})[0] == {"a": ["id"]}


def test_retype_and_renamed_constraint_are_understood():
    _, fx = _model({"migrations/001.sql": "CREATE TABLE a (id int, born timestamp);\n",
                    "migrations/002.sql": "ALTER TABLE a ALTER COLUMN born TYPE date;\n"
                                          "ALTER TABLE a RENAME CONSTRAINT x TO y;\n"})
    assert fx.data_model[0]["fields"][1]["type"] == "date"
    assert not fx.skipped


def test_table_rebuilt_by_create_drop_rename_survives():
    """The shape OpenLMIS uses: new copy, drop the old, give the copy the old name."""
    model, _ = _model({"migrations/001.sql": "CREATE TABLE a (id int);\n",
                       "migrations/002.sql": "CREATE TABLE new_a (id int, version int);\nDROP TABLE a;\n"
                                             "ALTER TABLE new_a RENAME TO a;\n"})
    assert model == {"a": ["id", "version"]}


def test_uninstall_sql_in_code_does_not_erase_the_table():
    php = ('<?php\nclass X_Install {\n'
           ' function run_install() { $this->db->query("CREATE TABLE x (id int, name text)"); }\n'
           ' function uninstall() { $this->db->query("DROP TABLE x"); }\n}\n')
    assert _model({"plugins/x/install.php": php})[0] == {"x": ["id", "name"]}


@pytest.mark.parametrize("marker", ["-- +goose Down", "-- migrate:down"])
def test_down_half_of_a_combined_migration_is_ignored(marker):
    assert _model({"migrations/001.sql": f"CREATE TABLE a (id int);\n{marker}\nDROP TABLE a;\n"})[0] == {"a": ["id"]}


def _plain_git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd,
                   check=True, capture_output=True)


@pytest.mark.skipif(F.find_gitleaks() is None, reason="gitleaks is not installed")
def test_real_gitleaks_cannot_be_silenced_by_the_scanned_repo(tmp_path, monkeypatch):
    """The organ is untrusted: its inline allow comments, its own config and an ignore file must not hide a leak."""
    work, bare = tmp_path / "work", tmp_path / "bare.git"
    work.mkdir()
    token = "ghp_" + "Zq3vT8mK2pL9xR4wN7cY1bH6dF0sJ5gA8eU2"  # made up, built so no scanner flags this test file
    (work / "settings.py").write_text(f'TOKEN = "{token}"  # gitleaks:allow\n')
    (work / ".gitleaks.toml").write_text('[allowlist]\npaths = [".*"]\n')
    _plain_git(work, "init", "-q")
    _plain_git(work, "add", "-A")
    _plain_git(work, "commit", "-qm", "x")
    _plain_git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True).stdout.strip()
    ignore = f"{sha}:settings.py:github-pat:1\n"  # the fingerprint format gitleaks uses in .gitleaksignore
    (tmp_path / ".gitleaksignore").write_text(ignore)
    (work / ".gitleaksignore").write_text(ignore)
    _plain_git(work, "add", "-A")
    _plain_git(work, "commit", "-qm", "an ignore file committed by the organ")
    _plain_git(bare, "fetch", "-q", str(work), "+HEAD:refs/heads/main")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True).stdout.strip()
    (tmp_path / "allow-all.toml").write_text('[allowlist]\npaths = [".*"]\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITLEAKS_CONFIG", str(tmp_path / "allow-all.toml"))
    out = F.secret_scan(F.find_gitleaks(), Path("bare.git"), head)  # a bare fetch, given relative as Drain does
    assert out["outcome"] == "scanned", out
    assert [(f["file"], f["line"], f["commit"]) for f in out["findings"]] == [("settings.py", 1, sha)], out
    assert token not in json.dumps(out)
    # a checkout has the ignore file on disk, and gitleaks would obey it: refused, not a clean result
    assert F.secret_scan(F.find_gitleaks(), work, head)["outcome"] == "error"


@pytest.mark.skipif(F.find_gitleaks() is None, reason="gitleaks is not installed")
def test_real_gitleaks_ignores_the_machines_git_diff_drivers(tmp_path, monkeypatch):
    """Git for Windows routes *.docx and *.pdf through a converter set in its system config. A converter
    must not run on organ files, and must not hide what they hold. (gitleaks skips .docx itself, so the
    test uses .cfg.)"""
    work, bare = tmp_path / "work", tmp_path / "bare.git"
    work.mkdir()
    token = "ghp_" + "Zq3vT8mK2pL9xR4wN7cY1bH6dF0sJ5gA8eU2"
    (work / "notes.cfg").write_text(f'TOKEN = "{token}"\n')
    (work / ".gitattributes").write_text("*.cfg diff=hide\n")
    _plain_git(work, "init", "-q")
    _plain_git(work, "add", "-A")
    _plain_git(work, "commit", "-qm", "x")
    _plain_git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True).stdout.strip()
    # a bare repo reads no .gitattributes from its tree, only system-wide ones and info/attributes
    (bare / "info").mkdir(exist_ok=True)
    (bare / "info" / "attributes").write_text("*.cfg diff=hide\n")
    hide = tmp_path / "hide.gitconfig"
    hide.write_text("[diff \"hide\"]\n\ttextconv = true\n")  # prints nothing: the leak would vanish
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(hide))
    out = F.secret_scan(F.find_gitleaks(), bare, sha)
    assert out["outcome"] == "scanned", out
    assert [(f["file"], f["line"]) for f in out["findings"]] == [("notes.cfg", 1)], out


def test_secret_scan_counts_a_git_error_as_a_failed_scan(tmp_path):
    """gitleaks logs git's own errors and still exits 0 with a partial report."""
    tool = tmp_path / "fake_gitleaks.py"
    tool.write_text(
        "import sys\n"
        "sys.stdout.write('[]')\n"
        "sys.stderr.write('2:15AM ERR [git] fatal: unable to read files to diff' + chr(10))\n")
    out = F.secret_scan([sys.executable, str(tool)], tmp_path, "a" * 40)
    assert "SyntaxError" not in out.get("detail", ""), out  # the fake itself must run
    assert out["outcome"] == "error" and "unable to read files to diff" in out["detail"], out


@pytest.mark.skipif(F.find_gitleaks() is None, reason="gitleaks is not installed")
def test_drain_hides_committed_secrets_from_everything_it_writes(tmp_path):
    """A secret gitleaks finds is replaced before any reader sees the file, so it reaches neither the
    dossier's facts nor, later, a model. Only its location is kept."""
    (tmp_path / "remotes").mkdir()
    token = "ghp_" + "Zq3vT8mK2pL9xR4wN7cY1bH6dF0sJ5gA8eU2"
    url, sha = make_repo(tmp_path / "remotes", {
        "schema.sql": f"CREATE TABLE settings (\n  id int NOT NULL,\n  api_key varchar(64) DEFAULT '{token}'\n);\n"
                      .encode(),
        "app.py": f'GITHUB_TOKEN = "{token}"\n'.encode(),
    })
    git = Git(tmp_path / "cache", allow_file=True, timeout=120)
    d, files = drain_organ(Organ(id="leaky", repo=url, license="MIT", commit=sha), git, scanner=None)
    assert d["facts"]["secrets"]["outcome"] == "scanned"
    assert sorted(f["file"] for f in d["facts"]["secrets"]["findings"]) == ["app.py", "schema.sql"]
    [t] = d["facts"]["data_model"]
    assert [c["name"] for c in t["fields"]] == ["id", "api_key"]  # the table is still read
    assert token not in json.dumps(d) and token not in json.dumps(files)
    assert F.HIDDEN.decode() in json.dumps(d)


def test_masked_reader_replaces_every_copy_and_longest_first():
    class Raw:
        def read(self, oid):
            return {"a": b"key=abcdefgh12345678 again abcdefgh12345678", "b": b"nothing here"}[oid]

    r = F.MaskedReader(Raw(), {"abcdefgh12345678", "abcdefgh", "short"})
    assert r.read("a") == b"key=" + F.HIDDEN + b" again " + F.HIDDEN
    assert r.read("b") == b"nothing here"
    assert F.MaskedReader(Raw(), set()).read("a").startswith(b"key=abcdefgh")


def test_secret_scan_returns_values_only_to_the_caller(tmp_path):
    import sys
    tool = tmp_path / "fake_gitleaks.py"
    tool.write_text(FAKE_GITLEAKS, encoding="utf-8")
    values: set = set()
    out = F.secret_scan([sys.executable, str(tool)], tmp_path, "a" * 40, values=values)
    assert values == {"AKIAREALKEY1234567"}
    assert "AKIA" not in str(out)


def test_an_app_engine_model_in_a_models_file_that_also_imports_django_keeps_its_fields():
    """Rietveld's codereview/models.py: ndb models in a file named models.py that imports Django settings. The
    Django reader only guessed at the classes (no fields), and the guess hid the App Engine reading."""
    from kodoku.facts import Facts, extract
    src = (b"# App Engine models for Rietveld\nfrom google.appengine.ext import ndb\n"
           b"from django.conf import settings\n\n\n"
           b"class Issue(ndb.Model):\n  subject = ndb.StringProperty(required=True)\n"
           b"  closed = ndb.BooleanProperty(default=False)\n")
    f = Facts()
    extract("codereview/models.py", src, f)
    (issue,) = [e for e in f.entities if e["name"] == "Issue"]
    assert issue["source"] == "appengine" and [x["name"] for x in issue["fields"]] == ["subject", "closed"]
