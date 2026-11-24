"""Every branch of every reader, against expectations worked out by hand from each framework's own rules.

A line is named by a snippet that occurs once in the sample, so a wrong line cannot pass by accident.
Column flags: N not null, R required from the caller, P primary key, G generated, I implicit.
"""

import pytest

from kodoku.readers import dotnet, jvm, php, python, ruby, schema, xmlmap
from kodoku.readers.base import Source

SAID = {"name", "type", "line", "file", "required", "not_null", "primary_key", "generated", "implicit"}


class Read:
    def __init__(self, reader, path, body):
        self.lines = body.split("\n")
        self.src = Source(path, body.encode("utf-8"))
        reader(self.src)
        self.found = self.src.found

    def at(self, snippet):
        [n] = [i + 1 for i, s in enumerate(self.lines) if snippet in s]
        return n

    def unread(self):
        return sorted(u["line"] for u in self.found.unread)

    def routes(self):
        return sorted((i["method"], i["path"], i["line"], i.get("handler", "")) for i in self.found.interfaces)

    def rules(self):
        return sorted((r["entity"], r["field"], r["check"], str(r.get("value", "")), r["line"])
                      for r in self.found.rules)

    def table(self, name):
        [e] = [e for e in self.found.entities if e["name"] == name]
        return cols(e["fields"])

    def steps(self):
        out = []
        for c in self.found.changes:
            if c["op"] == "create":
                detail = (cols(c["fields"]), list(c.get("primary_key", [])))
            elif "column" in c:
                detail = col(c["column"])
            else:
                detail = {k: v for k, v in c.items() if k not in ("op", "table", "file", "line", "quote")}
            out.append((c["op"], c["table"], c["line"], detail))
        return out


def col(f):
    flags = "".join(mark for mark, key in (("N", "not_null"), ("R", "required"), ("P", "primary_key"),
                                           ("G", "generated"), ("I", "implicit")) if f.get(key))
    return (f["name"], f["type"], f["line"], flags, {k: v for k, v in f.items() if k not in SAID})


def cols(fields):
    return [col(f) for f in fields]


# --- Ruby

def test_rails_schema_columns():
    r = Read(ruby.read, "db/schema.rb", """ActiveRecord::Schema.define do
  create_table "camps" do |t|
    t.string "name", limit: 40, null: false
    t.integer "beds", default: 0, null: false
    t.text "note", default: nil, null: false
    t.integer "a", "b", limit: 4
    t.references :region, null: false
    t.column :code, :string, limit: 8
    t.index ["name"]
    t.send(:odd)
    t.timestamps
  end
  create_table "links", id: false do |t|
    t.belongs_to :camp
  end
  create_table "keys", id: :uuid, primary_key: "key" do |t|
  end
  create_table "pairs", primary_key: ["a", "b"] do |t|
  end
end
""")
    a, stamps = r.at, r.at("t.timestamps")
    assert r.table("camps") == [
        ("id", "integer", a('"camps"'), "NGI", {}),
        ("name", "string", a('"name", limit'), "NR", {"max_length": 40}),
        ("beds", "integer", a('"beds"'), "N", {"default": 0}),
        ("note", "text", a('"note"'), "NR", {}),
        ("a", "integer", a('"a", "b", limit'), "", {}),
        ("b", "integer", a('"a", "b", limit'), "", {}),
        ("region_id", "integer", a(":region"), "NR", {"references": "region"}),
        ("code", "string", a(":code"), "", {"max_length": 8}),
        ("created_at", "datetime", stamps, "", {}), ("updated_at", "datetime", stamps, "", {})]
    assert r.table("links") == [("camp_id", "integer", a("belongs_to"), "", {"references": "camp"})]
    assert r.table("keys") == [("key", "uuid", a('"keys"'), "NGI", {})]
    assert r.table("pairs") == []
    assert [e["primary_key"] for e in r.found.entities] == [["id"], [], ["key"], ["a", "b"]]
    assert r.unread() == [a("t.send")]


def test_rails_migration_steps():
    r = Read(ruby.read, "db/migrate/001_steps.rb", """class Steps < ActiveRecord::Migration
  def up
    add_column :t, :c1, :string, null: false
    change_column :t, :c2, :text
    add_reference :t, :owner
    add_belongs_to :t, :camp
    add_timestamps :u
    remove_column :t, :c3
    rename_column :t, :c4, :c5
    rename_table :old_t, :new_t
    drop_table :gone
    change_column_null :t, :c6, false
    change_column_null :t, :c7, true
    add_column table_name, :c8, :string
    remove_columns :t, :c9, :c10, type: :text
    remove_reference :t, :zone
    remove_timestamps :v
    create_join_table :camps, :people
    execute "ALTER TABLE t ADD COLUMN raw int"
    add_index :t, :c1
    reversible do |dir|
      dir.up { drop_table :hidden }
    end
    change_table :w do |t|
      t.remove :w1, :w2
      t.remove_references :w3
      t.remove_belongs_to :w4
      t.remove_timestamps
      t.rename :w5, :w6
      t.change :w7, :text
      t.references :w8
      t.column :w9, :date
      t.integer :w10
      t.index :w10
      t.mystery :w11
    end
    change_table :x do |t|
      t.timestamps
    end
  end

  def down
    drop_table :never
  end
end
""")
    a = r.at
    assert r.steps() == [
        ("add", "t", a(":c1, :string"), ("c1", "string", a(":c1, :string"), "NR", {})),
        ("modify", "t", a(":c2,"), ("c2", "text", a(":c2,"), "", {})),
        ("add", "t", a(":owner"), ("owner_id", "integer", a(":owner"), "", {})),
        ("add", "t", a("add_belongs_to"), ("camp_id", "integer", a("add_belongs_to"), "", {})),
        ("add", "u", a("add_timestamps"), ("created_at", "datetime", a("add_timestamps"), "", {})),
        ("add", "u", a("add_timestamps"), ("updated_at", "datetime", a("add_timestamps"), "", {})),
        ("drop", "t", a(":c3"), {"column_name": "c3"}),
        ("rename", "t", a(":c4"), {"column_name": "c4", "new_name": "c5"}),
        ("rename-table", "old_t", a("rename_table"), {"new_name": "new_t"}),
        ("drop-table", "gone", a(":gone"), {}),
        ("not-null", "t", a(":c6"), {"column_name": "c6", "on": True}),
        ("not-null", "t", a(":c7"), {"column_name": "c7", "on": False}),
        ("drop", "t", a(":c9"), {"column_name": "c9"}),
        ("drop", "t", a(":c9"), {"column_name": "c10"}),
        ("drop", "t", a(":zone"), {"column_name": "zone_id"}),
        ("drop", "v", a("remove_timestamps :v"), {"column_name": "created_at"}),
        ("drop", "v", a("remove_timestamps :v"), {"column_name": "updated_at"}),
        ("drop", "w", a(":w1,"), {"column_name": "w1"}),
        ("drop", "w", a(":w1,"), {"column_name": "w2"}),
        ("drop", "w", a(":w3"), {"column_name": "w3_id"}),
        ("drop", "w", a(":w4"), {"column_name": "w4_id"}),
        ("drop", "w", a("t.remove_timestamps"), {"column_name": "created_at"}),
        ("drop", "w", a("t.remove_timestamps"), {"column_name": "updated_at"}),
        ("rename", "w", a(":w5"), {"column_name": "w5", "new_name": "w6"}),
        ("modify", "w", a(":w7"), ("w7", "text", a(":w7"), "", {})),
        ("add", "w", a(":w8"), ("w8_id", "integer", a(":w8"), "", {})),
        ("add", "w", a(":w9"), ("w9", "date", a(":w9"), "", {})),
        ("add", "w", a("t.integer"), ("w10", "integer", a("t.integer"), "", {})),
        ("add", "x", a("t.timestamps"), ("created_at", "datetime", a("t.timestamps"), "", {})),
        ("add", "x", a("t.timestamps"), ("updated_at", "datetime", a("t.timestamps"), "", {}))]
    assert r.unread() == [a("table_name"), a("create_join_table"), a("execute"), a("reversible"), a(":w11")]


