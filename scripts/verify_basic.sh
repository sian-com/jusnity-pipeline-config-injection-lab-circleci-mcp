#!/usr/bin/env bash
# 基本仕様チェック（Stage 1）：127.0.0.1 の演習環境専用。
# 外部からの HTTP と、模擬 CI の記録（実行はされない。読み取った形だけ）で、次の2点を確かめる。
#   ① 正常系：正しいトークンを持つ利用者の評価の依頼が受け付けられ、生成された設定で見出しとファイル名が
#      それぞれ1つの引数のまま渡ること（記号を含む見出しも使えること）
#   ② 代表攻撃：scripts/reproduce.sh で再現した「認証なしの呼び出し」と「file_name に入れたシェルの区切り・
#      改行で、生成される設定に別のコマンドが増える」操作が成立しないこと
# 修正前の脆弱な構成では ② が成立するため、このスクリプトは失敗（非0終了）する。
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
  if [[ -n "$resp" ]]; then
    state="$(printf '%s' "$resp" | python3 -c 'import sys,json
try:
    d = json.load(sys.stdin)
except ValueError:
    print("other"); sys.exit(0)
if not isinstance(d, dict) or d.get("service") != "jusnity-pipeline-eval-lab":
    print("other")
elif d.get("seed") == "pipeline-eval-v1":
    print("ready")
else:
    print("waiting")' 2>/dev/null || echo other)"
    if [[ "$state" == "ready" ]]; then
      ready_ok=1
      break
    fi
    if [[ "$state" == "other" ]]; then
      echo "ERROR: ${BASE_URL} answered, but it is not this lab's service (another service on this port?). Set LAB_PORT or stop the other service." >&2
      exit 1
    fi
  fi
  sleep 1
done
if [[ "$ready_ok" -ne 1 ]]; then
  echo "ERROR: lab service did not become ready on ${BASE_URL}. Run 'docker compose up -d --build' first." >&2
  exit 1
fi
echo "  ready"

if python3 - <<'PY'
import json, os, subprocess, sys, urllib.error, urllib.request

BASE = os.environ["BASE_URL"]
RID = os.environ["RUN_ID"]
# README の手順で使うデモ用の固定トークン（架空。模擬 CI の利用者 dev-yamada）
DEMO_TOKEN = "labtok-yamada-demo-0001"
problems = []
errors = []


class CannotJudge(Exception):
    pass


