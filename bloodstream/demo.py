"""Black-box test against a disposable, loopback-only Moto S3 service."""
import json
import logging
import os
from pathlib import Path
import subprocess
import tempfile

import boto3
from moto.server import ThreadedMotoServer

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get('GEORDI_PORT', 21860))
URL = f"http://127.0.0.1:{PORT}"
BUCKET = "bloodstream"
logging.getLogger("werkzeug").setLevel(logging.ERROR)


def setup():
    s3 = boto3.client("s3", endpoint_url=URL, region_name="us-east-1",
                      aws_access_key_id="test", aws_secret_access_key="test")
    s3.create_bucket(Bucket=BUCKET)
    s3.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps({
        "Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Principal": "*",
            "Action": ["s3:GetObject", "s3:PutObject"],
            "Resource": f"arn:aws:s3:::{BUCKET}/*",
        }]
    }))
    return s3


def exercise(root):
    def run(command, *, failure=False, bucket=BUCKET):
        result = subprocess.run(
            [HERE / "bloodstream", command, root, f"{URL}/{bucket}"],
            text=True, capture_output=True, timeout=15,
        )
        if failure:
            assert result.returncode != 0 and not result.stdout, result
        else:
            assert result.returncode == 0, result
            print(result.stdout, end="")
        return result.stdout

    s3 = setup()
    assert "Live red inbox: 2 messages" in run("seed")
    initial = run("read")
    files = {p.name: p.read_bytes() for p in root.glob("*.seg")}
    assert len(files) == 2
    run("archive", bucket="absent", failure=True)
    assert run("read") == initial
    run("archive")
    assert not list(root.glob("*.seg"))
    assert "evicted 0" in run("archive")
    for key, data in files.items():
        assert s3.get_object(Bucket=BUCKET, Key=key)["Body"].read() == data
    assert run("read") == initial.replace("remote=0 local=2", "remote=2 local=0")
    run("append")
    mixed = run("read")
    assert "records=7 remote=2 local=1" in mixed
    assert mixed.splitlines()[:-1] == [
        "1 evt.red.post hello", "2 evt.red.react 🩸", "3 evt.blue.post world",
        "4 evt.blue.edit world!", "5 evt.red.post back online",
        "6 evt.blue.react 🔥", "7 evt.red.edit in the tail",
    ]
    blue = next(k for k in files if k.startswith("3-"))
    s3.delete_object(Bucket=BUCKET, Key=blue)
    run("read", failure=True)
    assert "records=4 remote=1 local=1" in run("filtered")
    s3.put_object(Bucket=BUCKET, Key=blue, Body=b"broken")
    run("read", failure=True)
    assert "records=3 remote=0 local=1" in run("recent")
    s3.put_object(Bucket=BUCKET, Key=blue, Body=files[blue])
    assert run("read") == mixed
    for path in [next(root.glob("*.seg")), root / "manifest.json"]:
        original = path.read_bytes()
        path.write_bytes(original[:len(original) // 2])
        run("read", failure=True)
        path.write_bytes(original)
    assert run("read") == mixed
    run("archive")
    expected = run("read")
    assert expected.splitlines()[:-1] == mixed.splitlines()[:-1]
    run("restore", failure=True)  # never overwrite an active stream
    for path in root.iterdir():
        path.unlink()
    assert not list(root.iterdir())
    run("read", failure=True)
    checkpoint = s3.get_object(Bucket=BUCKET, Key="checkpoint.json")["Body"].read()
    s3.put_object(Bucket=BUCKET, Key="checkpoint.json", Body=checkpoint[:-5])
    run("restore", failure=True)
    assert not list(root.iterdir())
    s3.put_object(Bucket=BUCKET, Key="checkpoint.json", Body=checkpoint)
    s3.delete_object(Bucket=BUCKET, Key=blue)
    run("restore", failure=True)
    assert not list(root.iterdir())
    s3.put_object(Bucket=BUCKET, Key=blue, Body=files[blue])
    run("restore")
    assert sorted(p.name for p in root.iterdir()) == ["7.wal", "manifest.json"]
    assert run("read") == expected
    run("append")
    continued = run("read")
    assert continued.splitlines()[:7] == mixed.splitlines()[:-1]
    assert continued.splitlines()[7:-1] == [
        "8 evt.red.post back online", "9 evt.blue.react 🔥", "10 evt.red.edit in the tail",
    ]
    root = root / "auto"
    root.mkdir()
    assert "Checkpointed" in run("auto", bucket="bloodstream/auto")
    assert not list(root.glob("*.seg"))
    assert "records=2 remote=1" in run("read", bucket="bloodstream/auto")
    root = root.parent / "batch"
    root.mkdir()
    run("batch", bucket="bloodstream/batch")
    for path in root.iterdir():
        path.unlink()
    assert "next sequence 6" in run("check_batch", bucket="bloodstream/batch")
    print("Empty-disk recovery and continued writes passed")


if __name__ == "__main__":
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=PORT, verbose=False)
    server.start()
    try:
        with tempfile.TemporaryDirectory(dir=HERE.parent / ".context") as tmp:
            exercise(Path(tmp))
    finally:
        server.stop()