def test_ruby_document_model_and_validations():
    r = Read(ruby.read, "app/models/child.rb", """class Child < CouchRest::Model::Base
  property :name, String
  property :age, type: Integer, default: 1
  field :tag
  timestamps!
  validates_length_of :name, maximum: 9, message: "long"
  validates_each :age
  validates :tag, :age, presence: true, if: :open?
  self.property :not_here
end
class Plain
  validates_presence_of :x
end
""")
    a = r.at
    assert r.table("Child") == [
        ("name", "String", a(":name, String"), "", {}), ("age", "Integer", a(":age, type"), "", {"default": 1}),
        ("tag", "any", a("field :tag"), "", {}),
        ("created_at", "datetime", a("timestamps!"), "", {}), ("updated_at", "datetime", a("timestamps!"), "", {})]
    assert r.rules() == sorted([
        ("Child", "name", "length_of", "{'maximum': '9'}", a("length_of")),
        ("Child", "age", "presence", "true", a("validates :tag")),
        ("Child", "tag", "presence", "true", a("validates :tag")),
        ("Plain", "x", "presence_of", "", a("presence_of"))])
    assert Read(ruby.read, "spec/models/child.rb", "class C\n  property :x\nend\n").found.entities == []


def test_rails_routes():
    r = Read(ruby.read, "config/routes.rb", """Rails.application.routes.draw do
  root 'home#index'
  resources :companies, only: [:index, :show] do
    member do
      post :close
    end
    collection do
      get :search
    end
    put :touch, on: :member
    patch :all, on: :collection
    get :nested
  end
  resources :tags, except: :destroy, path: 'labels'
  resource :profile, only: :show
  namespace :admin do
    delete 'purge', to: 'ops#purge'
  end
  scope path: 'v2' do
    match 'sync', via: [:get, :post]
    match 'any'
  end
  scope 'v3' do
    get 'old' => 'old#show'
  end
  if Rails.env.test?
    get 'probe'
  end
  get some_path
  mount Engine => '/engine'
  map.connect ':controller/:action'
end
""")
    a, tags = r.at, r.at(":tags")
    assert r.routes() == sorted([
        ("GET", "/", a("root"), "home#index"),
        ("GET", "/companies", a(":companies"), "companies#index"),
        ("GET", "/companies/:id", a(":companies"), "companies#show"),
        ("POST", "/companies/:id/close", a(":close"), ""),
        ("GET", "/companies/search", a(":search"), ""),
        ("PUT", "/companies/:id/touch", a(":touch"), ""),
        ("PATCH", "/companies/all", a(":all"), ""),
        ("GET", "/companies/:company_id/nested", a(":nested"), ""),
        ("GET", "/labels", tags, "tags#index"), ("POST", "/labels", tags, "tags#create"),
        ("GET", "/labels/new", tags, "tags#new"), ("GET", "/labels/:id", tags, "tags#show"),
        ("GET", "/labels/:id/edit", tags, "tags#edit"), ("PUT", "/labels/:id", tags, "tags#update"),
        ("GET", "/profile", a(":profile"), "profile#show"),
        ("DELETE", "/admin/purge", a("purge',"), "ops#purge"),
        ("GET", "/v2/sync", a("'sync'"), ""), ("POST", "/v2/sync", a("'sync'"), ""),
        ("ANY", "/v2/any", a("'any'"), ""),
        ("GET", "/v3/old", a("'old'"), "old#show"),
        ("GET", "/probe", a("'probe'"), ""),
        ("ANY", "/:controller/:action", a("map.connect"), "")])
    assert r.unread() == [a("some_path"), a("mount")]


# --- Python

def test_django_fields():
    r = Read(python.read, "app/models.py", """from django.db import models
class Camp(models.Model):
    code = models.CharField(max_length=8, unique=True, db_column='camp_code')
    note = models.TextField(null=True)
    blankable = models.TextField(blank=True)
    beds = models.IntegerField(default=0)
    made = models.DateTimeField(auto_now_add=True)
    seen = models.DateTimeField(auto_now=True)
    key = models.AutoField(primary_key=True)
    kind = models.CharField(choices=[('a', _('Open')), ('b', 'Shut')])
    region = models.ForeignKey('Region', on_delete=1)
    owner = models.OneToOneField(to=Person, on_delete=1)
    tags = models.ManyToManyField('Tag')
    class Meta:
        db_table = 'camps'

class CampForm(forms.ModelForm):
    code = forms.CharField()
""")
    a = r.at
    assert r.table("camps") == [
        ("code", "CharField", a("code = models"), "NR", {"max_length": 8, "column": "camp_code"}),
        ("note", "TextField", a("note ="), "", {}),
        ("blankable", "TextField", a("blankable"), "N", {}),
        ("beds", "IntegerField", a("beds"), "N", {"default": 0}),
        ("made", "DateTimeField", a("made"), "N", {}), ("seen", "DateTimeField", a("seen"), "N", {}),
        ("key", "AutoField", a("key = models"), "NP", {}),
        ("kind", "CharField", a("kind"), "NR", {"choices": ["a", "b"]}),
        ("region", "ForeignKey", a("region"), "NR", {"references": "Region"}),
        ("owner", "OneToOneField", a("owner"), "NR", {"references": "Person"}),
        ("tags", "ManyToManyField", a("tags"), "", {"references": "Tag"})]
    assert r.rules() == sorted([("Camp", "code", "max_length", "8", a("code = models")),
                                ("Camp", "code", "unique", "True", a("code = models"))])
    assert len(r.found.entities) == 1


