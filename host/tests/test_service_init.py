"""Synthetic schemas only; never read the owner's application checkout."""
import copy,importlib.util,json,unittest
from pathlib import Path
from unittest.mock import patch
import test_environment as fixture
from test_managed_services import ServiceDocker
import fenced_environment as e
import fenced_model as m
import fenced_observe as o
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('public_api_schema',ROOT/'extras/agent-public-api-runtime/schema.py')
schema=importlib.util.module_from_spec(spec);spec.loader.exec_module(schema)
CQL="CREATE KEYSPACE IF NOT EXISTS idstore WITH replication = {'class':'SimpleStrategy','replication_factor':1}; USE idstore; CREATE TABLE IF NOT EXISTS things (id text PRIMARY KEY, value text);"

QUOTED_CQL = '''CREATE KEYSPACE "QuotedKs" WITH replication = {'class':'SimpleStrategy','replication_factor':1};
USE "QuotedKs";
CREATE TABLE "QuotedTable" (id text, "token" text, "Display Name" text,
  PRIMARY KEY (id, "token")) WITH CLUSTERING ORDER BY ("token" DESC);
CREATE INDEX "TokenIndex" ON "QuotedKs"."QuotedTable" ("token");
'''

def display_json(value):
    # Match the Cassandra 4.1 cqlsh text-column display, not a raw JSON transport.
    return json.dumps(value).replace('\\','\\\\')


class SchemaDocker(ServiceDocker):
    def __init__(self):super().__init__();self.schema={};self.ddl=[];self.fail=False
    def call(self,kind,action,*args,**kw):
        cql=kw.get('input','').strip()
        if action=='exec' and 'cqlsh' in args and cql:
            self.calls.append((kind,action,*args))
            if cql.startswith('CREATE'):
                for item in schema.compile({'synthetic':cql}):
                    self.schema[(item['kind'],item['keyspace'],item.get('name'))]=item;self.ddl.append(cql)
                if self.fail:self.fail=False;raise o.InspectionError('crash after DDL')
                return ''
            import re
            ks=re.search("keyspace_name = '([^']+)'",cql)[1];values=[]
            if 'system_schema.keyspaces' in cql:
                item=self.schema.get(('keyspace',ks,None))
                if item:values=[{k:item[k] for k in ('replication','durable_writes')}]
            elif 'system_schema.columns' in cql:
                name=re.search("table_name = '([^']+)'",cql)[1];item=self.schema.get(('table',ks,name))
                if item:values=item['columns']
            elif 'system_schema.indexes' in cql:
                name=re.search("index_name = '([^']+)'",cql)[1];item=self.schema.get(('index',ks,name))
                if item:values=[dict(kind='COMPOSITES',options={'target':schema.quoted(item['target'])})]
            return '\n'.join(display_json(v) for v in values)+'\n('+str(len(values))+' rows)'
        return super().call(kind,action,*args,**kw)

