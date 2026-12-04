"""Public API's bounded additive CQL subset. No arbitrary migration execution."""
import ast
import json
import re
from fenced_environment import require

PRESETS={'idstore':['idstore'], 'public-api':['idstore','dnsstore','jobstore','quotastore','resourcelockstore',
    'resourcelockstore-v2','bucketstore','inventorystore','eventstore','authstore']}
ID=r'[a-z][a-z0-9_]*'


def split(text,delimiter=','):
    result=[];start=0;depth=0;quote=False;i=0
    while i<len(text):
        c=text[i]
        if c=="'":
            if quote and i+1<len(text) and text[i+1]=="'":i+=2;continue
            quote=not quote
        elif not quote:
            if c in '(<{':depth+=1
            elif c in ')>}':depth-=1
            require(depth>=0,'unbalanced schema syntax')
            if c==delimiter and depth==0:result.append(text[start:i].strip());start=i+1
        i+=1
    require(not quote and depth==0,'unbalanced schema syntax')
    result.append(text[start:].strip());return [v for v in result if v]


def clean(text):
    # Tokenize comments/strings without treating a quoted semicolon as a statement.
    pattern=r"'(?:''|[^'])*'|--[^\n]*|/\*[\s\S]*?\*/|[^'/\-]+|."
    return ''.join(' ' if x.startswith(('--','/*')) else x for x in re.findall(pattern,text))


def ident(value):
    require(re.fullmatch(ID,value) is not None,'only unquoted lower-case schema identifiers are supported');return value


def typename(value):
    value=re.sub(r'\s+','',value.lower())
    require(re.fullmatch(r'[a-z0-9_<>,.]+',value) is not None,'unsupported CQL type')
    return re.sub(r'\bvarchar\b','text',value)


def qualified(value,current):
    parts=value.split('.')
    require(len(parts) in (1,2),'invalid qualified name')
    if len(parts)==1:require(current,'schema needs a keyspace');parts=[current,parts[0]]
    return tuple(map(ident,parts))


