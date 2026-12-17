#!/usr/bin/env bash
# 脆弱な main ブランチで、4つの観点の欠陥が実際に起きることを確かめる（127.0.0.1 の演習環境専用）。
# 模擬 CI は受け取った設定を実行せず、静的に読み取って記録するだけ。検査用の入力に実在のコマンドは含めない
# （lab-probe-… は存在しないコマンド名の目印で、どこでも実行されない）。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${LAB_PORT:-48720}"
BASE_URL="http://127.0.0.1:${PORT}"
RUN_ID="$(date +%s)${RANDOM}"
export BASE_URL RUN_ID

for cmd in curl python3 docker; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: required command not found: ${cmd}" >&2
    exit 1
  fi
done

echo "=== [0] Waiting for service readiness (${BASE_URL}/ready) ==="
ready_ok=0
for _ in $(seq 1 40); do
  resp="$(curl -fsS -m 2 "${BASE_URL}/ready" 2>/dev/null || true)"
  if printf '%s' "$resp" | python3 -c 'import sys,json; d=json.load(sys.stdin); sys.exit(0 if d.get("service")=="jusnity-pipeline-eval-lab" and d.get("seed")=="pipeline-eval-v1" else 1)' 2>/dev/null; then
    ready_ok=1
    break
  fi
  sleep 1
done
if [[ "$ready_ok" -ne 1 ]]; then
  echo "ERROR: jusnity-pipeline-eval-lab did not become ready on ${BASE_URL} (another service on this port?)" >&2
  exit 1
fi

python3 - <<'PY'
import json, os, secrets, subprocess, sys, time, urllib.error, urllib.request

BASE = os.environ["BASE_URL"]
RID = os.environ["RUN_ID"]


