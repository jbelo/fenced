"""Image PATH preservation without reading or editing a session home."""
import os
import shlex
import subprocess
from unittest.mock import patch
import test_environment as fixtures


class SessionLoginPathTests(fixtures.EnvironmentTests):
    def test_image_path_is_core_owned_and_login_snippet_is_readonly(self):
        image_path='/opt/java/openjdk/bin:/go/bin:/usr/local/go/bin:/usr/local/bin:/usr/bin:/bin'
        self.execute('create')
        original=self.docker.run
        def run(*args):
            if args[:2]==('image','inspect'): return [{'Config':{'Env':['PATH='+image_path]}}]
            return original(*args)
        with patch.object(self.docker,'run',side_effect=run): session=self.execute('session',command='true')
        args=next(c for c in self.docker.calls if c[:2]==('container','create') and session['name'] in c)
        env=dict(args[i+1].split('=',1) for i,a in enumerate(args) if a=='--env')
        expected='/home/agent/.local/bin:'+image_path
        self.assertEqual(env['PATH'],expected);self.assertIn('--read-only',args)
        mount=next(args[i+1] for i,a in enumerate(args) if a=='--mount' and 'dst=/etc/profile.d/zz-fenced-path.sh' in args[i+1])
        self.assertTrue(mount.endswith(',readonly'))
        source=mount.split('src=',1)[1].split(',dst=',1)[0]
        # Emulate /etc/profile's reset, then its profile.d sourcing.
        result=subprocess.run(['/bin/bash','--noprofile','--norc','-c','PATH=/usr/bin:/bin; . '+shlex.quote(source)+'; printf %s "$PATH"'],capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout,expected)
        self.assertFalse((self.home/'.profile').exists())
    def test_profile_quotes_image_path_and_local_bin_is_not_duplicated(self):
        self.execute('create');env=self.instance()
        image_path='/home/agent/.local/bin:/tool/$(false):/tool/with space:/usr/bin:/bin'
        with env.locked(), patch.object(self.docker,'run',return_value=[{'Config':{'Env':['PATH='+image_path]}}]):
            env.images['agent']='sha256:'+'a'*64
            value,profile=env.session_path(env.directory)
        self.assertEqual(value,image_path)
        result=subprocess.run(['/bin/bash','-c','. '+shlex.quote(str(profile))+'; printf %s "$PATH"'],capture_output=True,text=True,check=True)
        self.assertEqual(result.stdout,image_path)
        with patch.object(self.docker,'run',return_value=[{'Config':{'Env':None}}]):
            fallback,_=env.session_path(env.directory)
        self.assertEqual(fallback,'/home/agent/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin')

for name in list(fixtures.EnvironmentTests.__dict__):
    if name.startswith('test_') and name not in SessionLoginPathTests.__dict__:setattr(SessionLoginPathTests,name,None)