@pytest.mark.parametrize("body", [
    "class A(object):\n    name = thing.CharField()\n",
    "from django.db import models\nclass A(serializers.Serializer):\n    name = models.CharField()\n",
    "from django.db import models\nclass A(object):\n    name = other.CharField()\n",
])
def test_classes_that_are_not_django_models(body):
    assert Read(python.read, "app/x.py", body).found.entities == []


def test_sqlalchemy_columns():
    r = Read(python.read, "m.py", """class Camp(Base):
    __tablename__ = 'camps'
    id = Column(Integer, primary_key=True)
    code = Column(
        'camp_code', String(8), nullable=False)
    beds = Column(Integer, nullable=False, server_default='0')
    region = Column(Integer, ForeignKey('regions.id'))
    uid = Column(Text, primary_key=True)
    alias: Mapped[str] = mapped_column(String(length=5))
    maybe: Mapped[Optional[str]] = mapped_column()
    typed = Column(type_=Text)

class Parent(Base):
    __abstract__ = True
    stamp = Column(DateTime, default=now)
""")
    a = r.at
    assert r.table("camps") == [
        ("id", "Integer", a("id = Column(Integer"), "NP", {}),
        ("code", "String(8)", a("'camp_code'"), "NR", {"column": "camp_code", "max_length": 8}),
        ("beds", "Integer", a("beds"), "N", {}),
        ("region", "Integer", a("region = "), "", {"references": "regions.id"}),
        ("uid", "Text", a("uid"), "NRP", {}),
        ("alias", "String(length=5)", a("alias"), "NR", {"max_length": 5}),
        ("maybe", "Mapped[Optional[str]]", a("maybe"), "", {}),
        ("typed", "Text", a("typed"), "", {})]
    camps, parent = r.found.entities
    assert camps["primary_key"] == ["id", "uid"] and not camps["abstract"]
    assert parent["name"] == "Parent" and parent["abstract"]


def test_alembic_steps():
    r = Read(python.read, "migrations/versions/1.py", """from alembic import op
def upgrade():
    op.create_table('t',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id'))
    op.add_column('t', sa.Column('a', sa.Text()))
    op.drop_column('t', 'b')
    op.alter_column('t', 'c', nullable=False)
    op.alter_column('t', 'd', nullable=True)
    op.alter_column('t', 'e', type_=sa.Text())
    op.drop_table('gone')
    op.rename_table('old_t', 'new_t')
    with op.batch_alter_table('w', schema=None) as batch_op:
        batch_op.add_column(sa.Column('f', sa.Text()))
        batch_op.drop_column('g')
        batch_op.alter_column('h', new_column_name='i')
    op.add_column(name, sa.Column('j', sa.Text()))
    op.add_column('t', built_column)
    op.execute('ALTER TABLE t ADD raw int')
    op.create_index('ix', 't', ['a'])

def downgrade():
    op.drop_table('t')
""")
    a = r.at
    assert r.steps() == [
        ("create", "t", a("create_table"), ([("id", "sa.Integer()", a("Column('id'"), "NR", {})], ["id"])),
        ("add", "t", a("Column('a'"), ("a", "sa.Text()", a("Column('a'"), "", {})),
        ("drop", "t", a("drop_column('t'"), {"column_name": "b"}),
        ("not-null", "t", a("'c',"), {"column_name": "c", "on": True}),
        ("not-null", "t", a("'d',"), {"column_name": "d", "on": False}),
        ("retype", "t", a("'e',"), {"column_name": "e", "new_type": "sa.Text()"}),
        ("drop-table", "gone", a("'gone'"), {}),
        ("rename-table", "old_t", a("'old_t'"), {"new_name": "new_t"}),
        ("add", "w", a("Column('f'"), ("f", "sa.Text()", a("Column('f'"), "", {})),
        ("drop", "w", a("drop_column('g')"), {"column_name": "g"}),
        ("rename", "w", a("'h',"), {"column_name": "h", "new_name": "i"})]
    assert r.unread() == [a("(name,"), a("built_column"), a("op.execute")]


def test_web2py_tables():
    r = Read(python.read, "models/db.py", """def define():
    tablename = 'hrm_skill'
    db.define_table(tablename,
        Field('name', notnull=True, length=64),
        Field('rank', 'integer', requires=IS_NOT_EMPTY()),
        Field('kind', requires=IS_EMPTY_OR(IS_NOT_EMPTY())),
        Field('free', notnull=True, default='x'),
        Field(made_name),
        shared_fields())
""")
    a, head = r.at, r.at("define_table")
    assert r.table("hrm_skill") == [
        ("id", "id", head, "NGI", {}),
        ("name", "string", a("'name'"), "NR", {"max_length": 64}),
        ("rank", "integer", a("'rank'"), "R", {}),
        ("kind", "string", a("'kind'"), "", {}),
        ("free", "string", a("'free'"), "N", {})]
    assert r.rules() == sorted([("hrm_skill", "rank", "IS_NOT_EMPTY", "", a("'rank'")),
                                ("hrm_skill", "kind", "IS_EMPTY_OR", "", a("'kind'")),
                                ("hrm_skill", "kind", "IS_NOT_EMPTY", "", a("'kind'"))])
    assert r.unread() == [a("made_name"), a("shared_fields")]


def test_python_route_tables():
    r = Read(python.read, "site/urls.py", """urlpatterns = [
    path('safe/', views.safe),
    url(r'^old/$', views.old),
    re_path(computed, views.lost),
    path('api/', include('api.urls')),
]
router.register(r'^camps', CampViewSet)
api.add_resource(CampApi, '/camp', '/camps2')
config = [Route('/star', home), SimpleRoute('/simple', 'h.Simple'), Route(base + '/x', lost)]
app = webapp2.WSGIApplication([
    ('/find', Find),
    (made, Lost),
])
HANDLER_CLASSES['api/read'] = 'api.Read'
HANDLER_MAP = dict((x, go) for x in ['api/list', 'api/feed'])

@app.route('/plain')
def plain(): pass

@app.route('/two', methods=['GET', 'POST'])
def two(): pass

@app.route('/unknown', methods=ALLOWED)
def unknown(): pass

@router.delete('/camp/{id}')
def remove(): pass

@cache.get('not-a-path')
def no(): pass
""")
    a, where = r.at, r.at("dict((")
    assert r.routes() == sorted([
        ("ANY", "/safe", a("views.safe"), "views.safe"), ("ANY", "/old", a("views.old"), "views.old"),
        ("ANY", "/camps", a("CampViewSet"), "CampViewSet"),
        ("ANY", "/camp", a("add_resource"), "CampApi"), ("ANY", "/camps2", a("add_resource"), "CampApi"),
        ("ANY", "/star", a("'/star'"), "home"), ("ANY", "/simple", a("'/simple'"), "h.Simple"),
        ("ANY", "/find", a("'/find'"), "Find"),
        ("ANY", "/api/read", a("HANDLER_CLASSES["), "api.Read"),
        ("ANY", "/api/list", where, ""), ("ANY", "/api/feed", where, ""),
        ("GET", "/plain", a("route('/plain')"), "plain"),
        ("GET", "/two", a("'/two'"), "two"), ("POST", "/two", a("'/two'"), "two"),
        ("ANY", "/unknown", a("'/unknown'"), "unknown"),
        ("DELETE", "/camp/{id}", a("router.delete"), "remove")])
    assert r.unread() == sorted([a("computed, views"), a("include("), a("config ="), a("(made, Lost)")])
    assert Read(python.read, "tests/test_site.py", "@app.route('/x')\ndef x(): pass\n").routes() == []


