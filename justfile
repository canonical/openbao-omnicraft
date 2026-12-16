# Override the shared lint-grafana recipe: `go install module@version` fails because
# dashboard-linter v0.1.1's go.mod contains replace directives, so use the upstream
# prebuilt release binary instead (no Go toolchain required).
lint-grafana:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "linting Grafana dashboards..."

    arch="$(uname -m)"
    case "$arch" in
        x86_64) arch="amd64" ;;
        aarch64) arch="arm64" ;;
    esac
    tmpdir="$(mktemp -d)"
    curl -fsSL "https://github.com/grafana/dashboard-linter/releases/download/v0.1.1/dashboard-linter_0.1.1_linux_${arch}.tar.gz" \
        | tar -xz -C "$tmpdir"
    "$tmpdir/dashboard-linter" lint "$GRAFANA_DASHBOARD_FILE_PATH" --strict -c grafana.lint
    rm -rf "$tmpdir"

# Prepare the host for the integration test suite in TEST_MODULES on SUBSTRATE.
pre-integration-test:
    #!/usr/bin/env bash
    set -euo pipefail
    SUBSTRATE="${SUBSTRATE:?SUBSTRATE must be machine or k8s}"

    if [ "$SUBSTRATE" = "machine" ] && [ "${TEST_MODULES:-}" = "test_backup_microceph" ]; then
        echo "Installing MicroCeph snap..."
        sudo snap install microceph
        sudo snap refresh --hold microceph

        echo "Bootstrapping MicroCeph cluster..."
        sudo microceph cluster bootstrap

        echo "Adding loop-file backed OSDs..."
        sudo microceph disk add loop,4G,3

        echo "Waiting for MicroCeph cluster to be healthy..."
        sudo microceph.ceph status
        health=""
        for i in $(seq 1 30); do
          health=$(sudo microceph.ceph health --format json | jq -r '.status')
          if [ "$health" = "HEALTH_OK" ]; then
            echo "Cluster is healthy."
            break
          fi
          echo "Waiting for cluster health... (attempt $i/30, current: $health)"
          sleep 10
        done
        if [ "$health" != "HEALTH_OK" ]; then
          echo "ERROR: Cluster did not become healthy after 300 seconds"
          exit 1
        fi

        echo "Enabling RGW (S3-compatible gateway) on port 7480..."
        sudo microceph enable rgw --port 7480

        echo "Waiting for RGW to be ready..."
        rgw_ready=false
        for i in $(seq 1 30); do
          if curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:7480 | grep -q "200\|403"; then
            echo "RGW is responding."
            rgw_ready=true
            break
          fi
          echo "Waiting for RGW... (attempt $i/30)"
          sleep 5
        done
        if [ "$rgw_ready" != "true" ]; then
          echo "ERROR: RGW did not become ready after 150 seconds"
          exit 1
        fi

        echo "Creating S3 user for OpenBao integration tests..."
        sudo microceph.radosgw-admin user create \
          --uid=openbaomicrocephtest \
          --display-name="OpenBao MicroCeph Test" \
          --access-key=openbaomicrocephtest \
          --secret-key=openbaomicrocephtest

        echo "Creating S3 bucket..."
        sudo apt-get install -y -qq s3cmd > /dev/null
        s3cmd --access_key=openbaomicrocephtest \
          --secret_key=openbaomicrocephtest \
          --host=127.0.0.1:7480 \
          --host-bucket="127.0.0.1:7480/%(bucket)" \
          --no-ssl \
          mb s3://openbao-microceph-test

        echo "MicroCeph RGW setup complete."
        sudo microceph status
    fi

    if [ "$SUBSTRATE" = "machine" ] && [ "${TEST_MODULES:-}" = "test_pkcs11_hsm" ]; then
        sudo snap install softhsm
        sudo apt-get update -qq
        sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq opensc
        softhsm.softhsm2-util --version
        pkcs11-tool --version || true
    fi

    # Without a rock built in this run, the published upstream-source image is pulled.
    if [ "$SUBSTRATE" = "k8s" ] && [ -n "${ROCK_FILE_NAME:-}" ]; then
        ROCK="$ROCK_FILE_NAME"
        IMAGE=$(yq '.resources.openbao-image.upstream-source' charm/charmcraft.yaml)
        echo "Importing ${ROCK} as ${IMAGE}"
        sudo rockcraft.skopeo --insecure-policy copy "oci-archive:${ROCK}" "docker-archive:rock/openbao-rock.tar:${IMAGE}"
        sudo /snap/k8s/current/bin/ctr --address /run/containerd/containerd.sock --namespace k8s.io images import rock/openbao-rock.tar
        rm rock/openbao-rock.tar

        sudo /snap/k8s/current/bin/ctr --address /run/containerd/containerd.sock --namespace k8s.io images list -q
    fi
