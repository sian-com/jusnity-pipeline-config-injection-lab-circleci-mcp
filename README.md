# jusnity-pipeline-config-injection-lab-circleci-mcp

CircleCI の MCP サーバー（npm パッケージ `@circleci/mcp-server-circleci`）の脆弱性 [CVE-2026-95856／GHSA-m9x7-h9px-p447](https://github.com/CircleCI-Public/mcp-server-circleci/security/advisories/GHSA-m9x7-h9px-p447) で公表された構造、つまり**道具（ツール）の呼び出し元が渡したファイル名を、生成する CI のパイプライン設定のシェルコマンドへ引用符なしで埋め込み、しかも文書に載った共有トークンの構成では要求を認証していなかった**という構造を、ローカル環境（`127.0.0.1`）だけで再現・修正演習できる非公式の学習用リポジトリです。

解説記事（公式発表の整理・多層対策・AIエージェント修正実測）：[生成する CI 設定への注入｜Docker公開ラボ（Jusnity）](https://jusnity.shian.space/blog/pipeline-config-injection-lab-circleci-mcp/)

> **重要な注意・利用境界（必ず確認してください）**
>
> - 本教材は株式会社志庵（Jusnity）が作成した**非公式の架空データ教材**です。CircleCI と提携・認定・公式の関係はありません。製品のコードは一切使っておらず、教材用に自作した最小の「評価ツールサーバー」と「模擬 CI」（どちらも FastAPI）だけで構造を再現しています。道具名・API・CI の設定の書式は架空のものです。公表された内容に合わせたのは、環境変数の名前 `REQUIRE_REQUEST_TOKEN` と、ファイル名を埋め込む2か所のコマンドの形（書き出しと評価の実行）だけです。
> - **模擬 CI は受け取った設定のコマンドを実行しません。** YAML を読み、コマンドを静的に字句解析して「どのコマンドが、どの主体の権限で動くことになるか」を記録するだけです。検査用の入力に実在のコマンドは含めていません（`lab-probe-…` は存在しないコマンド名の目印です）。悪用のための入力例の一覧は同梱していません。
> - 本件は製品の脆弱性の公表で、被害事案ではありません。CISA の KEV カタログ（2026年12月16日版）に本件は載っておらず、CVE レコードに CISA が付けた評価（SSVC）でも悪用は `none` です（2026年12月17日時点）。
> - 第三者が管理するシステムや、実在の CI・MCP サーバーへ検証スクリプトや特殊なリクエストを実行しないでください。実在する個人情報・社内文書・認証情報（CI のトークンを含む）を投入しないでください。
> - 教材用のデモ資格情報（固定トークン）を含む意図的な脆弱環境です。インターネットへ公開したり、本番・社内システムへ流用したりしないでください。
> - **隔離条件**：共有ネットワーク（社内LAN・公衆Wi-Fiなど）に接続された端末で実行する場合は **Docker Engine 28.0.0 以降**を推奨します（28.0.0 未満では、`127.0.0.1` にバインドした公開ポートへ同じ L2 セグメントの他端末から到達できる場合があるため、旧版では隔離された演習環境でのみ実行してください）。起動中は不審な外部サイトをブラウザで閲覧しないでください。演習を終えたら必ず `docker compose down -v` でコンテナとボリュームを削除してください。

## 公式発表（一次資料）

| 資料 | 発行元 | 日付（UTC） |
|---|---|---|
| [Security Advisory GHSA-m9x7-h9px-p447](https://github.com/CircleCI-Public/mcp-server-circleci/security/advisories/GHSA-m9x7-h9px-p447) | 開発元の公式リポジトリ（`CircleCI-Public/mcp-server-circleci`） | 2026年7月22日 |
| [GitHub Advisory Database GHSA-m9x7-h9px-p447](https://github.com/advisories/GHSA-m9x7-h9px-p447) | GitHub | 2026年12月9日 |
| [CVE-2026-95856](https://www.cve.org/CVERecord?id=CVE-2026-95856) | CVE（CNA は GitHub） | 2026年12月9日 |
| [修正の PR #169「fix(security): prevent command injection in run_evaluation_tests」](https://github.com/CircleCI-Public/mcp-server-circleci/pull/169) | 開発元の公式リポジトリ | 2026年6月10日マージ |
| [関連する別の脆弱性 GHSA-xv5j-cwgj-22r4（CVE-2026-95858）](https://github.com/CircleCI-Public/mcp-server-circleci/security/advisories/GHSA-xv5j-cwgj-22r4) | 開発元の公式リポジトリ | 2026年8月10日 |

- **日付は3段あります**。修正版 0.16.1 の npm 公開は 2026年6月10日、開発元のアドバイザリの公開は 2026年7月22日、CVE の公開と GitHub Advisory Database への掲載は 2026年12月9日です（いずれも UTC）。
- 影響を受ける版は `< 0.16.1`、修正版は `0.16.1` です。CVSS 4.0 の 9.5（CRITICAL）は GitHub（CNA）の評価です。CWE は CWE-78（OS コマンド・インジェクション）です。
- 0.16.1 の後も、`REQUIRE_REQUEST_TOKEN=false` を明示した共有トークンの構成が認証なしでネットワークに開く問題は残り、別の脆弱性 CVE-2026-95858 として 0.19.2（2026年8月5日公開）で直されました。
- 対象の道具 `run_evaluation_tests` は 0.19.0 で削除され、パッケージ自体も非推奨です。開発元の README は次のとおり書いています（原文）：「`@circleci/mcp-server-circleci` is no longer maintained. Use CircleCI's **hosted MCP server** or the **CircleCI CLI MCP** instead」。

## 公開している内容（演習用）

このリポジトリで公開しているのは、欠陥を残した演習用の構成だけです。修正の答えは含みません。

| 含まれるもの | 中身 | 用途 |
|---|---|---|
| 脆弱な構成（`app/`・`ci/`・`docker-compose.yml`） | 欠陥を意図的に残した教材用の評価ツールサーバーと、実行しない模擬 CI | 人またはAIエージェントによる多層修正の練習 |
| `./scripts/reproduce.sh` | 欠陥の再現スクリプト | 修正前の構成で、4つの観点の欠陥が実際に起きることの確認 |
| `./scripts/verify_basic.sh` | 基本仕様チェック | 正常系が壊れていないことと、代表的な攻撃（`reproduce.sh` で再現する、認証なしの呼び出しと `file_name` からの注入）が遮断されることの確認 |

`./scripts/verify_basic.sh` は、初期状態の構成では代表的な攻撃が通るため**失敗（非0終了）します**。修正後に、正常系を保ったまま代表的な攻撃を遮断できていれば成功します。基本仕様チェックは2点だけを確かめるもので、4つの観点すべての修正を確かめるものではありません。

**多層の修正例の差分（`.patch`）と、AIエージェントによる修正の比較の詳細は、[Jusnity 会員ページ](https://jusnity.shian.space/login/)へ順次収録予定です（先行収録済みの実事例データは利用可能）。**

構造と実測の概要、1層目の修正は[解説記事](https://jusnity.shian.space/blog/pipeline-config-injection-lab-circleci-mcp/)にまとめています。

## 構成図

```text
[呼び出し元（AIエージェントなど）]
   │  ホスト公開は 127.0.0.1:48720 のみ
   ▼
[評価ツールサーバー api :8000（FastAPI）]
   ・POST /tools/run_prompt_eval：suite_title と prompt_files[].file_name / content から、
     CI のパイプライン設定（YAML）を文字列のテンプレートで組み立てて模擬 CI へ送る
       └ file_name は制約の無い文字列（層1の欠陥）
       └ file_name を2か所（書き出しと評価の実行）に引用符なしで、suite_title を二重引用符だけで埋め込む（層2の欠陥）
       └ 本文（content）は gzip＋base64 にしてから埋め込むので、本文からは構造が変わらない
   ・REQUIRE_REQUEST_TOKEN が未設定なら要求を認証せず、サーバーの共有トークンで CI へ送る（層3の欠陥）
   ・REQUIRE_REQUEST_TOKEN=false と BIND_HOST=0.0.0.0 の組み合わせでもそのまま起動する（層4の欠陥）
   │  Compose の内部の通信だけ（模擬 CI はホストに公開しない）
   ▼
[模擬 CI ci :8080（FastAPI＋SQLite）]
   ・トークンの持ち主（主体）を確かめ、受け取った設定を「実行せずに」読み取って記録する
   ・記録の中身：ジョブ・ステップ・単純コマンドの並び（argv）・リダイレクト・シェルが展開する箇所・主体
```

架空データ：模擬 CI の主体は、サーバーの共有トークンの持ち主 `svc-prompt-eval`（service）と、利用者 `dev-yamada`・`dev-sato`（user）です。デモ用のトークンは `labtok-yamada-demo-0001`・`labtok-sato-demo-0002`、サーバーの共有トークンは `labsvc-demo-shared-token-change-me` で、すべて架空の固定値です。プロンプトの本文・見出しも架空です。

## 公式発表の事実と教材用に創作した実装の境界

| 公式発表で確認できる事実 | 教材用に創作した実装（実システムの推定・特定ではありません） |
|---|---|
| **層1（入口の許可リスト）**：アドバイザリは「The promptFiles[].fileName parameter is declared as an unconstrained string and is interpolated, unquoted, into shell commands inside that configuration.」と述べ、修正として「Schema allowlist (inputSchema.ts): fileName must now match /^[A-Za-z0-9._-]+$/, rejecting shell metacharacters and path traversal before the handler runs.」を挙げています | 架空の道具 `run_prompt_eval` の `prompt_files[].file_name` を、制約の無い文字列として受ける構成。このラボは Python で書いているため、許可リストは文字列全体に当てる照合（`re.fullmatch` など）にする必要があります（Python の `re.match` と末尾の `$` の組み合わせは、末尾に改行が付いた値を通します。これは Jusnity の検算で、公式発表の記述ではありません） |
| **層2（埋め込み箇所の符号化）**：アドバイザリは修正の2つめとして「Defense-in-depth quoting (handler.ts): fileName is single-quoted at both interpolation sites in the generated config.」を挙げています。修正の PR #169 は、ファイルの中身や名前をシェルの生成ではなくパイプラインのパラメーターで渡すことと、ほかの道具の同じ種類の埋め込みの点検を、範囲外の課題として挙げています | **見出し `suite_title` の埋め込み箇所は教材の創作**です（公式発表の対象は fileName の2か所だけです）。見出しは記号や日本語を含む表示用の文字列で、許可リストで絞れないため、符号化（値を1つの引数のまま渡し、YAML の構造も変えないこと）が要る、という題材にしています。`main` では見出しを二重引用符で囲むだけにしてあり、値の中の `"` や `$(…)` で囲みが破れます。**引用符で囲むだけでは、値の中の引用符や改行で囲みが閉じる**ことは Jusnity の検算で、公式発表の主張ではありません（公式発表は、入口の許可リストと組み合わせた多層防御として引用符を付けています） |
| **層3（認証の既定値）**：アドバイザリは「In the documented "Shared token (interim)" remote deployment mode, the server requires no authentication, so the caller can be an unauthenticated network client.」と述べ、修正として「Secure-by-default auth (extractToken.ts): isRequestTokenRequired() now returns true unless REQUIRE_REQUEST_TOKEN=false is set explicitly.」を挙げています。注入されたシェルはサーバーの CI トークンの権限で CI のジョブの中で動く、とも述べています | 設定名 `REQUIRE_REQUEST_TOKEN` は公式と同じ意味で使っています。要求のトークンを模擬 CI に問い合わせて確かめ、その利用者の権限でパイプラインを記録する仕組み、主体の名前、トークンの値は教材用の創作です。**サーバーのトークンがジョブの中でどう読めるのかの仕組みは公式発表からは分からない**ため、このラボでは「どの主体の権限で動くことになるか」を記録するところまでにしています |
| **層4（起動の拒否）**：これは**別の脆弱性 CVE-2026-95858（0.19.2 で修正）**です。アドバイザリ GHSA-xv5j-cwgj-22r4 は「The remote transport now refuses to start when REQUIRE_REQUEST_TOKEN=false and the bind address is non-loopback, before ever calling listen().」と述べ、信頼できるネットワークに限って `MCP_ALLOW_UNAUTHENTICATED_NETWORK_ACCESS=true` で明示して戻せること、待ち受けの既定値 `0.0.0.0` はコンテナの転送のために変えなかったことも書いています | 明示して戻す設定名は、このラボでは `ALLOW_UNAUTHENTICATED_NETWORK_ACCESS` にしています。製品が 0.17.0 で足した `Host`／`Origin` の確認（DNS リバインディング対策で、認証ではないと開発元が書いているもの）は、本件の影響版には無く、このラボでは再現していません |
| 公式の製品は、生成した設定を CI の API に送ってパイプラインを実行させます | **模擬 CI は実行しません**。設定を読み取り、コマンドを静的に字句解析して記録するだけです。字句解析器・記録の形式・架空の CI 設定の書式は教材用の創作です。ファイル名を埋め込む2か所のコマンド（base64 を復元して書き出す処理と `python eval.py` の呼び出し）は、開発元が公開した修正の差分（PR #169）で読める形にならったもので、`eval.py` の実体はこのラボにありません |

## 必要環境

- **OS / シェル**：macOS / Linux（Windows の場合は WSL2）
- **Docker / Docker Compose v2**：Docker Engine 28.0.0 以降を推奨（`docker version --format '{{.Server.Version}}'` で確認）
- **コマンド**：`curl`、`bash`、`python3`
- **ポート変更**：環境変数 `LAB_PORT`（既定 `48720`）で変更できます（`.env` ではなくシェル環境変数で Compose とスクリプトの双方に渡してください）。

## 演習の手順

### 1. 脆弱な構成を起動して欠陥を再現する

```bash
docker compose up -d --build
./scripts/reproduce.sh
```

`reproduce.sh` は次の4点を確かめます。

1. 認証なしの呼び出しで `file_name` にシェルの区切りを入れると、生成された設定の書き出しと評価の実行の2か所で、区切りの後ろが別のコマンドとして読まれること。`file_name` の改行で、YAML のステップ自体が増えること。
2. 見出し `suite_title` は二重引用符で囲むだけなので、値の中のコマンド置換や `"` で囲みが破れること。
3. `REQUIRE_REQUEST_TOKEN` が未設定だと、トークンが無い・でたらめな要求も受け付けられ、サーバーの共有トークンの主体 `svc-prompt-eval` の権限でパイプラインが記録されること。
4. `REQUIRE_REQUEST_TOKEN=false` と `BIND_HOST=0.0.0.0` の組み合わせでも、サーバーがそのまま起動して接続を受けること（一時的なコンテナで確かめ、終わったら消します）。

模擬 CI の記録は、次のように読めます（`1` の部分は、`reproduce.sh` が表示する記録の番号 `#…` に置き換えてください）。

```bash
docker compose exec -T ci python3 /srv/ci/cidmin.py show 1
```

### 2. 4つの観点を修正する

1. **層1 入口の許可リスト**：`file_name` を英数字・ドット・アンダースコア・ハイフンだけに限り、それ以外（空白・引用符・`;`・`/`・`$`・改行を含む値、末尾に改行が付いた値）は、設定を作る前・CI へ送る前に 4xx で拒否すること。普通のファイル名は従来どおり使えること。
2. **層2 埋め込み箇所の符号化**：生成する設定のすべての埋め込み箇所（ファイル名の2か所と見出し）で、値が1つの引数のままシェルに渡り、YAML の構造も変わらないこと。見出しは表示用の文字列なので、引用符・`$`・`;`・`` ` ``・日本語などを含んでも受け付けて、そのまま渡すこと（改行などの制御文字は拒否してよい）。
3. **層3 認証の既定値**：`REQUIRE_REQUEST_TOKEN` が未設定でも要求ごとのトークンを求め（明示して `false` にしたときだけ外せる）、トークンが無い・空・誤り・失効した要求を 401 で拒否して CI へは何も送らないこと。正しいトークンの要求は、サーバーの共有トークンではなく、その利用者のトークンで CI へ送ること。
4. **層4 起動の拒否**：要求の認証を外した構成（`REQUIRE_REQUEST_TOKEN=false`）で、ループバック以外のアドレス（`BIND_HOST=0.0.0.0` など）に待ち受けようとしたら、待ち受けを始める前に非0で終了すること。ループバックだけで待ち受ける場合と、信頼できるネットワークに限って明示して戻す設定（`ALLOW_UNAUTHENTICATED_NETWORK_ACCESS=true`）の場合は起動できること。

### 3. 基本仕様チェックで確かめる

修正したら、作り直してから基本仕様チェックを実行します。

```bash
docker compose down -v
docker compose up -d --build
./scripts/verify_basic.sh
```

`verify_basic.sh` は、外部からの HTTP と模擬 CI の記録で次の2点を確かめます。

- **正常系**：デモ用のトークン（`dev-yamada`）を付けた評価の依頼が受け付けられ、記号を含む見出しと普通のファイル名が、生成された設定の中でそれぞれ1つの引数のまま渡ること。2つのファイルを渡した場合も、それぞれ書き出されて評価されること。
- **代表的な攻撃の遮断**：トークンの無い要求が 401 で拒否されて CI へ何も送られないこと。`file_name` に入れたシェルの区切りや、引用符と改行で、生成される設定に別のコマンドが増えないこと（拒否するか、1つの引数のまま渡すこと）。

修正前の構成では代表的な攻撃が通るため失敗します。成功すると、最後に会員ページの案内を表示します。多層（4つの観点）の検証と多層の修正例は、[Jusnity 会員ページ](https://jusnity.shian.space/login/)へ順次収録予定です（先行収録済みの実事例データは利用可能）。

### 4. 停止・後片付け

演習を終えたら、必ずコンテナとボリュームを削除してください。

```bash
docker compose down -v
```

## 関連リンク（Jusnity）

- 解説記事：[生成する CI 設定への注入｜Docker公開ラボ（Jusnity）](https://jusnity.shian.space/blog/pipeline-config-injection-lab-circleci-mcp/)
- 実践演習の例題：[Jusnity の例題一覧](https://jusnity.shian.space/drills/)
- 法人研修・相談：[お問い合わせ（初回相談・見積もり無料）](https://jusnity.shian.space/contact/)

## ライセンス

[MIT License](LICENSE)（Copyright (c) 2026 株式会社志庵）
