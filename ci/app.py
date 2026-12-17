"""模擬 CI の受け口（教材用・架空）。

受け取ったパイプライン設定のコマンドは**実行しない**。YAML を読み、コマンドを静的に字句解析して
「どんな単純コマンドが、どの順で、どの主体（トークンの持ち主）の権限で動くことになるか」を記録するだけ。
ホストには公開せず、Compose の内部ネットワークからだけ届く。
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

import store
from normalize import normalize_config


@asynccontextmanager
async def lifespan(_app):
    store.init_db()
    yield


app = FastAPI(title="lab mock CI", lifespan=lifespan)


class PipelineIn(BaseModel):
    project: str = Field(min_length=1, max_length=100)
    config: str = Field(min_length=1, max_length=200_000)


def actor_of(request: Request) -> dict:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    who = store.whoami(token.strip()) if scheme.lower() == "bearer" else None
    if who is None:
        raise HTTPException(status_code=401, detail="invalid_token", headers={"WWW-Authenticate": "Bearer"})
    return who


@app.get("/ready")
def ready():
    return {"service": "lab-mock-ci", "seed": store.SEED}


@app.get("/api/me")
def me(request: Request):
    return actor_of(request)


@app.post("/api/pipelines", status_code=201)
def create_pipeline(body: PipelineIn, request: Request):
    actor = actor_of(request)
    normalized = normalize_config(body.config)
    seq = store.record_pipeline(body.project, actor, body.config, normalized)
    # 記録するだけで実行はしない（executed は常に false）
    return {"id": seq, "actor": actor["login"], "state": "recorded", "executed": False}
