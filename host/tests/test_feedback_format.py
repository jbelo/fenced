import datetime
import re
import unittest
import yaml
import test_feedback as base
import fenced_feedback as f

class FeedbackFormatTests(unittest.TestCase):
    setUp=base.FeedbackTests.setUp
    instance=base.FeedbackTests.instance
    execute=base.FeedbackTests.execute
    setup_outbox=base.FeedbackTests.setup_outbox
    write=base.FeedbackTests.write
    def test_collected_date_type_and_missing_title_preserve_body(self):
        self.setup_outbox()
        body='A useful observation.\n\n## Details\nKeep this exactly.\n'
        self.write(content=('---\nstory: Test feedback\n---\n'+body).encode())
        self.assertEqual(f.collect(self.config)['code'],0)
        text=next((self.hubspace/'inbox').glob('*.md')).read_text()
        header,actual=text[4:].split('\n---\n',1)
        self.assertRegex(header,r'(?m)^created: \d{4}-\d{2}-\d{2}$')
        self.assertIs(type(yaml.safe_load(header)['created']),datetime.date)
        self.assertEqual(actual,'# Test feedback\n\n'+body)
    def test_existing_atx_and_setext_headings_are_untouched(self):
        self.setup_outbox()
        bodies=['# Existing title\n\nKeep body.\n','Existing title\n==============\n\nKeep body.\n']
        for i,body in enumerate(bodies):self.write(name=f'test-{i}.md',content=('---\nstory: Test feedback\n---\n'+body).encode())
        self.assertEqual(f.collect(self.config)['code'],0)
        actual=[p.read_text()[4:].split('\n---\n',1)[1] for p in (self.hubspace/'inbox').glob('*.md')]
        self.assertCountEqual(actual,bodies)
    def test_code_and_lower_headings_are_not_h1(self):
        for body in ('## Details\n','```markdown\n# example\n```\n','~~~\nTitle\n===\n~~~\n','    # example\n','\t# example\n','#not-a-heading\n','## Details\n===\n','> Quoted title\n===\n'):
            with self.subTest(body=body):self.assertFalse(f.has_h1(body))
        self.assertTrue(f.has_h1('```\n# code\n```\n\n# Title\n'))
