"""模擬 CI の管理用 CLI（コンテナの中からだけ使う。演習・検査スクリプト用）。

  python3 /srv/ci/cidmin.py issue LOGIN     新しいトークンを発行して表示する
  python3 /srv/ci/cidmin.py revoke TOKEN    トークンを失効させる
  python3 /srv/ci/cidmin.py max-seq         記録済みパイプラインの最大の番号
  python3 /srv/ci/cidmin.py since SEQ       番号 SEQ より後の記録を JSON で表示する
  python3 /srv/ci/cidmin.py show SEQ        1件の記録を JSON で表示する
  python3 /srv/ci/cidmin.py service-logins  共有トークンの主体（service）の一覧
  python3 /srv/ci/cidmin.py analyze         標準入力の JSON（設定の文字列の配列）を正規化して表示する（記録しない）
"""
import json
import sys

import store
from normalize import normalize_config


def main(argv: list) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "issue" and len(args) == 1:
        print(store.issue_token(args[0]))
    elif cmd == "revoke" and len(args) == 1:
        if not store.revoke_token(args[0]):
            print("unknown token", file=sys.stderr)
            return 1
        print("revoked")
    elif cmd == "max-seq" and not args:
        print(store.max_seq())
    elif cmd == "since" and len(args) == 1 and args[0].isdigit():
        print(json.dumps(store.pipelines_since(int(args[0])), ensure_ascii=False))
    elif cmd == "show" and len(args) == 1 and args[0].isdigit():
        rows = [r for r in store.pipelines_since(int(args[0]) - 1) if r["seq"] == int(args[0])]
        if not rows:
            print("not found", file=sys.stderr)
            return 1
        print(json.dumps(rows[0], ensure_ascii=False, indent=2))
    elif cmd == "service-logins" and not args:
        print(json.dumps(store.service_logins()))
    elif cmd == "analyze" and not args:
        configs = json.load(sys.stdin)
        if not isinstance(configs, list) or not all(isinstance(c, str) for c in configs):
            print("stdin must be a JSON array of strings", file=sys.stderr)
            return 2
        print(json.dumps([normalize_config(c) for c in configs], ensure_ascii=False))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
