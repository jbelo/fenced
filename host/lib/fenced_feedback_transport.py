"""Bounded bidirectional JSONL feedback protocol; no remote shell interpolation."""
import json
import os
import select
import subprocess
import time
import uuid

import fenced_feedback as f
import fenced_model as m
import fenced_state as state

MAX_LINE = 512 * 1024
TIMEOUT = 60


class Wire:
    def __init__(self, stream, timeout=TIMEOUT):
        self.stream, self.timeout, self.buffer = stream, timeout, b''
        self.fd = stream.fileno()
        os.set_blocking(self.fd, False)

    def read(self, eof=False):
        deadline = time.monotonic() + self.timeout
        while b'\n' not in self.buffer:
            if len(self.buffer) > MAX_LINE: raise f.DiagnosticConflict('oversized feedback frame')
            wait = deadline - time.monotonic()
            if wait <= 0 or not select.select([self.fd], [], [], wait)[0]: raise TimeoutError('feedback read timeout')
            chunk = os.read(self.fd, 65536)
            if not chunk:
                if eof and not self.buffer: return None
                raise OSError('incomplete feedback stream')
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        f.require(len(line) <= MAX_LINE, 'oversized feedback frame')
        try:
            value = json.loads(line.decode('utf-8'), object_pairs_hook=state._pairs,
                               parse_constant=lambda _: f.require(False, 'invalid JSON constant'))
        except (ValueError, UnicodeError, RecursionError): raise f.DiagnosticConflict('invalid feedback JSON')
        f.require(type(value) is dict, 'invalid feedback frame')
        return value

    def send(self, value):
        data = (json.dumps(value, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
        f.require(len(data) <= MAX_LINE, 'oversized outgoing frame')
        deadline = time.monotonic() + self.timeout
        while data:
            wait = deadline - time.monotonic()
            if wait <= 0 or not select.select([], [self.fd], [], wait)[1]: raise TimeoutError('feedback write timeout')
            written = os.write(self.fd, data)
            data = data[written:]


def export(stdin, stdout):
    with f.lock('source'):
        source = f.Source(); source.capture()
        items = source.pending(); batch = str(uuid.uuid4()); identity = f.host_id()
        writer, reader = Wire(stdout), Wire(stdin)
        writer.send({'type':'hello', 'version':1, 'source_host_id':identity, 'batch_id':batch})
        for item in items:
            p = {k:v for k,v in item['provenance'].items() if k not in ('version', 'source_host_id')}
            writer.send({'type':'draft', 'id':item['id'], 'provenance':p, 'content_base64':item['content_base64']})
        counts = source.counts()
        remaining = None if counts['pending'] is None else max(0, counts['pending']-len(items))
        writer.send({'type':'batch_end', 'batch_id':batch, 'count':len(items), 'remaining':remaining,
                     'inventory':counts, 'errors':source.errors})
        ack = reader.read()
        m.fields(ack, ('type','version','batch_id','decisions'))
        f.require(ack['type']=='ack' and ack['version']==1 and ack['batch_id']==batch, 'invalid acknowledgement batch')
        f.require(reader.read(eof=True) is None, 'unexpected extra acknowledgement frame')
        source.ack(ack['decisions'], {item['id'] for item in items})
        writer.send({'type':'ack_result', 'batch_id':batch,
                     'filed':sum(d['outcome']=='filed' for d in ack['decisions']),
                     'rejected':sum(d['outcome']=='rejected' for d in ack['decisions']),
                     'inventory':source.counts()})
        return f.errors_code(source.errors)


def receive(reader, writer, hub, remote, close_input):
    hello = reader.read(); m.fields(hello, ('type','version','source_host_id','batch_id'))
    f.require(hello['type']=='hello' and type(hello['version']) is int and hello['version']==1, 'unsupported feedback protocol')
    m.identifier(hello['source_host_id']); m.identifier(hello['batch_id'])
    pins = f.private(hub.directory / 'sources')
    pin_path = pins / (remote['name']+'.json')
    pin = f.read(pin_path)
    f.require(pin is None or pin == {'source_host_id':hello['source_host_id'], 'target':remote['target']}, 'remote identity/target changed')
    items = []; size = 0; ids = set()
    while True:
        message = reader.read()
        if message.get('type') == 'batch_end':
            m.fields(message, ('type','batch_id','count','remaining'), ('inventory','errors'))
            f.require(message['batch_id']==hello['batch_id'] and type(message['count']) is int and message['count']==len(items), 'invalid batch end')
            f.require(message['remaining'] is None or (type(message['remaining']) is int and message['remaining'] >= 0), 'invalid remaining count')
            break
        m.fields(message, ('type','id','provenance','content_base64'))
        f.require(message['type']=='draft' and type(message['provenance']) is dict, 'unexpected feedback frame')
        f.require('source_host_id' not in message['provenance'] and 'version' not in message['provenance'], 'provenance source override')
        item = {k:v for k,v in message.items() if k!='type'}
        item['provenance'] = {**item['provenance'], 'version':1, 'source_host_id':hello['source_host_id']}
        data = f.validate_snapshot(item)
        size += len(data)
        f.require(len(items)<f.MAX_FILES and size<=f.MAX_BATCH and item['id'] not in ids, 'batch limit/duplicate exceeded')
        ids.add(item['id']); items.append(item)
    checked_counts(message.get('inventory'))
    checked_errors(message.get('errors', []))
    # Pin only after an entire valid batch, never from unvalidated command output.
    if pin is None: f.atomic(pin_path, {'source_host_id':hello['source_host_id'], 'target':remote['target']})
    decisions = []; duplicates = 0
    for item in items:
        decision, duplicate = hub.file(item, remote['name'])
        decisions.append(decision); duplicates += duplicate
    writer.send({'type':'ack','version':1,'batch_id':hello['batch_id'],'decisions':decisions})
    close_input()
    result = reader.read()
    m.fields(result, ('type','batch_id','filed','rejected'), ('inventory',))
    expected = {key:sum(d['outcome']==key for d in decisions) for key in ('filed','rejected')}
    f.require(result['type']=='ack_result' and result['batch_id']==hello['batch_id'] and
              all(type(result[key]) is int and result[key]==expected[key] for key in expected), 'invalid acknowledgement result')
    f.require(reader.read(eof=True) is None, 'unexpected feedback trailing output')
    return {'name':remote['name'], **expected, 'duplicate':duplicates, 'observed_at':f.now(),
            'inventory':checked_counts(result.get('inventory')), 'deferred':message['remaining'],
            'errors': checked_errors(message.get('errors', []))}


def checked_counts(value):
    if value is None: return None
    f.require(type(value) is dict and set(value)=={'pending','rejected','collected','deferred'}, 'invalid inventory')
    f.require(all(v is None or (type(v) is int and 0<=v<=10000) for v in value.values()), 'invalid inventory count')
    return value


def checked_errors(value):
    f.require(type(value) is list and len(value)<=f.MAX_FILES, 'invalid source errors')
    for item in value:
        m.fields(item, ('environment','code')); m.name(item['environment'])
        f.require(item['code'] in ('busy','recovery-required'), 'invalid source error')
    return value


def pull(hub, remote, command=None):
    argv = command or ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                       '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=2',
                       remote['target'], 'fenced collect --export']
    process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        result = receive(Wire(process.stdout), Wire(process.stdin), hub, remote, process.stdin.close)
        code = process.wait(timeout=10)
        f.require(code in (0,3,4) and code==f.errors_code(result['errors']), 'remote export failed')
        return result
    finally:
        if process.poll() is None:
            process.kill(); process.wait()
        process.stdout.close()
        if not process.stdin.closed: process.stdin.close()
