#!/usr/bin/env bash

# Client-only issuer workflows use a local HTTPS server and synthetic tokens.
load ../setup/server.bash

export XRD_PLUGINCONFDIR="$SETUP_DIR/client-plugins"
export X509_CERT_FILE="$CREDENTIALS/ca.pem"
export XRD_TOKEN_CLIENT_SECRET=secret

setup_file() {
    require_plugin libXrdClHttp
    require_commands jq python3

    export TRACE="$BATS_FILE_TMPDIR/trace.jsonl"
    python3 "$BATS_TEST_DIRNAME/token_issuer_mock.py" \
        --cert "$CREDENTIALS/host.pem" --key "$CREDENTIALS/host.key" \
        --trace-file "$TRACE" > "$BATS_FILE_TMPDIR/url" 2> "$BATS_FILE_TMPDIR/issuer.log" 3>&- &
    ISSUER_PID=$!
    wait_for "${SETUP_START_TIMEOUT:-30}" test -s "$BATS_FILE_TMPDIR/url" || {
        cat "$BATS_FILE_TMPDIR/issuer.log" >&2
        return 1
    }
    ISSUER=$(<"$BATS_FILE_TMPDIR/url")
    export ISSUER
}

teardown_file() {
    if [[ -n "${ISSUER_PID:-}" ]]; then
        stop_pid "$ISSUER_PID"
    fi
}

setup() {
    : > "$TRACE"
}

# Check the order of discovery and POST requests, including their wire format.
check_trace() {
    local expected=$1
    jq -es --arg issuer "$ISSUER" --argjson expected "$expected" '
        map([.method, (.url | ltrimstr($issuer)), .content_type, .accept, .body])
        == $expected' "$TRACE"
}

@test "OAuth discovery sends the requested scope to the token endpoint" {
    run -0 xrdtoken oauth --issuer "$ISSUER/oauth-success" \
        --client-id id --scope 'storage.read:/storage/object'
    assert_output 'oauth-token'
    check_trace '[
        ["GET", "/.well-known/oauth-authorization-server/oauth-success", "", "*/*", ""],
        ["POST", "/token/oauth-success", "application/x-www-form-urlencoded", "application/json",
         "grant_type=client_credentials&scope=storage.read%3A%2Fstorage%2Fobject&client_id=id&client_secret=secret"]
    ]'
}

@test "OAuth macaroons use OpenID discovery when OAuth discovery fails" {
    run -0 xrdtoken oauth-macaroon --issuer "davs://${ISSUER#https://}/openid-success" \
        --client-id id --validity 2 "$ISSUER/storage/object"
    assert_output 'openid-token'
    check_trace '[
        ["GET", "/.well-known/oauth-authorization-server/openid-success", "", "*/*", ""],
        ["GET", "/openid-success/.well-known/openid-configuration", "", "*/*", ""],
        ["POST", "/token/openid-success", "application/x-www-form-urlencoded", "application/json",
         "grant_type=client_credentials&scope=LIST%3A%2Fstorage%2Fobject%20DOWNLOAD%3A%2Fstorage%2Fobject&client_id=id&client_secret=secret&expire_in=120"]
    ]'
}

@test "a rejected OAuth request does not retry with a different token type" {
    run ! xrdtoken oauth --issuer "$ISSUER/oauth-failure" \
        --client-id id --scope 'storage.read:/storage/object'
    check_trace '[
        ["GET", "/.well-known/oauth-authorization-server/oauth-failure", "", "*/*", ""],
        ["POST", "/token/oauth-failure", "application/x-www-form-urlencoded", "application/json",
         "grant_type=client_credentials&scope=storage.read%3A%2Fstorage%2Fobject&client_id=id&client_secret=secret"]
    ]'
}

@test "device authorization distinguishes ID and access tokens" {
    run -0 --separate-stderr xrdtoken id --issuer "$ISSUER/device-success" \
        --client-id id --scope 'openid profile'
    assert_output 'device-id-token'
    run -0 --separate-stderr xrdtoken oauth-device --issuer "$ISSUER/device-success" \
        --client-id id --scope 'storage.read:/storage/object'
    assert_output 'device-access-token'
}

@test "explicit device endpoints bypass discovery and support verification_url" {
    run -0 --separate-stderr xrdtoken oauth-device --issuer "$ISSUER/missing-discovery" \
        --device-endpoint "$ISSUER/device/device-success" \
        --token-endpoint "$ISSUER/token/device-success" \
        --client-id id --scope 'storage.read:/storage/object'
    assert_output 'device-access-token'
    run -0 --separate-stderr xrdtoken id --issuer "$ISSUER/missing-discovery" \
        --device-endpoint "$ISSUER/device/device-google" \
        --token-endpoint "$ISSUER/token/device-google" --client-id id --scope openid
    assert_output 'google-device-id-token'
    jq -es 'all(.[]; .method != "GET")' "$TRACE"
}

@test "issuer discovery and fallback share one deadline" {
    run ! xrdtoken oauth --timeout 4 --issuer "$ISSUER/slow-deadline" \
        --client-id id --scope read
    check_trace '[
        ["GET", "/.well-known/oauth-authorization-server/slow-deadline", "", "*/*", ""],
        ["GET", "/slow-deadline/.well-known/openid-configuration", "", "*/*", ""]
    ]'
}

@test "xrdtoken rejects insecure URLs and invalid arguments" {
    run -2 xrdtoken macaroon "http://${ISSUER#https://}/"
    run -2 xrdtoken macaroon --validity -1 "$ISSUER/"
    run -2 xrdtoken macaroon --unknown "$ISSUER/"
    run -2 xrdtoken oauth --issuer "http://${ISSUER#https://}" --client-id id --scope read
}