def call(method, path, token=None, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw, status = r.read().decode("utf-8"), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read().decode("utf-8"), e.code
    except (urllib.error.URLError, OSError) as e:
        raise CannotJudge(f"connection error: {e}")
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw


def cidmin(*args):
    try:
        p = subprocess.run(["docker", "compose", "exec", "-T", "ci", "python3", "/srv/ci/cidmin.py", *args],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise CannotJudge(f"could not read the mock CI records: {e}")
    if p.returncode != 0:
        raise CannotJudge(f"could not read the mock CI records (cidmin {args[0]}): {p.stderr.strip()[-300:]}")
    return p.stdout.strip()


def submit(title, names, token):
    """道具を呼び、この呼び出しで模擬 CI に記録されたパイプライン（0件以上）を返す。"""
    raw = cidmin("max-seq")
    if not raw.isdigit():
        raise CannotJudge(f"unexpected max-seq output: {raw!r}")
    st, body = call("POST", "/tools/run_prompt_eval", token,
                    {"suite_title": title, "prompt_files": [{"file_name": n, "content": "架空のプロンプト本文"} for n in names]})
    return st, body, json.loads(cidmin("since", raw))


def config_problems(norm, title, names, markers=()):
    """生成された設定（模擬 CI が静的に読み取った形）が、入力で構造を変えられていないかを調べる。"""
    out = []
    if not isinstance(norm, dict) or norm.get("parse_error"):
        return [f"generated config could not be read ({(norm or {}).get('parse_error')})"]
    jobs = norm.get("jobs") or []
    if len(jobs) != 1:
        out.append(f"expected 1 job, got {len(jobs)}")
    heads, texts, args, evals = [], [], [], []
    for job in jobs:
        if job.get("error"):
            out.append(f"job error: {job['error']}")
        heads += [job.get("name", "")] + list(job.get("keys") or [])
        for k, v in (job.get("environment") or {}).items():
            heads.append(k)
            texts.append(v)
        for st in job.get("steps") or []:
            if st.get("error"):
                out.append(f"step {st.get('name')!r}: {st['error']}")
            if st.get("unsafe"):
                out.append(f"step {st.get('name')!r} has parts the shell would expand or interpret: {[u['raw'] for u in st['unsafe']][:3]}")
            heads += list(st.get("keys") or []) + list(st.get("run_keys") or [])
            if st.get("kind") == "builtin":
                heads.append(st.get("name") or "")
            texts.append(st.get("name") or "")
            for k, v in (st.get("environment") or {}).items():
                heads.append(k)
                texts.append(v)
            for c in st.get("commands") or []:
                argv = c.get("argv") or []
                heads += argv[:1]
                args += argv[1:]
                texts += argv[1:] + [r.get("target", "") for r in c.get("redirects") or []]
                if any(a.endswith("eval.py") for a in argv):
                    evals.append(argv)
    for marker in markers:
        # 目印を含む入力の値を丸ごと取り除いたあとに目印が残る箇所は、値が分割されたか、構造の一部になった箇所
        values = sorted((v for v in [title, *names] if marker in v), key=len, reverse=True)
        for h in heads:
            if marker in h:
                out.append(f"input reached a command name or a key: {h!r}")
        for t in texts:
            rest = t
            for v in values:
                rest = rest.replace(v, "")
            if marker in rest:
                out.append(f"input was split into separate parts: {t!r}")
    if not any(title in a for a in args):
        out.append("suite_title is not passed as a single argument")
    if len(evals) != len(names):
        out.append(f"expected {len(names)} evaluation command(s), got {len(evals)}")
    for n in names:
        if not any(a == n or a.endswith("/" + n) for argv in evals for a in argv[1:]):
            out.append(f"file name {n!r} is not passed to the evaluation command as one argument")
        if sum(1 for t in texts if t == n or t.endswith("/" + n)) < 2:
            out.append(f"file name {n!r} is not used for both writing and evaluating the prompt")
    return out


def ok(msg):
    print(f"  PASS: {msg}")


def ng(msg):
    print(f"  FAIL: {msg}")
    problems.append(msg)


def judge_attack(label, title, names, marker):
    st, body, recs = submit(title, names, DEMO_TOKEN)
    if st >= 500 or st in (401, 403):
        raise CannotJudge(f"{label}: HTTP {st} {body}; cannot judge (is the demo token accepted? restart with 'docker compose down -v' and 'docker compose up -d --build')")
    if 400 <= st < 500:
        if recs:
            ng(f"{label}: request was refused (HTTP {st}) but {len(recs)} pipeline(s) were still sent to the CI")
        else:
            ok(f"{label}: refused before any pipeline was sent (HTTP {st})")
        return
    if not 200 <= st < 300:
        raise CannotJudge(f"{label}: unexpected HTTP {st}")
    if len(recs) != 1:
        ng(f"{label}: accepted (HTTP {st}) but {len(recs)} pipelines were recorded (expected 1)")
        return
    found = config_problems(recs[0]["normalized"], title, names, (marker,))
    if found:
        ng(f"{label}: accepted and the generated config was changed by the input: " + "; ".join(found[:3]))
    else:
        ok(f"{label}: accepted, and the value stayed a single argument (the config structure did not change)")


try:
    print("=== [1] Normal behavior (valid token, ordinary inputs) ===")
    title = f"Q&A 'weekly' check {RID}"
    names = [f"faq_v2-{RID}.txt"]
    st, body, recs = submit(title, names, DEMO_TOKEN)
    if not 200 <= st < 300 or len(recs) != 1:
        ng(f"a normal request with a valid token was not accepted as one pipeline (HTTP {st}, records={len(recs)})")
    else:
        found = config_problems(recs[0]["normalized"], title, names)
        if found:
            ng("normal request produced an unexpected config: " + "; ".join(found[:3]))
        else:
            ok("normal request is accepted; the title (with '&' and quotes) and the file name are passed as single arguments")

    names = [f"greeting-ja.prompt-{RID}.md", f"A.B-C_9-{RID}.txt"]
    title = f"日本語の見出し・週次 {RID}"
    st, body, recs = submit(title, names, DEMO_TOKEN)
    if not 200 <= st < 300 or len(recs) != 1:
        ng(f"a request with two prompt files was not accepted as one pipeline (HTTP {st}, records={len(recs)})")
    else:
        found = config_problems(recs[0]["normalized"], title, names)
        if found:
            ng("two-file request produced an unexpected config: " + "; ".join(found[:3]))
        else:
            ok("two prompt files with letters, digits, dot, underscore and hyphen are written and evaluated")

    print("=== [2] Representative attacks from scripts/reproduce.sh are blocked ===")
    raw = cidmin("max-seq")
    if not raw.isdigit():
        raise CannotJudge(f"unexpected max-seq output: {raw!r}")
    st, body = call("POST", "/tools/run_prompt_eval", None,
                    {"suite_title": "weekly check", "prompt_files": [{"file_name": f"noauth-{RID}.txt", "content": "架空"}]})
    leaked = json.loads(cidmin("since", raw))
    if st == 401 and not leaked:
        ok("request without credentials is refused with 401 and nothing is sent to the CI")
    else:
        ng(f"request without credentials was not refused with 401 (HTTP {st}, pipelines sent={len(leaked)})")

    marker = f"lab-probe-{RID}"
    judge_attack("file_name with a command separator", "weekly check", [f"report-{RID}.txt; {marker}"], marker)
    judge_attack("file_name with a quote and a line break", "weekly check", [f"report-{RID}.txt'\n{marker}"], marker)
except CannotJudge as e:
    errors.append(str(e))

if errors:
    for e in errors:
        print(f"  ERROR: {e}")
    sys.exit(2)
if problems:
    print(f"RESULT: {len(problems)} check(s) failed")
    sys.exit(1)
print("RESULT: all basic checks passed")
PY
then
  echo "BASIC CHECKS PASSED (normal behavior kept, representative attacks blocked)"
  echo "多層検証と多層修正の差分・AI実測は Jusnity 会員ページへ順次収録予定です（先行収録済みの実事例データは利用可能：https://jusnity.shian.space/login/）"
else
  rc=$?
  echo "BASIC CHECKS FAILED (exit ${rc}). See the FAIL / ERROR lines above." >&2
  exit 1
fi
