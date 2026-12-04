"""Protected, bounded service init snapshots and volume-bound retry receipts."""
import hashlib
import os
from pathlib import Path
import fenced_model as m
import fenced_state as state
from fenced_environment import atomic, require
from fenced_impact import digest


def load_source(env, config, names, compiler):
    root=Path(config['source']); files={}
    for name in names:
        path=root/(name+'.cql');m.protected(path,env.roots)
        before=path.stat();require(before.st_size<=65536,'schema file exceeds 64 KiB')
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            with os.fdopen(fd,'rb',closefd=False) as stream:data=stream.read(65537)
            after=os.fstat(fd)
            require((before.st_ino,before.st_size,before.st_mtime_ns)==(after.st_ino,after.st_size,after.st_mtime_ns) and
                    path.stat().st_ino==after.st_ino,'schema source changed while reading')
        finally:os.close(fd)
        files[name]=data.decode('utf-8')
    require(sum(len(x.encode()) for x in files.values())<=131072,'schema bundle exceeds 128 KiB')
    program=compiler(files)
    return dict(schema=config['schema'],digest=digest(files),program=program)


class Initialization:
    def __init__(self,env,key):
        self.env,self.key=env,key
        self.path=env.directory/(key+'-init.json')
        self.receipt_path=env.directory/(key+'-init-receipt.json')
    def receipt(self):
        v=state.read_json(self.receipt_path,self.env.roots)
        if v:
            m.fields(v,('version','environment_id','volume_id','digest','complete'))
            require(v['version']==1 and v['environment_id']==self.env.record['environment_id'],'init receipt identity mismatch')
            m.identifier(v['volume_id']);state._digest(v['digest']);require(type(v['complete']) is bool,'invalid init receipt')
        return v
    def accept(self,value):
        receipt=self.receipt()
        require(not receipt or receipt['digest']==value['digest'],'schema hash changed after initialization began; explicit migration required')
    def snapshot(self,value,config):
        self.accept(value)
        atomic(self.path,dict(version=1,environment_id=self.env.record['environment_id'],config=config,program_digest=digest(value['program']),**value))
    def load(self,config):
        v=state.read_json(self.path,self.env.roots)
        require(v is not None,'schema snapshot missing; run fenced create')
        m.fields(v,('version','environment_id','config','schema','digest','program','program_digest'))
        require(v['version']==1 and v['environment_id']==self.env.record['environment_id'] and v['config']==config,'schema snapshot differs; run fenced create')
        state._digest(v['digest']);require(type(v['program']) is list and v['program'],'invalid schema snapshot')
        require(digest(v['program'])==v['program_digest'], 'schema snapshot program changed')
        return v
    def require_complete(self,config):
        snapshot=self.load(config);receipt=self.receipt()
        require(receipt and receipt['complete'] and receipt['digest']==snapshot['digest'] and
                receipt['volume_id']==self.env.resource(self.key+'-data')['id'],
                'schema initialization pending; host must run fenced service init '+self.key+' --env '+self.env.name)
    def run(self,config,apply):
        snapshot=self.load(config);self.accept(snapshot);receipt=self.receipt()
        volume=self.env.resource(self.key+'-data')['id']
        require(not receipt or receipt['volume_id']==volume,'schema data volume identity changed')
        if receipt and receipt['complete']:
            apply(snapshot['program'],True); return
        # Intent before every possible DDL effect. Retry verifies existing definitions.
        atomic(self.receipt_path,dict(version=1,environment_id=self.env.record['environment_id'],volume_id=volume,digest=snapshot['digest'],complete=False))
        apply(snapshot['program'],False)
        atomic(self.receipt_path,dict(version=1,environment_id=self.env.record['environment_id'],volume_id=volume,digest=snapshot['digest'],complete=True))
    def retire(self):
        for path in (self.path,self.receipt_path):
            state.check_path(path,self.env.roots)
            if path.exists():path.unlink()
