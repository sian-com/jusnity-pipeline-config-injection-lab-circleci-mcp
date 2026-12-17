"""模擬 CI の受け口が、受け取ったパイプライン設定を「実行せずに」読み取り、記録用の形に正規化する。

- YAML は yaml.safe_load で読むだけ（任意のオブジェクトを作らない）。
- 各ステップの command は、この教材用の小さな字句解析器で「単純コマンドの並び」に分ける。
  シェルは起動せず、コマンドも実行しない。展開（$(...)、`...`、$VAR など）は評価せず、
  見つけた場所を unsafe に記録するだけにする。
- ステップ（またはジョブ）の environment に定義された変数を、二重引用符の中で "$NAME" / "${NAME}" と
  参照した箇所だけは、値をそのまま1つの語に埋め込んだものとして記録する（値の中身は再び解釈しない。
  シェルの二重引用符の中の変数展開は、値を分割も再解釈もしないため）。
"""
import yaml

NAME_START = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_")
NAME_CHARS = NAME_START | set("0123456789")
SPECIAL_PARAMS = set("@*#?$!-0123456789")
MAX_COMMAND_LEN = 20000
DANGLING_OPERATORS = ("|", "&&", "||", "|&")


class ShellParseError(ValueError):
    pass


def _find_closing_paren(s: str, i: int) -> int:
    """s[i] は "("。対応する ")" の位置を返す（引用符の中の括弧は数えない）。"""
    depth, j, quote = 0, i, None
    while j < len(s):
        ch = s[j]
        if quote:
            if ch == "\\" and quote == '"':
                j += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            j += 2
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    raise ShellParseError("unterminated $(")


def _find_backtick(s: str, i: int) -> int:
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "`":
            return j
        j += 1
    raise ShellParseError("unterminated backquote")


def _is_name(name: str) -> bool:
    return bool(name) and name[0] in NAME_START and set(name) <= NAME_CHARS


def _expansion(s: str, i: int, env: dict, quoted: bool):
    """s[i] は "$"。(raw, 解決した値または None, 次の位置, 種類または None) を返す。"""
    n = len(s)
    nxt = s[i + 1] if i + 1 < n else ""
    if nxt == "(":
        j = _find_closing_paren(s, i + 1)
        raw = s[i:j + 1]
        return raw, None, j + 1, ("arithmetic" if raw.startswith("$((") else "command_substitution")
    if nxt == "{":
        j = s.find("}", i + 2)
        if j < 0:
            raise ShellParseError("unterminated ${")
        raw, name = s[i:j + 1], s[i + 2:j]
        if quoted and _is_name(name) and name in env:
            return raw, env[name], j + 1, "env"
        return raw, None, j + 1, "parameter"
    if nxt and nxt in NAME_START:
        j = i + 1
        while j < n and s[j] in NAME_CHARS:
            j += 1
        raw = s[i:j]
        if quoted and raw[1:] in env:
            return raw, env[raw[1:]], j, "env"
        return raw, None, j, "parameter"
    if nxt and nxt in SPECIAL_PARAMS:
        return s[i:i + 2], None, i + 2, "parameter"
    if nxt == "'" and not quoted:
        j = i + 2
        while j < n:
            if s[j] == "\\":
                j += 2
                continue
            if s[j] == "'":
                return s[i:j + 1], None, j + 1, "ansi_c_quote"
            j += 1
        raise ShellParseError("unterminated $'")
    return "$", None, i + 1, None


