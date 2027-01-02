#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
(cd bloodychat/ui && npm run build)
export PATH="$PWD/.context/.blood/bin:$PATH"
mkdir -p bin
blood --version | grep -F '0.0.30'
blood check
blood lint
blood test
blood build bloodstreamcli.server.main -o bin/bloodstream-server
blood build bloodychat.app.main --release -o bin/bloodychat-node
blood build bloodychat.remote.main -o bin/bloodychat
blood build bloodychat.main -o bloodychat/bloodychat
blood build bloodstreamcli.main -o bloodstream/bloodstream
blood build bloodstreamcli.pipeline.main -o bin/pipeline-client
blood build bloodstreamcli.bloodflow.main --release -o bloodflow/bloodflow
blood build bloodstreamcli.bloodflow.main --release --opt z --lto full -o bloodflow/bloodflow-small
