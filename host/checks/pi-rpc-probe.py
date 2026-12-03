import subprocess,json,selectors,time,sys
p=subprocess.Popen(sys.argv[1:]+['/home/agent/.local/bin/pi','--mode','rpc','--no-session'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
s=selectors.DefaultSelector();s.register(p.stdout,selectors.EVENT_READ);s.register(p.stderr,selectors.EVENT_READ)
try:
 p.stdin.write(json.dumps({'id':'scratch-skills','type':'get_commands'})+'\n');p.stdin.flush()
 until=time.monotonic()+25
 while time.monotonic()<until:
  for key,_ in s.select(1):
   line=key.fileobj.readline()
   if not line:s.unregister(key.fileobj);continue
   try:r=json.loads(line)
   except ValueError:continue
   if r.get('command')=='get_commands':
    assert r['success'],r
    skills=[c for c in r['data']['commands'] if c['source']=='skill']
    assert sorted(c['name'] for c in skills)==['skill:kms-connect','skill:kms-run'],skills
    print(json.dumps({'rpcCommand':'get_commands','success':True,'skills':skills},indent=2));raise SystemExit(0)
 raise RuntimeError('No get_commands response')
finally:
 p.terminate()
 try:p.wait(timeout=3)
 except subprocess.TimeoutExpired:p.kill();p.wait()
