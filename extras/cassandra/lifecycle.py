"""Managed Cassandra with optional operator-snapshotted Public API schema init."""
import importlib.util
from pathlib import Path
import fenced_model as m
from fenced_environment import trusted_plugin, require
from fenced_managed_services import Adapter as Managed
from fenced_service_init import Initialization, load_source

class Adapter(Managed):
    def __init__(self,env):
        super().__init__(env,'cassandra',m.catalog()['cassandra'])
        self.initialization=Initialization(env,self.key)
    def schema_module(self):
        here=Path(__file__).resolve().parent
        source=here.parent/'host-extras/public-api-schema.py' if here.name=='model-capabilities' else here.parent/'agent-public-api-runtime/schema.py'
        trusted_plugin(source,self.env.roots)
        spec=importlib.util.spec_from_file_location('fenced_public_api_schema',source)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
    def validate_create(self):
        config=self.config().get('init')
        if not config:return
        module=self.schema_module();require(config['schema'] in module.PRESETS,'unknown Cassandra schema preset')
        self.pending_init=load_source(self.env,config,module.PRESETS[config['schema']],module.compile)
        if self.env.record:self.initialization.accept(self.pending_init)
    def prepare_create(self):self.prepare_update()
    def prepare_update(self):
        config=self.config().get('init')
        if config:
            if not hasattr(self,'pending_init'):self.validate_create()
            self.initialization.snapshot(self.pending_init,config)
    def ensure(self,credentials=None):self.prepare_update()
    def transport_ready(self):super().ready()
    def ready(self,attempts=None):
        super().ready(attempts)
        if self.config().get('init'):self.initialization.require_complete(self.config()['init'])
    def initialize_service(self):
        config=self.config().get('init')
        if not config:return
        self.transport_ready()
        cid=self.env.resource(self.key)['id']
        def execute(cql):
            return self.env.docker.call('container','exec','-i',cid,'timeout','40','cqlsh','127.0.0.1','9042','--no-color','--request-timeout=30',input=cql+'\n')
        self.initialization.run(config,lambda program,verified:self.schema_module().apply(program,execute,verified))
    def retire(self):self.initialization.retire()