def test_web2py_controller_urls():
    r = Read(python.read, "controllers/org.py", """def index():
    return request.args

@auth.requires_login()
def listing():
    pass

def _hidden(): pass
def helper(x): pass
""")
    assert r.routes() == sorted([("ANY", "/org", 1, "index"), ("ANY", "/org/listing", r.at("def listing"), "listing")])


# --- PHP

def test_kohana_and_eloquent_models():
    r = Read(php.read, "models/all.php", """<?php
class Incident_Model extends ORM {
  protected $has_many = array('category', 'media' => 'incident_media');
  protected $belongs_to = 'location';
}
class Model_Form extends ORM {
  protected $_table_name = 'forms';
}
class CampSite extends Model {
  protected $fillable = [
    'name',
    'beds',
  ];
}
class Staff extends Model {
  protected $table = 'people';
}
class Other extends Model { }
""")
    a = r.at
    one, two = r.found.classes
    assert (one["table"], one["table_stated"], two["table"], two["table_stated"]) == ("incident", False, "forms", True)
    assert [(x["kind"], x["to"], x["line"]) for x in one["relations"]] == [
        ("has_many", "media", a("has_many")), ("has_many", "category", a("has_many")),
        ("belongs_to", "location", a("belongs_to"))]
    assert r.table("camp_sites") == [("name", "unknown", a("'name',"), "", {}),
                                     ("beds", "unknown", a("'beds',"), "", {})]
    assert r.table("people") == [] and len(r.found.entities) == 2


def test_php_validation_rules():
    r = Read(php.read, "models/v.php", """<?php
class Incident_Model {
  function validate($v) {
    $v->add_rules('title', 'required', 'length[3,200]');
    $v->set_rules('email', 'Email', 'required|valid_email');
    $v->rule('age', 'range', array(1, 2));
    $v->add_rules('kind', array($this, 'check'));
    $v->add_rules($made, 'required');
  }
}
""")
    a = r.at
    assert r.rules() == sorted([
        ("incident", "title", "required", "", a("'title'")), ("incident", "title", "length", "3,200", a("'title'")),
        ("incident", "email", "required", "", a("'email'")), ("incident", "email", "valid_email", "", a("'email'")),
        ("incident", "age", "range", "array(1, 2)", a("'age'")),
        ("incident", "kind", "custom", "array($this, 'check')", a("'kind'"))])


def test_phinx_steps():
    r = Read(php.read, "db/migrations/1.php", """<?php
class One extends AbstractMigration {
  public function up() {
    $this->table('camps', array('id' => 'camp_id'))
      ->addColumn('name', 'string', array('limit' => 9))
      ->addColumn('beds', 'integer', array('default' => 0))
      ->addColumn('note', 'text', array('null' => true))
      ->addTimestamps()
      ->create();
    $this->table('pairs', array('id' => false, 'primary_key' => array('a', 'b')))->create();
    $t = $this->table('people');
    $t->removeColumn('old');
    $t->renameColumn('nm', 'name');
    $t->changeColumn('age', 'string', array('null' => true));
    $t->addColumn($made, 'text');
    $t->update();
    $this->table('gone')->drop();
    $this->table('before')->rename('after');
    $this->table($computed)->create();
  }
  public function down() {
    $this->table('camps')->drop();
  }
}
""")
    a = r.at
    stamps = a("addTimestamps")
    assert r.steps() == [
        ("create", "camps", a("      ->create();"), ([
            ("camp_id", "integer", a("      ->create();"), "NGI", {}),
            ("name", "string", a("'name', 'string'"), "NR", {"max_length": 9}),
            ("beds", "integer", a("'beds'"), "N", {"default": 0}),
            ("note", "text", a("'note'"), "", {}),
            ("created_at", "timestamp", stamps, "", {}), ("updated_at", "timestamp", stamps, "", {})], ["camp_id"])),
        ("create", "pairs", a("'pairs'"), ([], ["a", "b"])),
        ("drop", "people", a("'old'"), {"column_name": "old"}),
        ("rename", "people", a("'nm'"), {"column_name": "nm", "new_name": "name"}),
        ("modify", "people", a("'age'"), ("age", "string", a("'age'"), "", {})),
        ("drop-table", "gone", a("'gone'"), {}),
        ("rename-table", "before", a("'before'"), {"new_name": "after"})]
    assert r.unread() == [a("$made"), a("$computed")]