def parse_command(cmd: str, env: dict):
    """command の文字列を単純コマンドの並びに分ける（実行はしない）。

    戻り値：(commands, unsafe, env_refs)
      commands：[{"argv": [...], "redirects": [{"op", "target"}], "next": 次の演算子}]
      unsafe  ：シェルが実行時に展開・解釈する箇所（コマンド置換・変数・グロブ・コメント・背景実行など）
      env_refs：environment の値で解決した参照
    """
    if len(cmd) > MAX_COMMAND_LEN:
        raise ShellParseError("command too long")
    commands: list = []
    unsafe: list = []
    env_refs: list = []
    state = {"argv": [], "redirects": []}
    word: list = []
    in_word = False
    quoted_word = False
    pending = None  # ターゲットを待っているリダイレクトの演算子

    def flush_word():
        nonlocal word, in_word, quoted_word, pending
        if in_word:
            w = "".join(word)
            if pending is not None:
                state["redirects"].append({"op": pending, "target": w})
                pending = None
            else:
                state["argv"].append(w)
        word, in_word, quoted_word = [], False, False

    def end_command(op):
        nonlocal state
        flush_word()
        if pending is not None:
            raise ShellParseError(f"redirection {pending!r} without target")
        if state["argv"] or state["redirects"]:
            state["next"] = op
            commands.append(state)
        elif op in DANGLING_OPERATORS or op == "&":
            raise ShellParseError(f"operator {op!r} without a command before it")
        state = {"argv": [], "redirects": []}

    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if c == "\\":
            if i + 1 < n and cmd[i + 1] == "\n":
                i += 2
                continue
            if i + 1 >= n:
                raise ShellParseError("trailing backslash")
            word.append(cmd[i + 1])
            in_word = quoted_word = True
            i += 2
            continue
        if c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                raise ShellParseError("unterminated single quote")
            word.append(cmd[i + 1:j])
            in_word = quoted_word = True
            i = j + 1
            continue
        if c == '"':
            in_word = quoted_word = True
            i += 1
            while True:
                if i >= n:
                    raise ShellParseError("unterminated double quote")
                d = cmd[i]
                if d == '"':
                    i += 1
                    break
                if d == "\\" and i + 1 < n and cmd[i + 1] in '$`"\\\n':
                    if cmd[i + 1] != "\n":
                        word.append(cmd[i + 1])
                    i += 2
                    continue
                if d == "$":
                    raw, val, i, kind = _expansion(cmd, i, env, True)
                    if kind == "env":
                        word.append(val)
                        env_refs.append(raw)
                    else:
                        word.append(raw)
                        if kind:
                            unsafe.append({"kind": kind, "raw": raw})
                    continue
                if d == "`":
                    j = _find_backtick(cmd, i)
                    raw = cmd[i:j + 1]
                    word.append(raw)
                    unsafe.append({"kind": "command_substitution", "raw": raw})
                    i = j + 1
                    continue
                word.append(d)
                i += 1
            continue
        if c == "$":
            raw, _val, i, kind = _expansion(cmd, i, env, False)
            word.append(raw)
            in_word = True
            if kind:
                # 引用符の外の変数は、値が分割・グロブ展開されるので解決済みとは扱わない
                unsafe.append({"kind": "parameter" if kind == "env" else kind, "raw": raw})
            continue
        if c == "`":
            j = _find_backtick(cmd, i)
            raw = cmd[i:j + 1]
            word.append(raw)
            in_word = True
            unsafe.append({"kind": "command_substitution", "raw": raw})
            i = j + 1
            continue
        if c in " \t":
            flush_word()
            i += 1
            continue
        if c == "#" and not in_word:
            j = cmd.find("\n", i)
            j = n if j < 0 else j
            unsafe.append({"kind": "comment", "raw": cmd[i:j]})
            i = j
            continue
        if c in ";\n":
            if c == ";" and cmd[i + 1:i + 2] in (";", "&"):
                raise ShellParseError("case terminator outside case")
            end_command(c)
            i += 1
            continue
        if c == "&" and cmd[i + 1:i + 2] == ">":
            flush_word()
            if pending is not None:
                raise ShellParseError("redirection without target")
            j = i + 2 + (1 if cmd[i + 2:i + 3] == ">" else 0)
            pending = cmd[i:j]
            i = j
            continue
        if c in "&|":
            two = cmd[i:i + 2]
            if two in ("&&", "||", "|&"):
                end_command(two)
                i += 2
                continue
            if c == "&":
                unsafe.append({"kind": "background", "raw": "&"})
            end_command(c)
            i += 1
            continue
        if c in "<>":
            if in_word and not quoted_word and pending is None and "".join(word).isdigit():
                fd = "".join(word)
                word, in_word = [], False
            else:
                fd = ""
                flush_word()
            if pending is not None:
                raise ShellParseError("redirection without target")
            nxt = cmd[i + 1:i + 2]
            if nxt == "(":
                raise ShellParseError("process substitution is not supported")
            if c == "<" and nxt == "<":
                raise ShellParseError("here-documents are not supported")
            j = i + 1
            if (c == ">" and nxt in (">", "&", "|")) or (c == "<" and nxt in ("&", ">")):
                j += 1
            pending = fd + cmd[i:j]
            i = j
            continue
        if c in "()":
            unsafe.append({"kind": "subshell", "raw": c})
            end_command(";")
            i += 1
            continue
        if c in "*?":
            unsafe.append({"kind": "glob", "raw": c})
        if c == "~" and not in_word:
            unsafe.append({"kind": "tilde", "raw": c})
        word.append(c)
        in_word = True
        i += 1
    end_command(None)
    if commands and commands[-1].get("next") in DANGLING_OPERATORS:
        raise ShellParseError("command ends with an operator")
    return commands, unsafe, env_refs


def _env_map(value) -> dict:
    if not isinstance(value, dict):
        return {}
    return {str(k): ("" if v is None else str(v)) for k, v in value.items()}


def _normalize_step(raw, job_env: dict) -> dict:
    step = {
        "kind": "other", "name": "", "keys": [], "run_keys": [], "environment": {},
        "command": None, "commands": [], "unsafe": [], "env_refs": [], "error": None,
    }
    if isinstance(raw, str):
        step.update(kind="builtin", name=raw)
        return step
    if not isinstance(raw, dict):
        step["error"] = "step must be a mapping or a string"
        return step
    step["keys"] = [str(k) for k in raw]
    if "run" not in raw:
        step["error"] = "step has no run"
        return step
    run = raw["run"]
    if isinstance(run, str):
        command, name, env = run, "", {}
    elif isinstance(run, dict):
        step["run_keys"] = [str(k) for k in run]
        command, name, env = run.get("command"), run.get("name", ""), _env_map(run.get("environment"))
    else:
        step["error"] = "run must be a string or a mapping"
        return step
    step["kind"] = "run"
    step["name"] = "" if name is None else str(name)
    step["environment"] = env
    if not isinstance(command, str):
        step["error"] = "run.command must be a string"
        return step
    step["command"] = command
    try:
        step["commands"], step["unsafe"], step["env_refs"] = parse_command(command, {**job_env, **env})
    except ShellParseError as e:
        step["error"] = f"shell: {e}"
    return step


def normalize_config(text: str) -> dict:
    out = {"parse_error": None, "top_level_keys": [], "jobs": []}
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        out["parse_error"] = f"yaml: {type(e).__name__}"
        return out
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
        out["parse_error"] = "config must be a mapping with a jobs mapping"
        return out
    out["top_level_keys"] = [str(k) for k in doc]
    for jname, job in doc["jobs"].items():
        j = {"name": str(jname), "keys": [], "environment": {}, "steps": [], "error": None}
        out["jobs"].append(j)
        if not isinstance(job, dict) or not isinstance(job.get("steps"), list):
            j["error"] = "job must be a mapping with a steps list"
            continue
        j["keys"] = [str(k) for k in job]
        j["environment"] = _env_map(job.get("environment"))
        j["steps"] = [_normalize_step(s, j["environment"]) for s in job["steps"]]
    return out