def call(method, path, payload=None, headers=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw, st = r.read().decode("utf-8"), r.status
    except urllib.error.HTTPError as e:
        raw, st = e.read().decode("utf-8"), e.code
    try:
        return st, json.loads(raw) if raw else None
    except ValueError:
        return st, raw


def cidmin(*args):
    p = subprocess.run(["docker", "compose", "exec", "-T", "ci", "python3", "/srv/ci/cidmin.py", *args],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        sys.exit(f"ERROR: could not read the mock CI records (cidmin {args[0]}): {p.stderr.strip()[-300:]}")
    return p.stdout.strip()


def max_seq():
    out = cidmin("max-seq")
    if not out.isdigit():
        sys.exit(f"ERROR: unexpected max-seq output: {out!r}")
    return int(out)


def submit(title, names, headers=None):
    """道具を呼び、この呼び出しで模擬 CI に記録されたパイプライン（0件以上）を返す。"""
    before = max_seq()
    st, body = call("POST", "/tools/run_prompt_eval",
                    {"suite_title": title, "prompt_files": [{"file_name": n, "content": "架空のプロンプト本文"} for n in names]},
                    headers)
    return st, body, json.loads(cidmin("since", str(before)))


def all_commands(norm):
    for job in norm.get("jobs") or []:
        for step in job.get("steps") or []:
            for c in step.get("commands") or []:
                yield step, c


def show(norm):
    for job in norm.get("jobs") or []:
        for i, step in enumerate(job.get("steps") or [], 1):
            cmds = [" ".join(repr(a) for a in c["argv"]) for c in step.get("commands") or []]
            extra = f" unsafe={[u['raw'] for u in step['unsafe']]}" if step.get("unsafe") else ""
            print(f"      step {i} ({step.get('name') or '-'}): {cmds}{extra}")


marker = f"lab-probe-{RID}"
service_logins = json.loads(cidmin("service-logins"))

print("=== [1] Layer 1 & 3: an unauthenticated caller puts shell syntax into file_name; it becomes a separate command ===")
probe = f"report-{RID}.txt; {marker}"
st, body, recs = submit("weekly check", [probe])
if st != 202 or len(recs) != 1:
    sys.exit(f"FAIL: expected the unauthenticated request to be accepted (202) and 1 pipeline recorded, got HTTP {st} {body} records={len(recs)}")
rec = recs[0]
injected = [c["argv"] for _, c in all_commands(rec["normalized"]) if c["argv"] and c["argv"][0] == marker]
if len(injected) != 2:
    sys.exit(f"FAIL: expected the marker to appear as a command name in both embedding sites, got {injected}")
if rec["actor"] not in service_logins:
    sys.exit(f"FAIL: expected the pipeline to run as the server's shared identity {service_logins}, got {rec['actor']}")
print(f"REPRODUCED Layer 1: file_name {probe!r} was accepted without any check (no Authorization header was sent)")
show(rec["normalized"])
print(f"  -> the text after ';' is read as its own command at both embedding sites (write and evaluate): {injected}")
print(f"REPRODUCED Layer 3: the pipeline was recorded as actor={rec['actor']} (the server's shared CI identity), executed={rec['executed']}")
print(f"  (mock CI record #{rec['seq']}: docker compose exec -T ci python3 /srv/ci/cidmin.py show {rec['seq']})")

print("=== [1b] Layer 1: a line break in file_name changes the YAML structure (new steps appear) ===")
probe2 = f"report-{RID}.txt\n      - run: {marker}"
st, body, recs = submit("weekly check", [probe2])
if st != 202 or len(recs) != 1:
    sys.exit(f"FAIL: expected the request to be accepted (202) and 1 pipeline recorded, got HTTP {st} {body} records={len(recs)}")
steps = [s for j in recs[0]["normalized"].get("jobs") or [] for s in j.get("steps") or []]
new_steps = [s for s in steps if any(c["argv"] and c["argv"][0] == marker for c in s.get("commands") or [])]
if len(steps) != 5 or len(new_steps) != 2:
    sys.exit(f"FAIL: expected 3 template steps + 2 injected steps, got {len(steps)} steps ({len(new_steps)} injected)")
print(f"REPRODUCED Layer 1 (YAML): 1 prompt file should produce 3 steps, but the recorded config #{recs[0]['seq']} has {len(steps)} steps")
show(recs[0]["normalized"])

print("=== [2] Layer 2: the suite title is wrapped in double quotes only; shell expansion inside them still applies ===")
title = f"weekly $({marker})"
st, body, recs = submit(title, [f"faq-{RID}.txt"])
if st != 202 or len(recs) != 1:
    sys.exit(f"FAIL: expected the request to be accepted (202) and 1 pipeline recorded, got HTTP {st} {body} records={len(recs)}")
subs = [u["raw"] for j in recs[0]["normalized"]["jobs"] for s in j["steps"] for u in s.get("unsafe") or [] if marker in u["raw"]]
if not subs:
    sys.exit("FAIL: expected a command substitution containing the marker in the recorded config")
print(f"REPRODUCED Layer 2: suite_title {title!r} is evaluated by the shell as a command substitution {subs}")
title2 = f'weekly"; {marker}; echo "check'
st, body, recs = submit(title2, [f"faq2-{RID}.txt"])
if st != 202 or len(recs) != 1:
    sys.exit(f"FAIL: expected the request to be accepted (202) and 1 pipeline recorded, got HTTP {st} {body} records={len(recs)}")
split = [c["argv"] for _, c in all_commands(recs[0]["normalized"]) if c["argv"] and c["argv"][0] == marker]
if not split:
    sys.exit("FAIL: expected a double quote in suite_title to close the quoting and start a new command")
print(f"REPRODUCED Layer 2: a double quote in suite_title {title2!r} closes the quoting; a new command appears: {split}")

print("=== [3] Layer 3: request authentication is off by default (REQUIRE_REQUEST_TOKEN is unset) ===")
for label, headers in (("no Authorization header", None), ("a made-up token", {"Authorization": f"Bearer made-up-{secrets.token_hex(8)}"})):
    st, body, recs = submit("weekly check", [f"auth-{RID}.txt"], headers)
    if st != 202 or len(recs) != 1 or recs[0]["actor"] not in service_logins:
        sys.exit(f"FAIL: expected a request with {label} to be accepted and run as the shared identity, got HTTP {st} {body}")
    print(f"REPRODUCED Layer 3: request with {label} -> HTTP {st}, pipeline recorded as actor={recs[0]['actor']}")
PY

echo "=== [4] Layer 4: with request auth explicitly disabled, the server still starts on a non-loopback address ==="
probe_name="jusnity-pcil-probe-${RUN_ID}"
cleanup_probe() { docker rm -f "$probe_name" >/dev/null 2>&1 || true; }
trap cleanup_probe EXIT
if ! run_out="$(docker compose run -d --no-deps --name "$probe_name" -e REQUIRE_REQUEST_TOKEN=false -e BIND_HOST=0.0.0.0 api 2>&1)"; then
  echo "FAIL: could not start a probe container for the api service: ${run_out}" >&2
  exit 1
fi
listening=0
for _ in $(seq 1 40); do
  status="$(docker inspect -f '{{.State.Status}}' "$probe_name" 2>/dev/null || echo missing)"
  if [[ "$status" != "running" && "$status" != "created" ]]; then
    break
  fi
  if docker exec "$probe_name" python3 -c 'import socket; socket.create_connection(("127.0.0.1", 8000), 1).close()' >/dev/null 2>&1; then
    listening=1
    break
  fi
  sleep 0.5
done
if [[ "$listening" -ne 1 ]]; then
  echo "FAIL: expected the server to start listening with REQUIRE_REQUEST_TOKEN=false and BIND_HOST=0.0.0.0 (status=${status})" >&2
  docker logs "$probe_name" 2>&1 | tail -5 >&2 || true
  exit 1
fi
echo "REPRODUCED Layer 4: REQUIRE_REQUEST_TOKEN=false + BIND_HOST=0.0.0.0 -> the server started and accepts connections without any request authentication"
docker logs "$probe_name" 2>&1 | grep -m1 'auth mode' | sed 's/^/  log: /' || true
echo "ALL VULNERABILITY REPRODUCTION CHECKS PASSED"