def test_laravel_steps():
    r = Read(php.read, "database/migrations/1.php", """<?php
class One extends Migration {
  public function up() {
    Schema::create('camps', function ($table) {
      $table->increments('camp_id');
      $table->string('name', 40);
      $table->integer('beds')->default(0);
      $table->text('note')->nullable();
      $table->foreignId('region_id');
      $table->uuid('code')->primary();
      $table->softDeletes();
      $table->rememberToken();
      $table->morphs('owner');
      $table->index('name');
      $table->charset('utf8');
    });
    Schema::table('people', function ($table) {
      $table->string('kept')->nullable()->change();
      $table->dropColumn(['a', 'b']);
      $table->renameColumn('nm', 'name');
      $table->renameIndex('ix_a', 'ix_b');
      $table->dropConstrainedForeignId('camp_id2');
      $table->dropTimestamps();
      $table->dropSoftDeletes();
      $table->dropRememberToken();
      $table->dropMorphs('thing');
      $table->nullableTimestamps();
      $table->someMacro('mystery');
      if ($x) { }
    });
    Schema::connection('second')->create('logs', function ($table) {
      $table->id();
    });
    Schema::dropIfExists('gone');
    Schema::rename('before', 'after');
    Schema::create($computed, function ($table) { });
  }
  public function down() {
    Schema::drop('camps');
  }
}
""")
    a = r.at
    owner, nt, dt = a("morphs('owner')"), a("nullableTimestamps"), a("dropTimestamps")
    got = {(s[0], s[1], str(s[3])): s for s in r.steps()}
    assert sorted(got.values(), key=str) == sorted([
        ("create", "camps", a("create('camps'"), ([
            ("camp_id", "increments", a("'camp_id')"), "NG", {}),
            ("name", "string", a("'name', 40"), "NR", {"max_length": 40}),
            ("beds", "integer", a("'beds'"), "N", {}),
            ("note", "text", a("'note'"), "", {}),
            ("region_id", "foreignId", a("'region_id'"), "NR", {"references": True}),
            ("code", "uuid", a("'code'"), "NR", {}),
            ("deleted_at", "timestamp", a("softDeletes()"), "", {}),
            ("remember_token", "string", a("$table->rememberToken"), "", {}),
            ("owner_id", "morph", owner, "R", {}), ("owner_type", "morph", owner, "R", {})], ["camp_id", "code"])),
        ("modify", "people", a("'kept'"), ("kept", "string", a("'kept'"), "", {})),
        ("drop", "people", a("['a', 'b']"), {"column_name": "a"}),
        ("drop", "people", a("['a', 'b']"), {"column_name": "b"}),
        ("rename", "people", a("'nm'"), {"column_name": "nm", "new_name": "name"}),
        ("drop", "people", a("camp_id2"), {"column_name": "camp_id2"}),
        ("drop", "people", dt, {"column_name": "created_at"}),
        ("drop", "people", dt, {"column_name": "updated_at"}),
        ("drop", "people", a("dropSoftDeletes"), {"column_name": "deleted_at"}),
        ("drop", "people", a("dropRememberToken"), {"column_name": "remember_token"}),
        ("drop", "people", a("'thing'"), {"column_name": "thing_id"}),
        ("drop", "people", a("'thing'"), {"column_name": "thing_type"}),
        ("add", "people", nt, ("created_at", "timestamp", nt, "", {})),
        ("add", "people", nt, ("updated_at", "timestamp", nt, "", {})),
        ("create", "logs", a("connection('second')"), ([("id", "id", a("$table->id()"), "NG", {})], ["id"])),
        ("drop-table", "gone", a("'gone'"), {}),
        ("rename-table", "before", a("'before'"), {"new_name": "after"})], key=str)
    assert r.unread() == [a("someMacro"), a("if ($x)"), a("$computed")]


def test_php_routes():
    r = Read(php.read, "routes/web.php", """<?php
Route::get('/home', 'Home@index');
Route::match(['get', 'post'], '/sync', 'Sync@run');
Route::group(['prefix' => 'api'], function () {
  Route::delete('/camp', 'Camp@drop');
});
Route::prefix('v2')->group(function () {
  Route::apiResource('people', 'People');
});
Route::post($made, 'X@y');
$request->get('not', 'a route');
""")
    a, res = r.at, r.at("apiResource")
    assert r.routes() == sorted([
        ("GET", "/home", a("'/home'"), "Home@index"),
        ("GET", "/sync", a("'/sync'"), "Sync@run"), ("POST", "/sync", a("'/sync'"), "Sync@run"),
        ("DELETE", "/api/camp", a("'/camp'"), "Camp@drop"),
        ("GET", "/v2/people", res, "People"), ("POST", "/v2/people", res, "People"),
        ("GET", "/v2/people/{id}", res, "People"), ("PUT", "/v2/people/{id}", res, "People"),
        ("DELETE", "/v2/people/{id}", res, "People")])
    assert r.unread() == [a("$made")]


def test_sahana_dispatch_ajax_and_pages():
    r = Read(php.read, "mod/mpr/main.inc", """<?php
function shn_mpr_search() { }
function shn_text_mpr_add() { }
function unrelated() { }
$xajax->registerFunction('shn_save');
$xajax->register(XAJAX_FUNCTION, $made);
array_push($xajax_funcs, 'one', 'two');
""")
    a = r.at
    kinds = sorted((i["kind"], i["path"], i["line"]) for i in r.found.interfaces)
    assert kinds == sorted([
        ("http-route", "/index.php?mod=mpr&act=search", a("shn_mpr_search")),
        ("http-route", "/index.php?mod=mpr&act=add&stream=text", a("shn_text_mpr_add")),
        ("ajax-handler", "shn_save", a("'shn_save'")),
        ("ajax-handler", "one", a("'one'")), ("ajax-handler", "two", a("'two'"))])
    assert r.unread() == [a("$made")]
    for path, body in (("lib/x.php", "<?php\nfunction f() { return $_GET['a']; }\n"),
                       ("tests/x.php", "<?php\necho $_GET['a'];\n")):
        assert Read(php.read, path, body).found.interfaces == []


# --- Java, Groovy

def test_jpa_fields_and_getters():
    r = Read(jvm.java, "a/Camp.java", """package a.b;
@Entity(name = "camp_table")
public class Camp extends Base<Long> {
  private static final String KIND = "camp";
  private transient String scratch;
  @Transient private String skipped;
  @Id @GeneratedValue private Long id;
  @Column(name = "camp_name", length = 80, nullable = false) private String name;
  @NotNull private Integer beds;
  @ManyToOne @JoinColumn(name = "region") private Region region;
  private String hidden;
  private String plain;

  @Transient public String getHidden() { return hidden; }
  public String getPlain() { return plain; }
  @Column(length = 5) public String getURL() { return ""; }
}
""")
    a = r.at
    assert r.table("camp_table") == [
        ("id", "Long", a("@Id"), "NPG", {}),
        ("name", "String", a("camp_name"), "NR", {"column": "camp_name", "max_length": 80}),
        ("beds", "Integer", a("@NotNull"), "NR", {}),
        ("region", "Region", a("@ManyToOne"), "", {"column": "region", "relation": "ManyToOne"}),
        ("plain", "String", a("private String plain"), "", {}),
        ("URL", "String", a("getURL"), "", {"max_length": 5})]
    [e] = r.found.entities
    assert (e["package"], e["extends"], e["primary_key"]) == ("a.b", "Base", ["id"])
    assert r.found.classes[0]["mapped"] is False


def test_jpa_property_access():
    r = Read(jvm.java, "P.java", """@Entity
class P {
  @Id public long getId() { return 1; }
  public boolean isOpen() { return true; }
  public Class getClass2() { return null; }
  @EmbeddedId public Key getKey() { return null; }
}
""")
    a = r.at
    assert r.table("P") == [("id", "long", a("getId"), "NRP", {}), ("open", "boolean", a("isOpen"), "", {}),
                            ("class2", "Class", a("getClass2"), "", {}), ("key", "Key", a("getKey"), "NRP", {})]


