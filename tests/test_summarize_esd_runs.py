import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from summarize_esd_runs import summarize

AUTO = 'esd-auto-retry.json'
FINAL = 'esd-coreg-rejection.json'
PAIR = dict(reference_acquisition_id='20250616', secondary_acquisition_id='20250123')


def receipt(attempts):
    return dict(schema_version='sarvex-esd-auto-retry/1', status='FAILED', pairs=[
        dict(**PAIR, status='FAILED', error=dict(code='ESD_AUTO_RETRY_FAILED'), attempts=attempts)])


def run(*roots):
    return subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts' / 'summarize_esd_runs.py'), *roots],
                          capture_output=True, encoding='utf-8')


class ReadOnlyTest(unittest.TestCase):
    def test_incomplete(self):
        result = summarize(receipt([dict(code='ESD_BOUND')]))
        self.assertTrue(result['issues'])
        self.assertEqual(result['rejected_attempt_codes'], {})
        self.assertIsNone(result['attempts'][0]['stage'])

    def test_pair_vs_attempt(self):
        doc = receipt([dict(attempt=1, sampling='regular', phase='amplitude', status='REJECTED',
                            code='ESD_AUTO_PRIOR_UNRELIABLE', diagnostics={'patch_count': 6}),
                       dict(attempt=2, sampling='staggered', phase='amplitude', status='REJECTED',
                            code='ESD_AUTO_PRIOR_UNRELIABLE', diagnostics={'range_screen': {
                                'center_pixels': -.125, 'half_width_pixels': .425, 'patch_count': 9}})])
        result = summarize(doc)
        self.assertEqual(result['issues'], [])
        self.assertEqual(result['distinct_failed_secondaries'], ['20250123'])
        self.assertEqual(result['rejected_attempt_codes'], {'ESD_AUTO_PRIOR_UNRELIABLE': 2})
        self.assertAlmostEqual(result['attempts'][1]['abs_center_plus_width_px'], .55)
        doc['pairs'] *= 2
        self.assertTrue(summarize(doc)['issues'])

    def test_duplicate_path_and_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'Проба'
            folder.mkdir()
            (folder / 'x.SAFE').mkdir()
            (folder / 'x.SAFE' / AUTO).write_bytes(b'x')
            (folder / 'large.zip').write_bytes(b'NA')
            dest = folder / FINAL
            dest.write_text(json.dumps(dict(schema_version='sarvex-esd-coreg-rejection/1',
                                             status='REJECTED', code='ESD_SAMPLES', **PAIR)))
            value = run(folder, dest)
            self.assertEqual(value.returncode, 0)
            self.assertEqual(json.loads(value.stdout)['data']['stage'], 'final')

    def test_malformed_or_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run(tmp).returncode, 2)
            (Path(tmp) / AUTO).write_bytes(b'{bad')
            self.assertEqual(run(tmp).returncode, 2)

    def test_unknown_schema(self):
        with self.assertRaises(ValueError):
            summarize({'schema_version': 'unknown'})


if __name__ == '__main__':
    unittest.main()
