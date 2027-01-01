"""Interactive R3 demo with disposable data and two browser endpoints."""
import tempfile
from r3_test import web_seeds, Cluster, CLIENT, HERE, PORT, process


def demo(c):
    for p in c.ports:
        c.start(p, True)
    leader = c.leader(0)
    first,second=web_seeds(c,leader)
    with process(CLIENT, 'web', first, PORT), process(CLIENT, 'web', second, PORT+4):
        print(f'Open http://127.0.0.1:{PORT} and http://127.0.0.1:{PORT+4}')
        print('Bloodflow and Bloodstream start on separate followers:',first,second)
        print('Use different names and join the same room. Ctrl-C discards demo data.')
        while True:
            leader = c.leader()
            input(f'Press Enter to kill the leader on port {leader}. ')
            c.stop(leader)
            new = c.leader()
            print(f'Leader elected on port {new}. Browser sockets stay open during Bloodstream recovery.')
            input('Press Enter to restart the old member with its original disk. ')
            c.start(leader)
            c.leader()
            print('All three replicas are back.')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=HERE/'.context') as tmp:
        cluster = Cluster(tmp)
        try:
            demo(cluster)
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            cluster.close()