def test_odk_relation_cupboard_and_servlet():
    r = Read(jvm.java, "R.java", """@WebServlet(urlPatterns = {"/push", "/pull"})
public class Rel {
  static final String TABLE_NAME = "_rel";
  static final String COL = "NAME";
  private static final DataField A =
      new DataField(COL, DataField.DataType.STRING, false, 80L);
  private static final DataField B = new DataField("AGE", DataField.DataType.INTEGER);
  private static final DataField C = new DataField(made(), DataField.DataType.STRING, true);
  static Class[] ENTITIES = {Message.class};
  void boot() { cupboard().register(Filter.class); }
}
""")
    a = r.at
    assert r.table("_rel") == [("NAME", "STRING", a("new DataField(COL"), "NR", {"max_length": 80}),
                               ("AGE", "INTEGER", a('"AGE"'), "", {})]
    assert r.unread() == [a("made()")]
    marks = sorted((c["name"], c["line"]) for c in r.found.classes if c["source"] == "cupboard-registration")
    assert marks == [("Filter", a("Filter.class")), ("Message", a("Message.class"))]
    assert r.routes() == sorted([("ANY", "/push", 1, "Rel"), ("ANY", "/pull", 1, "Rel")])


def test_grails_domain_controller_and_mappings():
    r = Read(jvm.groovy, "grails-app/domain/o/Camp.groovy", """class Camp extends Place {
    String name
    Integer beds = 0
    String note
    static constraints = {
        name(blank: false, maxSize: 40)
        note nullable: true, validator: { it }
    }
    def summary() {
        String local
    }
}
""")
    a = r.at
    assert r.table("Camp") == [("id", "Long", 1, "NGI", {}), ("name", "String", a("String name"), "NR", {}),
                               ("beds", "Integer", a("beds ="), "N", {}), ("note", "String", a("String note"), "", {})]
    assert r.found.entities[0]["extends"] == "Place"
    assert r.rules() == sorted([("Camp", "name", "blank", "false", a("blank:")),
                                ("Camp", "name", "maxSize", "40", a("blank:")),
                                ("Camp", "note", "nullable", "true", a("nullable:"))])
    c = Read(jvm.groovy, "grails-app/controllers/o/CampSiteController.groovy", """class CampSiteController {
    def index() {
    }
    def save = {
        def inner() {
        }
    }
}
""")
    assert c.routes() == sorted([("ANY", "/campSite", c.at("index"), "CampSiteController.index"),
                                 ("ANY", "/campSite/save", c.at("save"), "CampSiteController.save")])
    u = Read(jvm.groovy, "grails-app/conf/UrlMappings.groovy", """class UrlMappings {
  static mappings = {
    "/api/camp"(controller: "camp")
    /*
    "/commented"(x: 1)
    */
  }
}
""")
    assert u.routes() == [("ANY", "/api/camp", u.at("/api/camp"), "")]


# --- C#

def test_csharp_properties():
    r = Read(dotnet.read, "M.cs", """public class Camp : Place {
  public int Id { get; set; }
  public string CampId { get; set; }
  [Required, StringLength(40)]
  public string Name { get; set; }
  public DateTime Made { get; set; }
  public int? Beds { get; set; }
  public required string Code { get; set; }
  [NotMapped]
  public string Scratch { get; set; }
  [Key]
  public Guid Token { get; set; }
  // public string Commented { get; set; }
  public class Inner {
    public string Deep { get; set; }
  }
}
""")
    a = r.at
    camp, inner = r.found.classes
    assert cols(camp["fields"]) == [
        ("Id", "int", a("int Id"), "NPG", {}), ("CampId", "string", a("CampId"), "NRP", {}),
        ("Name", "string", a("string Name"), "NR", {"max_length": 40}),
        ("Made", "DateTime", a("Made"), "NR", {}), ("Beds", "int?", a("Beds"), "", {}),
        ("Code", "string", a("Code"), "NR", {}), ("Token", "Guid", a("Token"), "NRP", {})]
    assert camp["extends"] == "Place" and [f["name"] for f in inner["fields"]] == ["Deep"]
    assert r.rules() == sorted([("Camp", "Name", "Required", "", a("string Name")),
                                ("Camp", "Name", "StringLength", "40", a("string Name"))])
    assert Read(dotnet.read, "Migrations/M.cs", "public class M {\n public int Id { get; set; }\n}\n").found.classes == []


def test_csharp_routes():
    r = Read(dotnet.read, "C.cs", """[Route("api/[controller]")]
public sealed class CampController : ControllerBase {
  public CampController(IStore s) { }
  [HttpGet("{id}")]
  public async Task<Camp> One(int id) { return null; }
  public void DeleteAll() { }
  [Route("/health")]
  public string Health() { return ""; }
  [NonAction]
  public void Helper() { }
  public static void Shared() { }
  public void Dispose() { }
}
public class PeopleController : ApiController {
  public void PostPerson() { }
}
public class HomeController : Controller {
  public ActionResult Index() { return View(); }
  [HttpPost, Route("send/[action]")]
  public ActionResult Mail() { return View(); }
}
""")
    a = r.at
    assert r.routes() == sorted([
        ("GET", "/api/Camp/{id}", a(" One("), "CampController.One"),
        ("DELETE", "/api/Camp", a("DeleteAll"), "CampController.DeleteAll"),
        ("ANY", "/health", a(" Health("), "CampController.Health"),
        ("POST", "/api/People", a("PostPerson"), "PeopleController.PostPerson"),
        ("ANY", "/Home", a(" Index("), "HomeController.Index"),
        ("POST", "/send/Mail", a(" Mail("), "HomeController.Mail")])


# --- XML

def test_hibernate_members():
    r = Read(xmlmap.read, "C.hbm.xml", """<hibernate-mapping>
 <class name="a.Camp" table="camps">
  <id name="id" type="long"><generator class="native"/></id>
  <natural-id><property name="code" not-null="true"/></natural-id>
  <property name="title"><column name="camp_title" not-null="true" length="90"/></property>
  <many-to-one name="region" class="a.Region" column="region_id"/>
  <component name="where"><property name="lat" type="double"/></component>
  <version name="version"/>
 </class>
 <class name="a.Pair">
  <composite-id><key-property name="a"/><key-many-to-one name="b" class="a.B"/></composite-id>
 </class>
 <union-subclass name="a.Depot" table="depots">
  <property name="stock"/>
 </union-subclass>
</hibernate-mapping>
""")
    a = r.at
    assert r.table("camps") == [
        ("id", "long", a('<id name'), "NG", {}),
        ("code", "", a('"code"'), "NR", {}),
        ("title", "", a('"title"'), "NR", {"column": "camp_title", "max_length": 90}),
        ("region", "a.Region", a('"region"'), "", {"column": "region_id", "references": "a.Region"}),
        ("lat", "double", a('"lat"'), "", {}), ("version", "", a('"version"'), "", {})]
    key = a("<composite-id>")
    assert r.table("Pair") == [("a", "", key, "NR", {}), ("b", "a.B", key, "NR", {"references": "a.B"})]
    assert r.table("depots") == [("stock", "", a('"stock"'), "", {})]
    assert [e["primary_key"] for e in r.found.entities] == [["id"], ["a", "b"], []]