# Override the shared build-charm recipe: `charmcraft fetch-libs` fails when
# charmcraft.yaml declares no charm-libs, as in the KV requirer test charm, whose
# libraries all come from PyPI. Fetch Charmhub libraries only when some are declared.
[private]
build-charm:
    #!/usr/bin/env bash
    set -euo pipefail

    if grep -q '^charm-libs:' charmcraft.yaml; then
        charmcraft fetch-libs
    fi
    charmcraft pack --verbose

# Override the shared test-integration-charm recipe: our charm integration tests
# take the built artifact under test (the snap or the rock) via --resource-path,
# and SUBSTRATE (machine or k8s) selects the suite under tests/integration.
[private]
test-integration-charm:
    #!/usr/bin/env bash
    set -euo pipefail
    SUBSTRATE="${SUBSTRATE:?SUBSTRATE must be machine or k8s}"
    echo "running $SUBSTRATE integration test for $CHARM_FILE_NAME"

    uv tool install tox --with tox-uv
    args=(--charm_path "$CHARM_FILE_NAME")
    if [ -n "${ROCK_FILE_NAME:-}" ]; then
        args+=(--resource-path "$ROCK_FILE_NAME")
    fi
    if [ -n "${KV_REQUIRER_CHARM_FILE_NAME:-}" ]; then
        args+=(--kv_requirer_charm_path "$KV_REQUIRER_CHARM_FILE_NAME")
    fi
    if [ -n "${INTEGRATION_LOGS_DIR:-}" ]; then
        args+=(--juju-dump-logs "$INTEGRATION_LOGS_DIR/juju-debug-logs")
    fi
    if [ -n "${TEST_MODULES:-}" ]; then
        # Run only the suites named in TEST_MODULES (space-separated module
        # names, with or without the .py suffix) by ignoring every other
        # module of the suite. tox always passes the whole directory to
        # pytest, so restriction must happen via --ignore.
        for f in tests/integration/"$SUBSTRATE"/test_*.py; do
            name="$(basename "$f" .py)"
            keep=false
            for m in ${TEST_MODULES}; do
                if [ "${m%.py}" = "$name" ]; then
                    keep=true
                fi
            done
            if [ "$keep" = false ]; then
                args+=(--ignore="$f")
            fi
        done
    fi
    SUBSTRATE="$SUBSTRATE" tox -e integration -- "${args[@]}"

# Run custom tests for the rock
test-integration-rock:
    #!/usr/bin/env bash
    image_name="$(yq '.name' rockcraft.yaml)"
    echo "image_name=${image_name}" >> $GITHUB_ENV
    version="$(yq '.version' rockcraft.yaml)"
    echo "version=${version}" >> $GITHUB_ENV
    rock_file=$(ls *.rock | tail -n 1)

    sudo rockcraft.skopeo \
        --insecure-policy \
        copy \
        oci-archive:"${rock_file}" \
        docker-daemon:"${image_name}-rock:test"
    pip install tox
    cd tests && tox -e integration

# Run custom tests for the snap
test-integration-snap:
    #!/usr/bin/env bash
    SNAP_NAME=$(ls *.snap)
    echo "Installing snap $SNAP_NAME"
    sudo snap install --dangerous $SNAP_NAME

    sudo snap start openbao.server
    sleep 30

    sudo apt-get update
    sudo apt-get install -y net-tools
    # Check if a service is listening on port 8200
    if netstat -tuln | grep ':8200'; then
    echo "Service is listening on port 8200"
    else
    echo "Service is NOT listening on port 8200"
    exit 1
    fi