class InitTests(unittest.TestCase):
    instance=fixture.EnvironmentTests.instance
    def setUp(self):
        fixture.EnvironmentTests.setUp(self);self.docker=SchemaDocker()
        self.source=self.root/'synthetic';self.source.mkdir(mode=0o700)
        (self.source/'idstore.cql').write_text(CQL)
        self.manifest['capabilities']={'cassandra':{'mode':'managed','init':{'schema':'idstore','source':str(self.source)}}}
        self.path.write_text(json.dumps(self.manifest))
    def execute(self,method,**kw):
        env=self.instance()
        with env.locked(creating=method=='create',teardown=method in ('delete','stop')):return getattr(env,method)(**kw)
    def test_create_snapshots_start_initializes_repeat_and_drift_refuses(self):
        self.execute('create');self.assertEqual(self.docker.ddl,[])
        self.execute('start');self.assertEqual(len(self.docker.ddl),2)
        self.execute('start');self.execute('service',action='init',key='cassandra');self.assertEqual(len(self.docker.ddl),2)
        (self.source/'idstore.cql').write_text(CQL+'\n-- changed source hash')
        before=len(self.docker.calls)
        with self.assertRaisesRegex(e.Conflict,'hash changed'):self.execute('create')
        self.assertEqual(before,len(self.docker.calls))
    def test_partial_failure_is_retryable_and_session_never_initializes(self):
        self.execute('create');self.docker.fail=True
        with self.assertRaises(o.InspectionError):self.execute('start')
        count=len(self.docker.ddl)
        env=self.instance()
        with env.locked():
            env.preflight()
            with self.assertRaisesRegex(e.Conflict,'initialization pending'):env.adapters['cassandra'].ready()
        self.assertEqual(count,len(self.docker.ddl))
        self.execute('start');self.assertEqual(len(self.docker.ddl),2)
    def test_on_demand_and_init_only_edit_preserve_container(self):
        config=self.manifest['capabilities']['cassandra'];config.pop('init');config['start']='on-demand';self.path.write_text(json.dumps(self.manifest))
        self.execute('create');self.execute('start')
        cid=self.docker.objects['container',m.resource_name('dev','cassandra')]['Id']
        config['init']={'schema':'idstore','source':str(self.source)};self.path.write_text(json.dumps(self.manifest));self.execute('create')
        self.assertEqual(self.docker.objects['container',m.resource_name('dev','cassandra')]['Id'],cid)
        self.assertEqual(self.docker.ddl,[])
        self.execute('service',action='start',key='cassandra');self.assertEqual(len(self.docker.ddl),2)
    def test_source_disappearing_after_create_does_not_affect_start(self):
        self.execute('create');(self.source/'idstore.cql').unlink();self.execute('start')
        self.assertEqual(len(self.docker.ddl),2)
    def test_unowned_container_and_nonadditive_bundle_refuse_before_effects(self):
        (self.source/'idstore.cql').write_text(CQL+' DROP KEYSPACE idstore;')
        with self.assertRaises(ValueError):self.execute('create')
        self.assertEqual(self.docker.calls,[])
        (self.source/'idstore.cql').write_text(CQL);self.execute('create')
        self.docker.objects['container',m.resource_name('dev','cassandra')]['Config']['Labels']={}
        with self.assertRaises(e.Conflict):self.execute('start')
        self.assertEqual(self.docker.ddl,[])
    def test_missing_and_incompatible_schema_never_become_success(self):
        self.execute('create');self.execute('start')
        self.docker.schema[('table','idstore','things')]['columns'][0]['type']='int'
        with self.assertRaisesRegex(e.Conflict,'differs'):self.execute('service',action='init',key='cassandra')
        self.docker.schema.pop(('table','idstore','things'))
        with self.assertRaisesRegex(e.Conflict,'disappeared'):self.execute('service',action='init',key='cassandra')
        self.assertEqual(len(self.docker.ddl),2)
    def test_symlink_writable_overlap_and_snapshot_tampering(self):
        source=self.source/'idstore.cql';source.unlink();source.symlink_to(self.path)
        with self.assertRaises(m.Error):self.execute('create')
        source.unlink();source.write_text(CQL);self.execute('create')
        p=self.instance().directory/'cassandra-init.json';v=json.loads(p.read_text());v['program'][0]['cql']='DROP KEYSPACE idstore;';e.atomic(p,v)
        with self.assertRaisesRegex(e.Conflict,'program changed'):self.execute('start')
        self.assertEqual(self.docker.ddl,[])
    def test_parser_handles_comments_composite_keys_indexes_and_rejects_migrations(self):
        sql=CQL+" CREATE TABLE idstore.composite (a text, b int, c timestamp, v frozen<map<text,int>>, PRIMARY KEY ((a,b),c)) WITH CLUSTERING ORDER BY (c DESC); CREATE INDEX things_value ON idstore.things (value);"
        program=schema.compile({'test':sql});self.assertEqual(len(program),4)
        self.assertEqual(program[2]['columns'][2]['clustering_order'],'desc')
        for bad in ['TRUNCATE idstore.things;','ALTER TABLE idstore.things ADD x text;','INSERT INTO t (a) VALUES (1);']:
            with self.assertRaises(ValueError):schema.compile({'test':sql+bad})

    def test_collection_type_observation_normalizes_cassandra_spacing(self):
        program=schema.compile({'test':CQL+" CREATE TABLE idstore.maps (id text PRIMARY KEY, v frozen<map<text,int>>);"})
        item=program[-1];columns=copy.deepcopy(item['columns'])
        columns[1]['type']='frozen<map<text, int>>'
        output='\n'.join(display_json(v) for v in columns)+'\n(2 rows)'
        self.assertTrue(schema.verify(item,lambda query:output))

    def test_source_caps_permissions_and_writable_overlap_refuse_before_effects(self):
        source=self.source/'idstore.cql'
        source.write_text('x'*65537)
        with self.assertRaisesRegex(e.Conflict,'64 KiB'):self.execute('create')
        source.write_text(CQL);source.chmod(0o666)
        with self.assertRaises(m.Error):self.execute('create')
        source.chmod(0o600)
        (self.workspace/'idstore.cql').write_text(CQL)
        self.manifest['capabilities']['cassandra']['init']['source']=str(self.workspace)
        self.path.write_text(json.dumps(self.manifest))
        with self.assertRaises(m.Error):self.execute('create')
        self.assertEqual(self.docker.calls,[])

    def test_public_api_preset_requires_all_files_and_compiles_in_order(self):
        self.manifest['capabilities']['cassandra']['init']['schema']='public-api'
        self.path.write_text(json.dumps(self.manifest))
        with self.assertRaises(FileNotFoundError):self.execute('create')
        for name in schema.PRESETS['public-api']:
            safe=name.replace('-','_')
            (self.source/(name+'.cql')).write_text("CREATE KEYSPACE "+safe+" WITH replication = {'class':'SimpleStrategy','replication_factor':1};")
        self.execute('create')
        snapshot=json.loads((self.instance().directory/'cassandra-init.json').read_text())
        self.assertEqual([x['keyspace'] for x in snapshot['program']], [n.replace('-','_') for n in schema.PRESETS['public-api']])
        self.assertTrue(all('IF NOT EXISTS' in x['cql'] for x in snapshot['program']))

    def test_quoted_reserved_column_primary_key_clustering_index_and_repeat(self):
        (self.source/'idstore.cql').write_text(QUOTED_CQL)
        self.execute('create');self.execute('start')
        self.execute('service',action='init',key='cassandra')
        self.assertEqual(len(self.docker.ddl),3)
        table=self.docker.schema['table','QuotedKs','QuotedTable']
        columns={c['column_name']:c for c in table['columns']}
        self.assertEqual(columns['token']['kind'],'clustering')
        self.assertEqual(columns['token']['clustering_order'],'desc')
        self.assertIn('Display Name',columns)
        self.assertEqual(self.docker.schema['index','QuotedKs','TokenIndex']['target'],'token')
        self.assertIn('"QuotedKs"."QuotedTable"',table['cql'])
        self.assertIn('("token")',self.docker.ddl[-1])

    def test_quoted_names_preserve_case_escapes_punctuation_whitespace_and_inline_keys(self):
        sql=QUOTED_CQL+'''CREATE TABLE "QuotedKs"."a.b" (
            "a""b,;/*  comment */--x" text PRIMARY KEY, "O'Brien" text, "token" text, "a) WITH CLUSTERING ORDER BY (b" text);
            CREATE INDEX "A""B" ON "QuotedKs"."a.b" ("O'Brien");'''
        program=schema.compile({'synthetic':sql})
        table=program[-2];self.assertEqual(table['name'],'a.b')
        columns={c['column_name']:c for c in table['columns']}
        self.assertEqual(columns['a"b,;/*  comment */--x']['kind'],'partition_key')
        self.assertIn('"a""b,;/*  comment */--x"',table['cql'])
        self.assertIn('"A""B"',program[-1]['cql'])
        self.assertEqual(program[-1]['target'],"O'Brien")
        self.assertEqual(schema.compile({'test':table['cql']})[0],table)
        composite=schema.compile({'test':QUOTED_CQL+'''CREATE TABLE "QuotedKs".composite
            ("token" text, "Key" text, "Order" int, PRIMARY KEY (("token", "Key"), "Order"))
            WITH CLUSTERING ORDER BY ("Order" ASC);'''})[-1]
        self.assertEqual([x['column_name'] for x in composite['columns'] if x['kind']=='partition_key'],['Key','token'])
        query=[]
        schema.verify(dict(kind='table',keyspace="K's",name="T's",columns=[]),lambda q:query.append(q) or '(0 rows)')
        self.assertIn("keyspace_name = 'K''s' AND table_name = 'T''s'",query[0])

    def test_quoted_identifier_case_and_index_target_mismatch_refuse(self):
        table,index=schema.compile({'test':QUOTED_CQL})[1:]
        columns=copy.deepcopy(table['columns']);columns[0]['column_name']='display name'
        output='\n'.join(display_json(v) for v in columns)+'\n(3 rows)'
        with self.assertRaisesRegex(e.Conflict,'differs'):schema.verify(table,lambda query:output)
        for target in ['"TOKEN"','values(token)']:
            output=display_json(dict(kind='COMPOSITES',options={'target':target}))+'\n(1 rows)'
            with self.assertRaises(e.Conflict):schema.verify(index,lambda query:output)
        for bad in ['CREATE TABLE "broken (x text PRIMARY KEY);','CREATE TABLE "QuotedKs".bad ("" text PRIMARY KEY);']:
            with self.assertRaises(e.Conflict):schema.compile({'test':QUOTED_CQL+bad})
        with self.assertRaises(ValueError):schema.compile({'test':QUOTED_CQL+' DROP TABLE "QuotedKs"."QuotedTable";'})

    def test_cqlsh_json_text_escaping_is_decoded_exactly_once(self):
        value={'column_name':'quote" and backslash\\ and literal \\n', 'kind':'regular'}
        output=display_json(value)+'\n(1 rows)'
        self.assertEqual(schema.rows('unused',lambda query:output),[value])
        # Raw JSON containing a single escape is not the promised cqlsh wire format.
        with self.assertRaisesRegex(e.Conflict,'escaping'):
            schema.rows('unused',lambda query:json.dumps({'name':'a"b'})+'\n(1 rows)')