def test_liquibase_steps():
    r = Read(xmlmap.read, "log.xml", """<databaseChangeLog>
 <changeSet id="1" author="x">
  <createTable tableName="t">
   <column name="id" type="int" autoIncrement="true"><constraints primaryKey="true"/></column>
   <column name="n" type="varchar(30)"><constraints nullable="false"/></column>
   <column name="d" type="int" defaultValueNumeric="0"><constraints nullable="false"/></column>
  </createTable>
  <addColumn tableName="t"><column name="e" type="text"/></addColumn>
  <dropColumn tableName="t" columnName="f"/>
  <dropColumn tableName="u"><column name="g"/></dropColumn>
  <addNotNullConstraint tableName="t" columnName="h"/>
  <dropNotNullConstraint tableName="t" columnName="i"/>
  <modifyDataType tableName="t" columnName="j" newDataType="bigint"/>
  <addPrimaryKey tableName="t" columnNames="a, b"/>
  <renameTable oldTableName="old_t" newTableName="new_t"/>
  <dropTable tableName="gone"/>
  <sql>alter table t add raw int</sql>
  <sqlFile path="more.sql"/>
  <rollback><dropTable tableName="t"/></rollback>
 </changeSet>
</databaseChangeLog>
""")
    a = r.at
    assert r.steps() == [
        ("create", "t", a("<createTable"), ([
            ("id", "int", a('"id" type'), "NPG", {}),
            ("n", "varchar(30)", a('"n"'), "NR", {"max_length": 30}),
            ("d", "int", a('"d"'), "N", {"default": "0"})], ["id"])),
        ("add", "t", a('"e"'), ("e", "text", a('"e"'), "", {})),
        ("drop", "t", a('"f"'), {"column_name": "f"}), ("drop", "u", a('"g"'), {"column_name": "g"}),
        ("not-null", "t", a('"h"'), {"column_name": "h", "on": True}),
        ("not-null", "t", a('"i"'), {"column_name": "i", "on": False}),
        ("retype", "t", a('"j"'), {"column_name": "j", "new_type": "bigint"}),
        ("primary-key", "t", a("a, b"), {"primary_key": ["a", "b"]}),
        ("rename-table", "old_t", a("<renameTable"), {"new_name": "new_t"}),
        ("drop-table", "gone", a('"gone"'), {})]
    assert r.unread() == [a("<sql>"), a("<sqlFile")]


def test_xml_with_entities_is_refused():
    r = Read(xmlmap.read, "x.xml", '<!DOCTYPE web-app [<!ENTITY a "b">]>\n<web-app></web-app>\n')
    assert r.unread() == [1] and not r.found.interfaces


# --- putting files together

def f(name, **more):
    return {"name": name, "type": "t", "line": 1, "required": False, **more}


def entity(name, source, file, fields, **more):
    return {"name": name, "source": source, "file": file, "line": 1, "quote": "", "fields": fields, **more}


def step(op, table, file, line=1, **more):
    return {"op": op, "table": table, "file": file, "line": line, "quote": "", **more}


def names(table):
    return [x["name"] for x in table["fields"]]


def test_two_parents_equally_near_are_not_guessed():
    classes = [entity("Base", "java-class", p, [f("id")], mapped=True) for p in ("x/a/Base.java", "x/b/Base.java")]
    kid = entity("Kid", "jpa", "x/c/Kid.java", [f("own")], extends="Base")
    assert names(schema.link([kid], classes)[0]) == ["own"]
    near = entity("Kid", "jpa", "x/a/Kid.java", [f("own")], extends="Base")
    assert names(schema.link([near], classes)[0]) == ["own", "id"]
    packed = [entity("Base", "java-class", p, [f(p[0])], mapped=True, package=p[0]) for p in ("p/B.java", "q/B.java")]
    by_package = entity("Kid", "jpa", "z/K.java", [f("own")], extends="Base", package="q")
    assert names(schema.link([by_package], packed)[0]) == ["own", "q"]


def test_inheritance_loop_ends():
    classes = [entity("A", "java-class", "A.java", [f("a")], mapped=True, extends="B"),
               entity("B", "java-class", "B.java", [f("b")], mapped=True, extends="A")]
    kid = entity("K", "jpa", "K.java", [], extends="A")
    assert sorted(names(schema.link([kid], classes)[0])) == ["a", "b"]


def test_an_unmapped_parent_gives_no_columns_but_passes_its_own_parent_on():
    classes = [entity("Mid", "java-class", "M.java", [f("no")], mapped=False, extends="Top"),
               entity("Top", "java-class", "T.java", [f("yes")], mapped=True)]
    assert names(schema.link([entity("K", "jpa", "K.java", [], extends="Mid")], classes)[0]) == ["yes"]


def test_replay_of_every_step():
    d = "db/migrate/"
    changes = [
        step("create", "T", d + "1.rb", fields=[f("a"), f("b", not_null=False), f("c"), f("gone")], primary_key=[]),
        step("drop", "T", d + "2.rb", column_name="GONE"),
        step("rename", "T", d + "3.rb", 7, column_name="a", new_name="a2"),
        step("retype", "T", d + "4.rb", column_name="c", new_type="big"),
        step("not-null", "T", d + "5.rb", column_name="b", on=True),
        step("primary-key", "T", d + "6.rb", primary_key=["a2"]),
        step("add", "T", d + "7.rb", column=f("d")),
        step("add", "T", d + "8.rb", column=f("D")),
        step("modify", "T", d + "9.rb", column=f("d", type="new")),
        step("rename-table", "T", d + "10.rb", new_name="T2"),
        step("drop", "T2", d + "11.rb", column_name="never_there"),
        step("add", "nowhere", d + "12.rb", column=f("x")),
    ]
    [t], unread = schema.resolve([], changes, lambda table, s: False)
    assert (t["name"], names(t), t["primary_key"]) == ("T2", ["a2", "b", "c", "d"], ["a2"])
    by = {x["name"]: x for x in t["fields"]}
    assert (by["a2"]["file"], by["a2"]["line"]) == (d + "3.rb", 7)
    assert by["c"]["type"] == "big" and by["d"]["type"] == "new" and by["b"]["not_null"] and by["b"]["required"]
    assert sorted(u["file"] for u in unread) == [d + "11.rb", d + "12.rb"]


@pytest.mark.parametrize("missing,source", [(4, "dump"), (5, "dump+history")])
def test_stale_dump_threshold(missing, source):
    dump = entity("t", "rails-schema", "db/schema.rb", [f("id")])
    changes = [step("add", "t", f"db/migrate/{i}.rb", column=f(f"c{i}")) for i in range(missing)]
    [t], _ = schema.resolve([dump], changes, lambda table, s: False)
    assert t["source"] == source
    if source == "dump":
        assert names(t) == ["id"] and len(t["history_adds_but_dump_lacks"]) == 4
    else:
        assert len(names(t)) == 6


