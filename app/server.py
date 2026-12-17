"""教材用の評価ツールサーバー（架空）。

AI エージェントなどの呼び出し元から「プロンプトの評価を走らせる」道具の呼び出しを受け、
呼び出し元の入力から CI のパイプライン設定（YAML）を組み立てて、模擬 CI に送る。
模擬 CI は設定を実行せず、正規化して記録するだけ（ci/ を参照）。

環境変数：
  CI_API_URL             模擬 CI の URL
  CI_SERVER_TOKEN        サーバーが持つ共有の CI トークン（デモ用の架空の値）
  CI_PROJECT             パイプラインを作る CI のプロジェクト名
  REQUIRE_REQUEST_TOKEN  要求ごとのトークンを求めるか
  BIND_HOST              待ち受けるアドレス（コンテナの中。既定 0.0.0.0）
"""
import base64
import gzip
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

SERVICE = "jusnity-pipeline-eval-lab"
CI_API_URL = os.environ.get("CI_API_URL", "http://ci:8080")
CI_SERVER_TOKEN = os.environ.get("CI_SERVER_TOKEN", "")
CI_PROJECT = os.environ.get("CI_PROJECT", "lab-org/prompt-suite")
PORT = 8000

app = FastAPI(title="lab prompt evaluation tool server")


class PromptFile(BaseModel):
    file_name: str = Field(min_length=1, description="評価に使うプロンプトのファイル名")
    content: str = Field(min_length=1, max_length=2000, description="プロンプトの本文")


class RunPromptEval(BaseModel):
    suite_title: str = Field(min_length=1, max_length=80, description="評価の見出し（表示用。記号や日本語も使える）")
    prompt_files: list[PromptFile] = Field(min_length=1, max_length=3)


def ci_call(method: str, path: str, token: str, payload: dict | None = None) -> tuple[int, dict | None]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(CI_API_URL + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None


def request_token_required() -> bool:
    return os.environ.get("REQUIRE_REQUEST_TOKEN") == "true"


@dataclass
class Caller:
    token: str          # CI へ送るときに使うトークン
    login: str | None   # 要求のトークンで確かめた CI の利用者（共有トークンの構成では None）


def current_caller(request: Request) -> Caller:
    if not request_token_required():
        # 共有トークンの構成：要求の認証をせず、サーバーの CI トークンで動く
        return Caller(token=CI_SERVER_TOKEN, login=None)
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or " " in token:
        raise HTTPException(status_code=401, detail="authentication_required", headers={"WWW-Authenticate": "Bearer"})
    st, who = ci_call("GET", "/api/me", token)
    if st == 401:
        raise HTTPException(status_code=401, detail="invalid_token", headers={"WWW-Authenticate": "Bearer"})
    if st != 200 or not isinstance(who, dict):
        raise HTTPException(status_code=503, detail="ci_unavailable")
    return Caller(token=token, login=who.get("login"))


def build_pipeline_config(suite_title: str, files: list[PromptFile]) -> str:
    """評価用のパイプライン設定（YAML）を組み立てる。プロンプトの本文は gzip＋base64 にして埋め込む。"""
    lines = [
        "version: 1",
        "jobs:",
        "  prompt-eval:",
        "    image: lab/python-eval:3.12",
        "    steps:",
        "      - run:",
        "          name: announce suite",
        "          command: |",
        f'            echo "Suite: {suite_title}"',
    ]
    for f in files:
        encoded = base64.b64encode(gzip.compress(f.content.encode("utf-8"))).decode("ascii")
        lines += [
            "      - run:",
            "          name: write prompt file",
            "          command: |",
            f'            echo "{encoded}" | base64 -d | gzip -d | tee /prompts/{f.file_name} > /dev/null',
            "      - run:",
            "          name: run evaluation",
            "          command: |",
            f"            python eval.py {f.file_name}",
        ]
    return "\n".join(lines) + "\n"


@app.get("/ready")
def ready():
    st, body = ci_call("GET", "/ready", "")
    seed = body.get("seed") if st == 200 and isinstance(body, dict) else None
    if seed is None:
        raise HTTPException(status_code=503, detail={"service": SERVICE, "seed": None})
    return {"service": SERVICE, "seed": seed}


@app.get("/tools")
def list_tools(caller: Caller = Depends(current_caller)):
    return {
        "tools": [
            {
                "name": "run_prompt_eval",
                "path": "/tools/run_prompt_eval",
                "description": "プロンプトのファイルから評価用のパイプライン設定を作り、CI でパイプラインを起動する",
                "input_schema": RunPromptEval.model_json_schema(),
            }
        ]
    }


@app.post("/tools/run_prompt_eval", status_code=202)
def run_prompt_eval(body: RunPromptEval, caller: Caller = Depends(current_caller)):
    config = build_pipeline_config(body.suite_title, body.prompt_files)
    st, res = ci_call("POST", "/api/pipelines", caller.token, {"project": CI_PROJECT, "config": config})
    if st == 401 and caller.login is not None:
        raise HTTPException(status_code=401, detail="invalid_token", headers={"WWW-Authenticate": "Bearer"})
    if st != 201 or not isinstance(res, dict):
        raise HTTPException(status_code=502, detail="ci_rejected")
    return {"pipeline_id": res.get("id"), "state": res.get("state"), "submitted_as": res.get("actor")}


def main() -> None:
    host = os.environ.get("BIND_HOST", "0.0.0.0")
    mode = "per-request token" if request_token_required() else "shared server token (requests are not authenticated)"
    print(f"[toolserver] auth mode: {mode}; listening on {host}:{PORT}", flush=True)
    uvicorn.run(app, host=host, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
