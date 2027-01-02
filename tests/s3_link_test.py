"""Small, independent checks of the HTTP model. No voters needed."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import socket
import threading
import time
import unittest

from s3_link import Link, serve
from split_test import PORT


def request(op, body=None, headers=None, timeout=3):
    conn = HTTPConnection('127.0.0.1', PORT+9, timeout=timeout)
    try:
        conn.request(op, '/object', body, headers or {})
        response = conn.getresponse()
        return response.status, response.read(), response.getheader('ETag')
    finally:
        conn.close()


create = {'If-None-Match': '*'}


class Model(unittest.TestCase):
    def test_virtual_time(self):
        for weight in (1, 4):
            link = Link(1)
            link.now = 0
            size = 2**20
            link.active = [(size, 1), (size/weight, weight)]
            link.advance(1)
            self.assertAlmostEqual(link.position, size/(1+weight))
            link.advance(1+1/weight)
            self.assertEqual(len(link.active), int(weight > 1))
            link.advance(2)
            self.assertEqual(link.shared_bytes, size*(1+1/weight))
            self.assertEqual(link.active, [])
            self.assertAlmostEqual(link.position, size)

    def test_jitter(self):
        def sample(seed):
            with serve(PORT+9, seed, 10, 4, 0) as store:
                return [store.delay('GET', '/object') for _ in range(32)]
        delays = sample(35)
        self.assertEqual(delays, sample(35))
        self.assertNotEqual(delays, sample(36))
        self.assertTrue(.006 <= min(delays) < .008 < .012 < max(delays) <= .014)

    def test_logical_jitter(self):
        def delays(checksum):
            with serve(PORT+9, 37, 5, 2, 0) as store:
                return [store.delay('PUT', f'/{kind}/12-{checksum}.seg')
                        for kind in ('slots', 'packs')]
        self.assertEqual(delays(1), delays(22))

    def test_stalled_link(self):
        with self.assertRaisesRegex(TimeoutError, 'pending'):
            with serve(PORT+9, 37, 0, 0, .000001, grace=.05) as store:
                with self.assertRaises(socket.timeout):
                    request('PUT', b'x'*1024, create, .1)
        self.assertFalse(store.objects)

    def test_concurrent_cas(self):
        with serve(PORT+9, 0, 0, 0, 0) as store:
            barrier = threading.Barrier(2)

            def delay(*args):
                barrier.wait(timeout=2)  # would break on a serialized server
                return 0

            store.delay = delay
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda b: request('PUT', b, create)[0], [b'a', b'b']))
            self.assertEqual(sorted(results), [200, 412])
            self.assertEqual(store.stats['upload'], 2)

    def test_late_put(self):
        with serve(PORT+9, 0, 0, 0, 0) as store:
            self.assertEqual(request('PUT', b'a', create)[0], 200)
            match = {'If-Match': request('GET')[2]}
            entered = threading.Event()
            release = threading.Event()
            transfer = store.link.transfer

            def hold(size, weight):
                if size == 4:
                    entered.set()
                    self.assertTrue(release.wait(3))
                transfer(size, weight)

            store.link.transfer = hold
            try:
                with self.assertRaises(socket.timeout):
                    request('PUT', b'late', match, .1)
                self.assertTrue(entered.wait(1))
                self.assertEqual(request('PUT', b'b', match)[0], 200)
            finally:
                release.set()
        # Exiting serve waits for application, including disconnected requests.
        self.assertEqual(store.stats['preconditions'], 1)
        self.assertEqual(store.objects['/object'][0], b'b')

    def test_lost_reply(self):
        with serve(PORT+9, 0, 0, 0, 0) as store:
            applied = threading.Event()
            release = threading.Event()

            def hold_reply(size, weight):
                # Empty response transfer follows the CAS.
                if not size:
                    applied.set()
                    release.wait(3)

            store.link.transfer = hold_reply
            try:
                with self.assertRaises(socket.timeout):
                    request('PUT', b'first', create, .1)
                self.assertTrue(applied.wait(1))
            finally:
                release.set()
            self.assertEqual(request('PUT', b'second', create)[0], 412)
            self.assertEqual(request('GET')[1], b'first')

    def test_real_clock(self):
        size = 256*1024
        with serve(PORT+9, 37, 40, 0, 1) as store:
            start = time.monotonic()
            self.assertEqual(request('PUT', b'x'*size, create)[0], 200)
            put = time.monotonic()-start
            start = time.monotonic()
            code, data, _ = request('GET', headers={'Range': 'bytes=100-65635'})
            partial = time.monotonic()-start
            self.assertEqual((code, len(data)), (206, 65536))
            start = time.monotonic()
            with ThreadPoolExecutor(2) as pool:
                reads = list(pool.map(request, ['GET', 'GET']))
            shared = time.monotonic()-start
            self.assertEqual([len(r[1]) for r in reads], [size, size])
            self.assertEqual(store.stats['download'], 2*size+65536)
            self.assertGreater(store.link.shared_bytes, size)
            print('PUT, Range, two GETs (seconds)', put, partial, shared)
            for actual, expected in zip((put, partial, shared), (.29, .1025, .54)):
                self.assertTrue(expected-.002 <= actual < expected+.15, actual)


if __name__ == '__main__':
    unittest.main()