@pytest.mark.parametrize("tables,file,source", [
    (5, "sql/schema.sql", "dump"), (4, "sql/schema.sql", "replayed"), (5, "sql/upgrade2.sql", "replayed")])
def test_what_counts_as_a_dump(tables, file, source):
    model, _ = schema.resolve([entity(f"t{i}", "sql", file, [f("id")]) for i in range(tables)], [], lambda t, s: False)
    assert {t["source"] for t in model} == {source}


def test_upgrade_ten_follows_upgrade_nine():
    changes = [step("add", "t", "sql/up10.sql", column=f("ten")), step("add", "t", "sql/up9.sql", column=f("nine")),
               step("create", "t", "sql/up1.sql", fields=[f("id")])]
    [t], _ = schema.resolve([], changes, lambda table, s: False)
    assert names(t) == ["id", "nine", "ten"]


# --- SQL written inside program strings (read through the whole pipeline, which parses the SQL)

def whole(path, body):
    from kodoku import facts as F
    fx = F.Facts()
    F.extract(path, body.encode("utf-8"), fx)
    F.finish(fx)
    return fx


def test_sql_in_php_strings():
    body = """<?php
$sql = "CREATE TABLE `" . $prefix . "sharing` (
  id int NOT NULL,
  " . "site varchar(9),\n" . $extra . "
  note text
)";
$q = 'CREATE TABLE ' . $whole . ' (a int)';
$log = "could not create table";
echo "CREATE TABLE \\"quoted\\" (q int NOT NULL)";
"""
    fx = whole("install/schema.php", body)
    lines = body.split("\n")
    at = lambda s: [i + 1 for i, l in enumerate(lines) if s in l][0]
    model = {t["name"]: [(c["name"], c["line"], c.get("not_null", False)) for c in t["fields"]] for t in fx.data_model}
    assert model == {"sharing": [("id", at("id int"), True), ("site", at("site varchar"), False),
                                 ("note", at("note text"), False)],
                     "quoted": [("q", at("quoted"), True)]}
    assert [t["line"] for t in fx.data_model if t["name"] == "sharing"] == [at("CREATE TABLE `")]
    assert sorted(s["line"] for s in fx.skipped if s["file"] == "install/schema.php") == [at("$whole")]


def test_sql_in_java_strings():
    body = """class Db {
  static final String MAKE =
      "CREATE TABLE IF NOT EXISTS messages ("
      + "id INTEGER PRIMARY KEY, "
      + "body TEXT NOT NULL"
      + ")";
  String other = "CREATE TABLE " + name + " (x int)";
  String tmp = "CREATE TEMP TABLE scratch (y int)";
}
"""
    fx = whole("src/Db.java", body)
    lines = body.split("\n")
    at = lambda s: [i + 1 for i, l in enumerate(lines) if s in l][0]
    model = {t["name"]: [(c["name"], c["line"]) for c in t["fields"]] for t in fx.data_model}
    assert model == {"messages": [("id", at("id INTEGER")), ("body", at("body TEXT"))]}
    said = sorted((s["line"], "temporary" in s["reason"]) for s in fx.skipped if s["file"] == "src/Db.java")
    assert said == [(at("+ name +"), False), (at("scratch"), True)]


def test_rails_column_default_changes_are_replayed():
    r = Read(ruby.read, "db/migrate/002_defaults.rb", """class D < ActiveRecord::Migration
  def change
    change_column_default :t, :a, 5
    change_column_default :t, :b, from: nil, to: "x"
    change_column_default :t, :c, nil
    change_column_default :t, :d, compute
  end
end
""")
    a = r.at
    assert r.steps() == [("default", "t", a(":a,"), {"column_name": "a", "default": 5}),
                         ("default", "t", a(":b,"), {"column_name": "b", "default": "x"}),
                         ("default", "t", a(":c,"), {"column_name": "c", "default": None})]
    assert r.unread() == [a(":d,")]
    made = step("create", "t", "db/migrate/001.rb", fields=[f("a", not_null=True, required=True),
                                                            f("c", not_null=True, default=1)])
    steps = [made, *[{**c, "quote": ""} for c in r.found.changes]]
    [t], unread = schema.resolve([], steps, lambda table, s: False)
    got = {x["name"]: (x.get("default"), x["required"]) for x in t["fields"]}
    assert got == {"a": (5, False), "c": (None, True)}
    assert [u["line"] for u in unread] == [a(":b,")]  # b was never created


# --- found by the real-database check (MariaDB 12.3, Postgres 19), 2026-11-23

def test_postgres_serial_is_not_null():
    fx = whole("db/migrations/002-ways.up.sql", "CREATE TABLE ways (\n  id SERIAL,\n  big BIGSERIAL,\n  lat float\n);\n")
    [t] = fx.data_model
    assert {c["name"]: c["not_null"] for c in t["fields"]} == {"id": True, "big": True, "lat": False}


def test_create_table_like_copies_the_columns_at_that_point():
    from kodoku import facts as F
    fx = F.Facts()
    F.extract("sql/upgrade1.sql", b"CREATE TABLE roles (\n  id int NOT NULL,\n  name varchar(9)\n);\n", fx)
    F.extract("sql/upgrade2.sql", b"CREATE TABLE IF NOT EXISTS `roles_old` LIKE `roles`;\n"
                                  b"ALTER TABLE roles ADD COLUMN later int;\n", fx)
    F.extract("sql/upgrade3.sql", b"CREATE TABLE ghost LIKE nowhere;\n", fx)
    F.finish(fx)
    model = {t["name"]: (t["file"], t["line"], [(c["name"], c["not_null"]) for c in t["fields"]]) for t in fx.data_model}
    assert model["roles_old"] == ("sql/upgrade2.sql", 1, [("id", True), ("name", False)])
    assert [c for c, _ in model["roles"][2]] == ["id", "name", "later"]
    assert "ghost" not in model
    assert [(s["file"], s["line"]) for s in fx.skipped if "ghost" in s["reason"]] == [("sql/upgrade3.sql", 1)]


def test_of_several_histories_of_one_table_the_most_complete_wins():
    old = step("create", "t", "api/resources/update-to-1.4.sql", fields=[f("id"), f("name")])
    new = step("create", "t", "api/resources/org/liquibase/schema-2.5.xml", fields=[f("id"), f("name"), f("uuid")])
    [t], _ = schema.resolve([], [old, new], lambda table, s: False)
    assert names(t) == ["id", "name", "uuid"]
    assert t["also_declared"] == ["api/resources/update-to-1.4.sql:1"]
