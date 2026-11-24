"""Each reader on a small file of that framework's documented shape: exact names, flags and lines."""

import pytest

from kodoku import facts as F


def read(files: dict[str, str]) -> F.Facts:
    fx = F.Facts()
    for path, body in files.items():
        F.extract(path, body.encode("utf-8"), fx)
    F.finish(fx)
    assert not [s for s in fx.skipped if "extractor failed" in s["reason"]], fx.skipped
    return fx


def table(fx: F.Facts, name: str) -> dict[str, dict]:
    [t] = [t for t in fx.data_model if t["name"] == name]
    return {f["name"]: f for f in t["fields"]}


def routes(fx: F.Facts) -> set[tuple[str, str, int]]:
    return {(i["method"], i["path"], i["line"]) for i in fx.interfaces if i["kind"] == "http-route"}


# --- Ruby

def test_rails_schema_model_rules_and_routes():
    fx = read({
        "db/schema.rb": 'ActiveRecord::Schema.define(version: 3) do\n'
                        '  create_table "people", force: :cascade do |t|\n'
                        '    t.string "name", null: false\n'
                        '    t.integer "age"\n'
                        '  end\n'
                        'end\n',
        "app/models/person.rb": "class Person < ActiveRecord::Base\n  validates :name, presence: true\nend\n",
        "config/routes.rb": "Rails.application.routes.draw do\n  get '/safe', to: 'people#safe'\nend\n"})
    t = table(fx, "people")
    assert set(t) == {"id", "name", "age"}
    assert t["name"]["not_null"] and t["name"]["line"] == 3
    assert not t["age"].get("not_null") and t["age"]["line"] == 4
    assert [(r["entity"], r["field"], r["line"]) for r in fx.rules] == [("Person", "name", 2)]
    assert ("GET", "/safe", 2) in routes(fx)


def test_rails_migrations_replay_in_order_with_change_table():
    fx = read({
        "db/migrate/002_edit.rb": "class Edit < ActiveRecord::Migration\n  def change\n"
                                  "    change_table :camps do |t|\n      t.remove :old\n      t.string :city\n    end\n"
                                  "  end\nend\n",
        "db/migrate/001_make.rb": "class Make < ActiveRecord::Migration\n  def change\n"
                                  "    create_table :camps do |t|\n      t.string :old\n    end\n  end\nend\n"})
    t = table(fx, "camps")
    assert set(t) == {"id", "city"} and t["city"]["line"] == 5


# --- Python

def test_django_inherits_from_an_abstract_model_in_another_file():
    fx = read({
        "app/base.py": "from django.db import models\n\nclass AdminLink(models.Model):\n"
                       "    title = models.CharField(max_length=9)\n\n    class Meta:\n        abstract = True\n",
        "app/models.py": "from django.db import models\nfrom .base import AdminLink\n\n"
                         "class RegionLink(AdminLink):\n    shown = models.BooleanField(default=False)\n"})
    assert len(fx.data_model) == 1
    fields = {f["name"]: (f["file"], f["line"]) for f in fx.data_model[0]["fields"]}
    assert fields["title"] == ("app/base.py", 4) and fields["shown"] == ("app/models.py", 5)


def test_sqlalchemy_model():
    fx = read({"m.py": "from sqlalchemy import Column, Integer, String\n\nclass Camp(Base):\n"
                       "    __tablename__ = 'camps'\n    id = Column(Integer, primary_key=True)\n"
                       "    name = Column(String(80), nullable=False)\n"})
    t = table(fx, "camps")
    assert t["id"]["line"] == 5 and t["name"]["line"] == 6 and t["name"]["required"]


def test_alembic_upgrade_is_replayed_and_downgrade_is_not():
    fx = read({
        "migrations/versions/001_a.py": "from alembic import op\nimport sqlalchemy as sa\n\ndef upgrade():\n"
                                        "    op.create_table('camps', sa.Column('id', sa.Integer()),\n"
                                        "                    sa.Column('old', sa.Text()))\n\n"
                                        "def downgrade():\n    op.drop_table('camps')\n",
        "migrations/versions/002_b.py": "from alembic import op\n\ndef upgrade():\n"
                                        "    op.alter_column(\n        'camps',\n        'old',\n"
                                        "        new_column_name='fresh')\n"})
    t = table(fx, "camps")
    assert set(t) == {"id", "fresh"}
    assert t["fresh"]["line"] == 7  # the line the new name is written on


def test_web2py_table_and_action():
    fx = read({"models/db.py": "db.define_table('camp',\n    Field('name', notnull=True),\n    Field('city'))\n",
               "controllers/camp.py": "def listing():\n    return dict(r=request.vars)\n\ndef _hidden():\n    pass\n"})
    t = table(fx, "camp")
    assert t["name"]["line"] == 2 and t["city"]["line"] == 3
    assert routes(fx) == {("ANY", "/camp/listing", 1)}


def test_flask_route():
    fx = read({"app.py": "from flask import Flask\napp = Flask(__name__)\n\n"
                         "@app.route('/safe', methods=['POST'])\ndef safe():\n    return ''\n"})
    assert {(m, p) for m, p, _ in routes(fx)} == {("POST", "/safe")}


# --- PHP