def compile(files):
    program=[];seen=set()
    for filename,text in files.items():
        current=None
        for statement in split(clean(text),';'):
            normalized=' '.join(statement.split())
            use=re.fullmatch(r'USE ('+ID+r')',normalized,re.I)
            if use:current=ident(use[1]);continue
            keyspace=re.fullmatch(r'CREATE KEYSPACE(?: IF NOT EXISTS)? ('+ID+r') WITH replication\s*=\s*(\{.*\})(?: AND durable_writes\s*=\s*(true|false))?',normalized,re.I)
            if keyspace:
                name=ident(keyspace[1])
                try:replication=ast.literal_eval(keyspace[2])
                except (ValueError,SyntaxError):raise ValueError('unsupported replication map')
                require(type(replication) is dict and replication and all(type(k) is str and type(v) in (str,int) for k,v in replication.items()),'invalid replication map')
                require(replication.get('class') in ('SimpleStrategy','NetworkTopologyStrategy','org.apache.cassandra.locator.SimpleStrategy','org.apache.cassandra.locator.NetworkTopologyStrategy'),'unsupported replication strategy')
                replication={k:str(v) for k,v in replication.items()};replication['class']='org.apache.cassandra.locator.'+replication['class'].split('.')[-1]
                item=dict(kind='keyspace',keyspace=name,replication=replication,durable_writes=(keyspace[3] or 'true').lower()=='true')
                command=re.sub(r'^CREATE KEYSPACE(?: IF NOT EXISTS)?', 'CREATE KEYSPACE IF NOT EXISTS',normalized,flags=re.I)
            else:
                table=re.fullmatch(r'CREATE TABLE(?: IF NOT EXISTS)? ('+ID+r'(?:\.'+ID+r')?)\s*\((.*?)\)(?: WITH CLUSTERING ORDER BY \((.*)\))?',normalized,re.I)
                index=re.fullmatch(r'CREATE INDEX(?: IF NOT EXISTS)? ('+ID+r') ON ('+ID+r'(?:\.'+ID+r')?)\s*\(('+ID+r')\)',normalized,re.I)
                if table:
                    ks,name=qualified(table[1],current);columns={};primary=None
                    for field in split(table[2]):
                        pk=re.fullmatch(r'PRIMARY KEY\s*\((.*)\)',field,re.I)
                        if pk:require(primary is None,'duplicate primary key');primary=split(pk[1]);continue
                        col=re.fullmatch('('+ID+r')\s+(.+?)( PRIMARY KEY| STATIC)?',field,re.I)
                        require(col is not None,'unsupported column declaration');column=ident(col[1])
                        require(column not in columns,'duplicate column')
                        columns[column]=dict(column_name=column,type=typename(col[2]),kind='static' if (col[3] or '').upper()==' STATIC' else 'regular',position=-1,clustering_order='none')
                        if (col[3] or '').upper()==' PRIMARY KEY':require(primary is None,'duplicate primary key');primary=[column]
                    require(primary is not None,'table primary key required')
                    partition=split(primary[0][1:-1]) if primary[0].startswith('(') and primary[0].endswith(')') else [primary[0]]
                    clustering=primary[1:];require(len(set(partition+clustering))==len(partition+clustering),'duplicate key column')
                    for kind,names in [('partition_key',partition),('clustering',clustering)]:
                        for pos,column in enumerate(names):
                            ident(column);require(column in columns,'missing primary key column')
                            columns[column].update(kind=kind,position=pos,clustering_order='asc' if kind=='clustering' else 'none')
                    if table[3]:
                        for order in split(table[3]):
                            pair=order.split();require(len(pair)==2 and pair[0] in clustering and pair[1].lower() in ('asc','desc'),'invalid clustering order')
                            columns[pair[0]]['clustering_order']=pair[1].lower()
                    item=dict(kind='table',keyspace=ks,name=name,columns=sorted(columns.values(),key=lambda x:x['column_name']))
                    command='CREATE TABLE IF NOT EXISTS '+ks+'.'+name+' ('+table[2]+')'+(' WITH CLUSTERING ORDER BY ('+table[3]+')' if table[3] else '')
                elif index:
                    ks,table_name=qualified(index[2],current);name=ident(index[1]);column=ident(index[3])
                    item=dict(kind='index',keyspace=ks,name=name,table=table_name,target=column)
                    command='CREATE INDEX IF NOT EXISTS '+name+' ON '+ks+'.'+table_name+' ('+column+')'
                else:raise ValueError('unsupported/non-additive CQL; only CREATE KEYSPACE/TABLE/named INDEX and USE are supported')
            identity=(item['kind'],item['keyspace'],item.get('name'))
            require(identity not in seen,'duplicate schema object');seen.add(identity)
            item['cql']=command+';';program.append(item)
    require(program and len(program)<=512,'empty or excessive schema program')
    return program


def rows(query,execute):
    output=execute(query)
    values=[]
    for line in output.splitlines():
        if line.strip().startswith('{'):
            value=json.loads(line.strip());require(type(value) is dict,'invalid schema observation');values.append(value)
    count=re.search(r"\((\d+) rows?\)",output)
    require(count is not None and int(count[1])==len(values),"incomplete Cassandra schema observation")
    return values


def verify(item,execute):
    ks=item['keyspace'];kind=item['kind']
    if kind=='keyspace':
        values=rows("SELECT JSON replication, durable_writes FROM system_schema.keyspaces WHERE keyspace_name = '"+ks+"';",execute)
        expected=dict(replication=item['replication'],durable_writes=item['durable_writes'])
    elif kind=='table':
        values=rows("SELECT JSON column_name, kind, position, type, clustering_order FROM system_schema.columns WHERE keyspace_name = '"+ks+"' AND table_name = '"+item['name']+"';",execute)
        if values:
            for column in values: column['type']=typename(column['type'])
            require(sorted(values,key=lambda x:x['column_name'])==item['columns'],'existing Cassandra table schema differs; migration required')
        return bool(values)
    else:
        values=rows("SELECT JSON kind, options FROM system_schema.indexes WHERE keyspace_name = '"+ks+"' AND table_name = '"+item['table']+"' AND index_name = '"+item['name']+"';",execute)
        expected=dict(kind='COMPOSITES',options={'target':item['target']})
    if values:require(values==[expected],'existing Cassandra schema differs; migration required')
    return bool(values)


def apply(program,execute,verify_only=False):
    # Check every pre-existing object before introducing any new one.
    for item in program:
        present=verify(item,execute)
        require(not verify_only or present, "initialized schema disappeared; recovery required")
    if verify_only:return
    for item in program:
        if not verify(item,execute):execute(item['cql'])
        require(verify(item,execute),'schema creation not observed; retry explicit service init')
