import copy
import json
from pathlib import Path
import tempfile
import unittest

from always_on_agent.pilot import load_manifest


class PilotManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'manifest.json'
        self.manifest = {
            'suite': 'test',
            'tasks': [
                {'id': 'dev', 'split': 'development', 'prompt': 'Fix it',
                 'files': {'solution.py': 'pass\n'}, 'check': ['python', '-c', 'pass']},
                {'id': 'heldout', 'split': 'heldout', 'prompt': 'Fix it too',
                 'files': {'solution.py': 'pass\n'}, 'check': ['python', '-c', 'pass'],
                 'lessons': [{'text': 'Use the specification', 'evidence': 'Reviewed fixture'}]},
            ],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, manifest):
        self.path.write_text(json.dumps(manifest))
        return load_manifest(self.path)

    def test_valid_manifest_is_preserved(self):
        loaded, digest = self.load(self.manifest)
        self.assertEqual(loaded, self.manifest)
        self.assertEqual(len(digest), 64)

    def test_rejects_malformed_optional_lessons(self):
        malformed = [
            None,
            {},
            ['lesson'],
            [{}],
            [{'text': '', 'evidence': 'source'}],
            [{'text': 'lesson', 'evidence': '   '}],
            [{'text': 1, 'evidence': 'source'}],
            [{'text': 'lesson', 'evidence': 1}],
        ]
        for lessons in malformed:
            with self.subTest(lessons=lessons):
                manifest = copy.deepcopy(self.manifest)
                manifest['tasks'][0]['lessons'] = lessons
                with self.assertRaises(ValueError):
                    self.load(manifest)

    def test_rejects_empty_and_dot_fixture_names(self):
        for name in ('', '.'):
            with self.subTest(name=name):
                manifest = copy.deepcopy(self.manifest)
                manifest['tasks'][0]['files'] = {name: 'content'}
                with self.assertRaises(ValueError):
                    self.load(manifest)

    def test_empty_data_arguments_are_preserved(self):
        manifest=copy.deepcopy(self.manifest)
        manifest['tasks'][0]['check']=['python','-c','pass','']
        self.assertEqual(self.load(manifest)[0],manifest)

    def test_rejects_empty_and_non_string_check_arguments(self):
        for argument in ('', '   ', None, 1):
            with self.subTest(argument=argument):
                manifest = copy.deepcopy(self.manifest)
                manifest['tasks'][0]['check'] = [argument, '-c', 'pass']
                with self.assertRaises(ValueError):
                    self.load(manifest)


if __name__ == '__main__':
    unittest.main()
