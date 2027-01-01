"""Test an archive outage, a retry, and cold replay after a daemon restart."""
import tempfile
from pathlib import Path

from bloodstream.demo import setup, ThreadedMotoServer, URL
from split_test import DB, HERE, BLOODSTREAM, PORT, process, rpc


def exercise(root):
    bucket = URL + '/bloodstream/log'
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=PORT, verbose=False)
    with process(BLOODSTREAM, root, DB, bucket):
        events = [dict(subject="events.a", payload=f"data {i}") for i in range(65)]
        assert rpc("commit", filter="events.>", batch=events[:64])['head'] == 64
        assert rpc("archive")['status'] == 'unavailable'
        assert list(root.glob("*.seg"))
        assert rpc("commit", filter="events.>", expected=64, batch=events[64:])['head'] == 65
        server.start()
        try:
            setup()
            assert rpc("archive")['status'] == 'ok'
            assert not list(root.glob("*.seg"))
        except BaseException:
            server.stop()
            raise
    try:
        with process(BLOODSTREAM, root, DB, bucket):
            records = rpc("replay")['records'] + rpc("replay", start=65)['records']
            assert records == [dict(sequence=i + 1, **event) for i, event in enumerate(events)]
    finally:
        server.stop()
    print('Archive outage, continued writes, retry and cold replay passed')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        exercise(Path(tmp))
