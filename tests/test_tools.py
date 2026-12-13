"""Run with python -m unittest discover -s tests. All I/O uses local temporary files."""
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from tools import model_lan_server as lan
from tools.verify_exports import verify


class LanServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.path = cls.root / 'demo.gguf'
        cls.body = bytes(range(256)) * 3
        cls.path.write_bytes(cls.body)
        server = lan.make_server(cls.path, ('127.0.0.1', 0))
        cls.addClassCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)
        cls.port = server.server_port

    def fetch(self, url='/file', method='GET', **headers):
        conn = HTTPConnection('127.0.0.1', self.port, timeout=4)
        try:
            conn.request(method, url, headers=headers)
            result = conn.getresponse()
            return result.status, result.headers, result.read()
        finally:
            conn.close()

    def test_reference_and_split(self):
        reference = lan.generate(self.root / 'awai-test.bin')
        self.assertEqual(reference.stat().st_size, 50_000_000)
        self.assertEqual(lan.digest(reference), lan.TEST_DIGEST)
        self.assertEqual(lan.generate(reference), reference)
        for size, manifest in lan.manifests(reference).items():
            self.assertEqual(manifest['sha256'], lan.TEST_DIGEST)
            self.assertEqual(manifest['chunk_size'],size or 50_000_000)
            hashes = []
            with reference.open('rb') as stream:
                while data := stream.read(manifest['chunk_size']):
                    hashes.append(hashlib.sha256(data).hexdigest())
            self.assertEqual(manifest['chunks'], hashes)
            self.assertEqual(len(hashes), 2 if size == 32 * lan.MIB else 1)
        with self.assertRaises(FileExistsError):
            lan.generate(self.path)
        invalid = self.root / 'empty'
        invalid.touch()
        with self.assertRaises(ValueError):
            lan.manifests(invalid)

    def test_manifest_and_head(self):
        checksum = hashlib.sha256(self.body).hexdigest()
        self.assertEqual(json.loads(self.fetch('/manifest.json?chunk_size=0')[2])['chunk_size'],len(self.body))
        for width in (32 * lan.MIB, 64 * lan.MIB):
            status, _, data = self.fetch(f'/manifest.json?chunk_size={width}')
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(data), dict(name='demo.gguf', size=len(self.body),
                             sha256=checksum, chunks=[checksum], chunk_size=width))
        status, headers, data = self.fetch(method='HEAD')
        self.assertEqual((status, data), (200, b''))
        self.assertEqual(int(headers['Content-Length']), len(self.body))
        self.assertEqual(headers['ETag'], '"' + checksum + '"')
        self.assertEqual(headers['Accept-Ranges'], 'bytes')

    def test_resume_and_ranges(self):
        first = self.fetch(Range='bytes=0-175')
        status, head, rest = self.fetch(Range='bytes=176-', **{'If-Range': first[1]['ETag']})
        self.assertEqual((first[0], status), (206, 206))
        self.assertEqual(head['Content-Range'], 'bytes 176-767/768')
        self.assertEqual(first[2] + rest, self.body)
        for request, expected in [('0-767', self.body), ('-26', self.body[-26:]),
                                  ('760-900', self.body[760:]), ('22-22', self.body[22:23])]:
            with self.subTest(request=request):
                status, headers, data = self.fetch(Range='bytes=' + request)
                self.assertEqual((status, data), (206, expected))
                self.assertEqual(int(headers['Content-Length']), len(expected))
        status, _, data = self.fetch(Range='bytes=5-7', **{'If-Range': '"stale"'})
        self.assertEqual((status, data), (200, self.body))

    def test_invalid_requests(self):
        for value in ['bytes=768-', 'bytes=10-7', 'bytes=-', 'bytes=-0',
                      'bytes=0-10,12-25', 'unknown', 'bytes=' + '2' * 30 + '-']:
            status, headers, _ = self.fetch(Range=value)
            self.assertEqual(status, 416)
            self.assertEqual(headers['Content-Range'], 'bytes */768')
        self.assertEqual(self.fetch('/manifest.json?chunk_size=33')[0], 400)
        self.assertEqual(self.fetch('/other')[0], 404)
        self.assertEqual(self.fetch('/../demo.gguf')[0], 404)

    def test_resource_changes(self):
        original = self.path.with_suffix('.saved')
        self.path.rename(original)
        try:
            self.assertEqual(self.fetch()[0], 410)
            self.path.write_bytes(b'changed')
            self.assertEqual(self.fetch()[0], 409)
        finally:
            original.replace(self.path)


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'demo_42.jsonl'
        self.side = self.path.with_suffix('.sha256')

    def write(self, events):
        rows = [dict(run_id='demo', seq=n, **row) for n, row in enumerate(events, 1)]
        self.publish(rows)
        return rows

    def publish(self, rows):
        data = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows).encode()
        self.path.write_bytes(data)
        self.side.write_text(hashlib.sha256(data).hexdigest() + '  ' + self.path.name + '\n')

    @staticmethod
    def transfers():
        return [dict(item_id=item, status=status, details={'transfer_id': 'demo-' + item})
                for item, events in [('P6', ('started', 'received', 'received', 'verified', 'completed')),
                                     ('P7', ('started', 'queued', 'metrics', 'retry', 'received', 'completed'))]
                for status in events]

    def test_transfer_intermediates_and_digest(self):
        self.write(self.transfers())
        self.assertTrue(verify(self.path, ('P6', 'P7'))['ok'])
        self.assertFalse(verify(self.path, ('P6', 'P7', 'P1'))['ok'])
        self.path.write_bytes(self.path.read_bytes() + b'\n')
        self.assertIn('SHA-256 mismatch', verify(self.path)['issues'])
        self.side.unlink()
        self.assertFalse(verify(self.path)['ok'])

    def test_order_and_failure_states(self):
        rows = self.write(self.transfers())
        for adapted in (rows[:-1], rows[1:], rows[:3] + rows[2:], list(reversed(rows)),
                        [dict(rows[0], run_id='wrong')] + rows[1:],
                        [*rows[:-1], dict(rows[-1], status='interrupted_unexplained')],
                        [*rows[:-1], dict(rows[-1], status='failed')],
                        [*rows[:-1], dict(rows[-1], status='unknown')]):
            self.publish(adapted)
            self.assertFalse(verify(self.path)['ok'])

    @staticmethod
    def benchmark():
        return [dict(item_id=f'Q{i:02d}', status=status,
                     details=dict(short=(i <= 10 or i % 3 != 0), complete=True, seconds=20.0))
                for i in range(1, 41) for status in ['started', 'completed']]

    def test_nearest_rank_short_p90(self):
        rows = self.write(self.benchmark())
        short = [r for r in rows if r['status'] == 'completed' and r['details']['short']]
        self.assertEqual(len(short), 30)
        for row in short[:3]:
            row['details']['complete'] = False
        self.publish(rows)
        good = verify(self.path, benchmark=True)
        self.assertTrue(good['ok'], good)
        self.assertEqual(good['short_p90_seconds'], 20)
        short[3]['details']['seconds'] = 20.001
        self.publish(rows)
        self.assertFalse(verify(self.path, benchmark=True)['ok'])
        short[3]['details']['complete'] = False
        self.publish(rows)
        self.assertIsNone(verify(self.path, benchmark=True)['short_p90_seconds'])

    def test_benchmark_count_order_and_stability(self):
        events = self.benchmark()
        for altered in (events[:-2], events[2:4] + events[:2] + events[4:],
                        events + events[-2:], events[:-1] + [dict(events[-1], status='failed')]):
            self.write(altered)
            self.assertFalse(verify(self.path, benchmark=True)['ok'])

    def test_malformed_events(self):
        rows = self.write(self.transfers())
        self.publish([dict(rows[0], seq=True)] + rows[1:])
        self.assertFalse(verify(self.path)['ok'])
        self.write([{'item_id': 'P6', 'status': 'received'}])
        self.assertFalse(verify(self.path)['ok'])
        self.write([{'item_id': 'P1', 'status': 'verified'}])
        self.assertFalse(verify(self.path)['ok'])
        rows = self.write(self.benchmark())
        rows[1]['details'] = None
        self.publish(rows)
        self.assertFalse(verify(self.path, benchmark=True)['ok'])
        self.side.write_bytes(b'\xff')
        self.assertFalse(verify(self.path)['ok'])

    def test_switches_and_recovery_protocols(self):
        modes = ('math', 'physics', 'chemistry', 'biology', 'general')
        pairs = [(a, b) for a in modes for b in modes if a != b]
        sw_events = []
        idx = 0
        for r in range(1, 6):
            for a, b in pairs:
                idx += 1
                item = f'SW{idx:03d}'
                sw_events.append(dict(item_id=item, status='started', details={'from': a, 'to': b}))
                sw_events.append(dict(item_id=item, status='completed',
                                      details={'from': a, 'to': b, 'round': r, 'seconds': 0.42}))
        rows = self.write(sw_events)
        res = verify(self.path, switches=True)
        self.assertTrue(res['ok'], res)
        self.assertAlmostEqual(res['max_switch_seconds'], 0.42)
        rows[-1]['details']['seconds'] = 5.01
        self.publish(rows)
        self.assertFalse(verify(self.path, switches=True)['ok'])

        rc_events = []
        for i in range(1, 21):
            item = f'RC{i:02d}'
            rc_events.append(dict(item_id=item, status='started', details={'point': (i - 1) % 2 + 1}))
            rc_events.append(dict(item_id=item, status='completed',
                                  details={'light_preserved': True,
                                           'binary_status': 'skipped' if i == 20 else 'matched'}))
        rows = self.write(rc_events)
        res = verify(self.path, recovery=True)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['recovery'], dict(light_preserved=20, binary_matched=19, binary_skipped=1, binary_diverged=0))
        rows[-1]['details']['binary_status'] = 'diverged'
        self.publish(rows)
        self.assertFalse(verify(self.path, recovery=True)['ok'])
        rows[-1]['details']['binary_status'] = 'matched'
        rows[-1]['details']['light_preserved'] = False
        self.publish(rows)
        self.assertFalse(verify(self.path, recovery=True)['ok'])


if __name__ == '__main__':
    unittest.main()