def test_laravel_migration_and_route():
    fx = read({
        "database/migrations/001_camps.php": "<?php\nclass C extends Migration {\n  public function up() {\n"
                                             "    Schema::create('camps', function ($table) {\n"
                                             "      $table->increments('id');\n      $table->string('name');\n    });\n"
                                             "  }\n  public function down() {\n    Schema::drop('camps');\n  }\n}\n",
        "routes/web.php": "<?php\nRoute::post('/safe', 'SafeController@store');\n"})
    assert table(fx, "camps")["name"]["line"] == 6
    assert ("POST", "/safe", 2) in routes(fx)


def test_phinx_column_on_its_own_line():
    fx = read({"db/migrations/001_jobs.php": "<?php\nclass Jobs extends AbstractMigration {\n"
                                             "  public function change() {\n"
                                             "    $this->table('jobs')\n      ->addColumn(\n        'fields',\n"
                                             "        'text')\n      ->create();\n  }\n}\n"})
    assert table(fx, "jobs")["fields"]["line"] == 6


def test_php_script_reading_the_request_is_an_entry_point():
    fx = read({"web/mark.php": "<?php\n$id = $_POST['id'];\n"})
    assert [(i["kind"], i["path"], i["line"]) for i in fx.interfaces] == [("php-script", "/web/mark.php", 2)]


# --- Java and Groovy

def test_jpa_getters_and_mapped_superclass():
    fx = read({
        "a/Base.java": "package a;\n@MappedSuperclass\npublic class Base {\n  @Id\n  private Long id;\n}\n",
        "a/Camp.java": "package a;\n@Entity\n@Table(name = \"camps\")\npublic class Camp extends Base {\n"
                       "  private String name;\n\n  @Column(nullable = false)\n"
                       "  public String getName() { return name; }\n"
                       "  public void setName(String n) { name = n; }\n}\n"})
    t = table(fx, "camps")
    assert t["id"]["file"] == "a/Base.java" and t["id"]["line"] == 5
    assert t["name"]["required"]


def test_grails_domain_and_constraint():
    fx = read({"grails-app/domain/org/Camp.groovy": "package org\n\nclass Camp {\n    String name\n\n"
                                                    "    static constraints = {\n        name(nullable: false)\n"
                                                    "    }\n}\n"})
    assert len(fx.data_model) == 1
    assert {f["name"]: f["line"] for f in fx.data_model[0]["fields"]}["name"] == 4
    assert [(r["field"], r["line"]) for r in fx.rules] == [("name", 7)]


# --- C#

def test_dbset_model_attribute_and_action():
    fx = read({
        "M/Ctx.cs": "public class Ctx : DbContext {\n  public DbSet<Camp> Camps { get; set; }\n}\n",
        "M/Camp.cs": "public class Camp {\n  [Required]\n  public string Name { get; set; }\n}\n",
        "C/CampController.cs": "public class CampController : Controller {\n  [HttpPost]\n"
                               "  public ActionResult Save() { return View(); }\n}\n"})
    assert table(fx, "Camp")["Name"]["line"] == 3
    assert [r["field"] for r in fx.rules] == ["Name"]
    assert [(m, p.lower(), n) for m, p, n in routes(fx)] == [("POST", "/camp/save", 3)]


# --- XML

def test_hibernate_mapping():
    fx = read({"Camp.hbm.xml": '<hibernate-mapping>\n <class name="a.Camp" table="camps">\n'
                               '  <id name="id" column="id"/>\n'
                               '  <property name="title" column="title" not-null="true"/>\n'
                               ' </class>\n</hibernate-mapping>\n'})
    t = table(fx, "camps")
    assert t["title"]["line"] == 4 and t["title"]["required"]


def test_liquibase_rename_cites_the_line_of_the_new_name():
    fx = read({"db/changelog/all.xml": '<databaseChangeLog>\n <changeSet id="1" author="x">\n'
                                       '  <createTable tableName="camps">\n   <column name="old" type="int"/>\n'
                                       '  </createTable>\n  <renameColumn tableName="camps"\n'
                                       '      oldColumnName="old"\n      newColumnName="fresh"/>\n'
                                       ' </changeSet>\n</databaseChangeLog>\n'})
    assert table(fx, "camps")["fresh"]["line"] == 8


def test_servlet_mapping():
    fx = read({"WEB-INF/web.xml": "<web-app>\n <servlet><servlet-name>s</servlet-name>"
                                  "<servlet-class>a.S</servlet-class></servlet>\n <servlet-mapping>"
                                  "<servlet-name>s</servlet-name>\n  <url-pattern>/submit</url-pattern>\n"
                                  " </servlet-mapping>\n</web-app>\n"})
    assert routes(fx) == {("ANY", "/submit", 4)}


# --- what must be said, not guessed

@pytest.mark.parametrize("path,body", [
    ("db/schema.rb", "ActiveRecord::Schema.define do\n  create_table name_for(1) do |t|\n  end\nend\n"),
    ("models/db.py", "db.define_table(make_name(), Field('a'))\n"),
    ("Bad.hbm.xml", "<hibernate-mapping>\n<class name='a'>\n"),
])
def test_what_cannot_be_read_is_reported_with_a_line(path, body):
    fx = read({path: body})
    assert not fx.data_model
    assert fx.skipped and all(s["file"] == path and s["line"] >= 1 for s in fx.skipped)
