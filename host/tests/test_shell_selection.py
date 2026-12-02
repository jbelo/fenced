"""Exercise session CLI selection without Docker or real user configuration."""
import contextlib
import importlib.machinery
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

CLI = importlib.machinery.SourceFileLoader(
    'shell_selection_cli', str(Path(__file__).resolve().parents[1] / 'bin/fenced-environment')
).load_module()


class Selected(Exception):
    pass


class ShellSelectionTests(unittest.TestCase):
    def test_selection_order_and_failures(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home):
            os.environ.pop('FENCED_ENV', None)
            directory = Path(home) / '.config/fenced/environments'
            directory.mkdir(parents=True)
            first = directory / 'first.yaml'; first.write_text('{}')
            with patch.object(CLI.env, 'Environment', side_effect=Selected) as factory:
                def selected(args, expected):
                    factory.reset_mock()
                    with self.assertRaises(Selected): CLI.main(['shell', *args])
                    factory.assert_called_once_with(expected)
                def refused(args):
                    factory.reset_mock()
                    with contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(CLI.main(['shell', *args]), 2)
                    factory.assert_not_called()
                selected([], first)
                second = directory / 'second.yaml'; second.write_text('{}')
                refused([])
                os.environ['FENCED_ENV'] = 'second'
                selected([], second)
                selected(['--env', 'first'], first)
                os.environ['FENCED_ENV'] = 'missing'
                refused([])
                selected(['--env', 'first'], first)
                selected(['--manifest', str(second)], second)
                refused(['--env', 'missing'])
                second.unlink()
                refused([])  # No fallback to sole manifest for invalid FENCED_ENV.
                os.environ.pop('FENCED_ENV')
                first.unlink()
                refused([])
