#!/usr/bin/env python3
"""PowerShell -> POSIX-shaped command translation, so the Bash guards can check Claude Code's `PowerShell` tool.

`translate(command)` returns a command the existing Bash guards (safe-shell, plan_commit/traversal, QA, triage, Jev)
read the way they read a Bash call, or None when the PowerShell text cannot be parsed. `as_bash(payload)` turns a
PowerShell tool payload into a Bash one (host_tool_name keeps the original name); craftflow_host_payload.normalize calls
it, so every guard that normalizes its payload sees the translation. Pure and stdlib-only; imported only for PowerShell.

What the translation keeps: cmdlets and aliases with a POSIX twin become it (Remove-Item -> rm, Set-Content -> `: > path`),
external programs pass through (git, npm, python...), `;` `|` `&&` `||` and redirections keep their meaning, and every
`$(..)`, `(..)` and `{..}` group is translated and kept as `$(..)`, so the commands inside are checked too.
What it refuses to vouch for: dynamic execution (iex, `& $x`, -EncodedCommand, [scriptblock]::Create, Start-Process with
arguments) becomes the command `"$PS_DYNAMIC"` plus `touch "$PS_DYNAMIC"`: the safe-shell guard denies a command it cannot
name, and the QA and triage read-only guards deny the unresolvable write. A Verb-Noun cmdlet with a write verb becomes
`touch <its targets>`, so read-only phases deny it. Unparseable input becomes UNPARSEABLE, which no Bash guard can parse
either, so each applies its own unparseable-input policy.
"""
import re

from craftflow_powershell_lex import Word, _match, lex, quote

DYN = '"$PS_DYNAMIC"'
UNPARSEABLE = "ps-unparseable '"
WRITE_MARK = 'touch "$PS_WRITE"'
MAX_DEPTH = 8
WRITE_VERBS = frozenset((
    "set new remove move copy rename clear add out start stop invoke install uninstall update restart register unregister "
    "enable disable import export expand compress send write save publish unpublish grant revoke block unblock reset resume "
    "suspend merge mount dismount lock unlock backup restore edit protect unprotect initialize format").split())
# In-memory or console-only cmdlets whose verb is a write verb: harmless in a read-only phase.
HARMLESS = frozenset((
    "write-output write-host write-verbose write-warning write-error write-debug write-information write-progress out-null "
    "out-host out-string out-default start-sleep clear-host cls set-strictmode set-variable new-variable clear-variable "
    "remove-variable set-psdebug new-object format-table format-list format-wide format-custom format-hex format-octal").split())
DISK_CMDLETS = frozenset(("format-volume", "clear-disk", "initialize-disk"))
WRITE_ALIASES = frozenset("rm del erase ri rd rmdir cp copy cpi mv move mi ren rni ni md mkdir sc ac clc tee".split())
KEYWORDS = frozenset("if elseif else foreach for while do until switch try catch finally function filter return throw "
                     "break continue trap param".split())
SAFE_TYPES = {"math", "string", "datetime", "environment", "convert", "guid", "regex", "int", "int32", "long", "double",
              "bool", "array", "char", "version", "timespan", "uri", "console", "path", "byte", "decimal"}
SAFE_TYPES |= {"system." + t for t in SAFE_TYPES} | {"io.path", "system.io.path", "text.regularexpressions.regex",
                                                    "diagnostics.stopwatch", "system.diagnostics.stopwatch"}
STATIC_CALL = re.compile(r"^\[([\w.]+)\]::")
# Quoted text that PowerShell never runs: '..' strings, @'..'@ here-strings, and ".." strings without a $(..) inside.
# Python or JSON passed as data (`subprocess.run(` in a here-string) is not a .Run( call.
LITERAL_TEXT = re.compile(r"@'\r?\n.*?\r?\n'@|'(?:[^']|'')*'|\"(?:[^\"`$]|`.|\$(?!\())*\"", re.S)
RISKY_METHOD = re.compile(r"\.(?:invoke\w*|delete\w*|moveto|copyto|create\w*|writeall\w*|appendall\w*|kill|start|save|run|exec\w*|shellexecute)\(", re.I)
PARAM = re.compile(r"-([A-Za-z]\w*)(?::(.*))?$", re.S)
NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?$")
NESTED_SHELLS = ("powershell", "pwsh")
VALUE_FLAGS = {"executionpolicy", "ep", "windowstyle", "w", "version", "v", "inputformat", "outputformat", "workingdirectory",
               "wd", "configurationname", "psconsolefile", "custompipename"}


def is_write_cmdlet(name):
    """True for a cmdlet or alias that changes state on disk or runs code: the read-only phases treat it as a write."""
    low = name.lower()
    if low in HARMLESS:
        return False
    return low in WRITE_ALIASES or low in DISK_CMDLETS or ("-" in low and low.split("-", 1)[0] in WRITE_VERBS)


def dyn(args=""):
    return DYN + (" " + args if args else "") + ' ; touch "$PS_DYNAMIC"'


def _posix(words):
    return " ".join(w.posix for w in words)


def _parse(args, spec):
    """Split cmdlet arguments by `spec` ({lowercase name: takes_value}, most specific first) into
    (flags, values, positionals, unknown). A parameter name matches by case-insensitive prefix."""
    flags, values, pos, unknown = set(), {}, [], []
    i = 0
    while i < len(args):
        w = args[i]
        i += 1
        m = PARAM.match(w.raw) if w.raw.startswith("-") else None
        if not m:
            pos.append(w)
            continue
        low, inline = m.group(1).lower(), m.group(2)
        name = low if low in spec else next((k for k in spec if k.startswith(low)), None)
        if name is None:
            unknown.append(low)
        elif not spec[name]:
            if inline is None or inline.lower() not in ("$false", "0"):
                flags.add(name)
        elif inline is not None:
            values.setdefault(name, []).append(Word.of(inline))
        elif i < len(args):
            values.setdefault(name, []).append(args[i])
            i += 1
    return flags, values, pos, unknown


def _targets(words):
    return [seg for w in words for seg in w.segs]


def _tail(items):
    return "".join(" " + t for t in items)


def _spec(value_names="", flag_names=""):
    return {**{k: True for k in value_names.split()}, **{k: False for k in flag_names.split()}}


RM = {"path": True, "literalpath": True, "recurse": False, "force": False,
      **_spec("filter include exclude stream credential", "whatif confirm verbose")}


def _rm(args):
    flags, vals, pos, unknown = _parse(args, RM)
    for u in unknown:  # POSIX-style clusters (-rf) and cmd.exe switches (/s /q)
        if re.fullmatch(r"[rfivRFIV]+", u):
            flags |= {"recurse"} if "r" in u.lower() else set()
            flags |= {"force"} if "f" in u.lower() else set()
    rest = []
    for w in pos:
        if w.posix.lower() in ("/s", "/q", "/f"):
            flags.add("recurse" if w.posix.lower() == "/s" else "force")
        else:
            rest.append(w)
    items = _targets(vals.get("path", []) + vals.get("literalpath", []) + rest)
    return "rm" + (" -r" if "recurse" in flags else "") + (" -f" if "force" in flags else "") + _tail(items)


def _copy_move(tool):
    spec = {"path": True, "literalpath": True, "destination": True, "recurse": False, "force": False,
            **_spec("filter include exclude credential", "passthru whatif confirm")}

    def run(args):
        flags, vals, pos, _ = _parse(args, spec)
        sources = _targets(vals.get("path", []) + vals.get("literalpath", []) + pos)
        flag = (" -r" if "recurse" in flags and tool == "cp" else "") + (" -f" if "force" in flags else "")
        return tool + flag + _tail(sources + _targets(vals.get("destination", [])))
    return run


def _rename(args):
    flags, vals, pos, _ = _parse(args, {"path": True, "literalpath": True, "newname": True, "force": False})
    items = _targets(vals.get("path", []) + vals.get("literalpath", []) + pos[:1]) + _targets(vals.get("newname", []) + pos[1:])
    return "mv" + _tail(items)


def _join(path, name):
    if not path:
        return name
    return path + ("" if path.endswith("/") else "/") + name if name else path


def _new_item(args):
    flags, vals, pos, _ = _parse(args, {"path": True, "name": True, "itemtype": True, "type": True, "value": True, "force": False})
    path = _targets(vals.get("path", []) + pos[:1])
    names = _targets(vals.get("name", []))
    kind = " ".join(w.text for w in vals.get("itemtype", []) + vals.get("type", [])).lower()
    items = [_join(path[0] if path else "", n) for n in names] if names else path
    verb = "mkdir -p" if kind.startswith("d") else "touch"
    return verb + _tail(items or ['"$PS_WRITE"'])


def _mkdir(args):
    flags, vals, pos, _ = _parse(args, {"path": True, "name": True, "force": False, "value": True, "itemtype": True})
    path = _targets(vals.get("path", []) + pos)
    names = _targets(vals.get("name", []))
    return "mkdir -p" + _tail([_join(path[0] if path else "", n) for n in names] if names else path)


WRITER = _spec("filepath path literalpath value encoding width stream filter include exclude", "append force nonewline noclobber whatif confirm")


def _writer(kind):
    def run(args):
        flags, vals, pos, _ = _parse(args, WRITER)
        named = vals.get("filepath", []) + vals.get("path", []) + vals.get("literalpath", [])
        target = _targets(named)[:1] or _targets(pos[:1])
        values = vals.get("value", []) + (pos if named else pos[1:])
        append = kind == "add" or "append" in flags
        if kind == "tee":
            return "tee" + (" -a" if append else "") + _tail(target)
        if kind == "out":
            values = []
        return " ".join([":"] + [w.posix for w in values] + [">>" if append else ">"] + (target or ['"$PS_WRITE"']))
    return run


def _cat(args):
    flags, vals, pos, _ = _parse(args, {"path": True, "literalpath": True, "totalcount": True, "head": True, "first": True,
                                        "tail": True, "last": True, **_spec("filter include exclude encoding readcount delimiter", "raw wait force")})
    files = _targets(vals.get("path", []) + vals.get("literalpath", []) + pos)
    for key, tool in (("totalcount", "head"), ("head", "head"), ("first", "head"), ("tail", "tail"), ("last", "tail")):
        if key in vals:
            return f"{tool} -n {vals[key][0].posix}" + _tail(files)
    return "cat" + _tail(files)


def _ls(args):
    flags, vals, pos, _ = _parse(args, {"path": True, "literalpath": True, "recurse": False, "filter": True, "include": True,
                                        "exclude": True, "depth": True, "attributes": True, **_spec("", "force name file directory hidden")})
    items = _targets(vals.get("path", []) + vals.get("literalpath", []) + pos)
    if items and items[0].lower().rstrip("/") in ("env:", "env"):
        return "printenv"
    return "ls" + (" -R" if "recurse" in flags else "") + _tail(items)


def _grep(args):
    flags, vals, pos, _ = _parse(args, {"pattern": True, "path": True, "literalpath": True, "context": True, "include": True,
                                        "exclude": True, "encoding": True, "inputobject": True,
                                        **_spec("", "simplematch casesensitive notmatch quiet list allmatches")})
    pattern = vals.get("pattern", []) or pos[:1]
    files = vals.get("path", []) + vals.get("literalpath", []) + (pos if vals.get("pattern") else pos[1:])
    return "grep" + (" -F" if "simplematch" in flags else "") + (" -v" if "notmatch" in flags else "") + _tail(_targets(pattern) + _targets(files))


def _echo(args):
    flags, vals, pos, _ = _parse(args, {**_spec("foregroundcolor backgroundcolor separator inputobject", "nonewline noenumerate")})
    return " ".join(["echo"] + [w.posix for w in vals.get("inputobject", []) + pos])


def _cd(args):
    flags, vals, pos, _ = _parse(args, {"path": True, "literalpath": True, "stackname": True, "passthru": False})
    return "cd" + _tail(_targets(vals.get("path", []) + vals.get("literalpath", []) + pos))


def _web(args):
    flags, vals, pos, _ = _parse(args, {"uri": True, "outfile": True, **_spec("method headers body contenttype useragent credential timeoutsec", "usebasicparsing passthru")})
    out = _targets(vals.get("outfile", []))
    return "curl" + (" -o" + _tail(out[:1]) if out else "") + _tail(_targets(vals.get("uri", []) + pos[:1]))


def _start_process(args):
    flags, vals, pos, _ = _parse(args, {"filepath": True, "argumentlist": True, "verb": True, "workingdirectory": True, "wait": False})
    exe = (vals.get("filepath") or pos[:1])
    if len(exe) == 1 and exe[0].lit and not vals.get("argumentlist") and len(pos) <= 1 and not vals.get("verb"):
        return _external(exe[0].text, [])
    return dyn(_posix(args))


def _nested_ps(args):
    i, rest = 0, []
    while i < len(args):
        w = args[i]
        low = w.raw.lstrip("-/").lower() if w.raw[:1] in "-/" else ""
        i += 1
        if low in ("encodedcommand", "e", "ec", "enc") or low.startswith("encoded"):
            return dyn()
        if low in ("command", "c"):
            rest = args[i:]
            break
        if low in ("file", "f"):
            return _external("pwsh", args)
        if low in VALUE_FLAGS:
            i += 1
        elif not low:
            rest = args[i - 1:]
            break
    return _inner(rest)


def _inner(words):
    if not words:
        return ":"
    if len(words) == 1 and words[0].kinds <= {"var", "group"}:
        return dyn(_posix(words))
    out = _translate(" ".join(w.text for w in words), _DEPTH[0] + 1)
    if out is None:
        raise ValueError("nested command")
    return out or ":"


def _cmd(args):
    for i, w in enumerate(args):
        if w.raw.lower() in ("/c", "/k"):
            return _inner(args[i + 1:])
    return _external("cmd", args)


CMDLETS = {}
for _names, _fn in (
    ("remove-item rm del erase ri rd rmdir", _rm), ("copy-item cp copy cpi", _copy_move("cp")),
    ("move-item mv move mi", _copy_move("mv")), ("rename-item ren rni", _rename), ("new-item ni", _new_item),
    ("mkdir md", _mkdir), ("set-content sc", _writer("set")), ("add-content ac", _writer("add")), ("out-file", _writer("out")),
    ("tee-object tee", _writer("tee")), ("clear-content clc", _writer("out")),
    ("get-content gc cat type", _cat), ("get-childitem gci ls dir", _ls), ("select-string sls", _grep),
    ("write-output write-host write-verbose write-warning write-error write-debug write-information write-progress echo write", _echo),
    ("set-location sl cd chdir push-location pushd", _cd), ("pop-location popd", lambda a: "cd -"),
    ("out-null", lambda a: "cat > /dev/null"), ("out-host out-string out-default", lambda a: "cat"),
    ("invoke-webrequest iwr invoke-restmethod irm", _web), ("start-process saps start", _start_process),
    ("invoke-expression iex invoke-command icm", lambda a: dyn(_posix(a))), ("powershell pwsh", _nested_ps), ("cmd", _cmd),
):
    for _n in _names.split():
        CMDLETS[_n] = _fn
_DEPTH = [0]


def _base(name):
    """Command name without directory and Windows executable extension, lowercased when it is a bare name."""
    text = name.replace("\\", "/")
    base = text.rsplit("/", 1)[-1]
    if re.search(r"\.(?:exe|cmd|bat|com)$", base, re.I):
        return base[:-4].lower()
    return text if "/" in text else text.lower()


def _external(name, args):
    return " ".join([quote(_base(name))] + [w.posix for w in args])


def _cmdlet(name, args):
    verb_noun = re.fullmatch(r"[A-Za-z]+-[A-Za-z]+", name)
    if is_write_cmdlet(name):
        items = [w.posix for w in args if not (w.raw.startswith("-") and PARAM.match(w.raw))]
        if name.lower() in DISK_CMDLETS:
            return "mkfs.ntfs" + _tail(items)
        return "touch" + _tail(items) if items else WRITE_MARK
    if name.lower() in HARMLESS and verb_noun:
        return " ".join([":"] + [w.posix for w in args])
    return " ".join([name.lower() if verb_noun else quote(_base(name))] + [w.posix for w in args])


def _named(name, args):
    key = _base(name)
    handler = CMDLETS.get(key)
    if handler:
        return handler(args)
    if re.fullmatch(r"[A-Za-z]+-[A-Za-z]+", name):
        return _cmdlet(name, args)
    return _external(name, args)


FILE_CALL = re.compile(r"^\[(?:system\.)?io\.file\]::(\w+)\(", re.I)
FILE_TOOLS = {"readalltext": "cat", "readallbytes": "cat", "readalllines": "cat", "exists": "test -e",
              "writealltext": ":>", "writeallbytes": ":>", "writealllines": ":>", "appendalltext": ":>>",
              "appendalllines": ":>>", "delete": "rm", "copy": "cp", "move": "mv"}  # ":>" is Set-Content's own form


def _file_call(word):
    """[IO.File]::Method(a, b, ..) as the shell command with the same reads and writes, or None if not modelled.
    Path arguments are translated like a cmdlet's; an argument that is not one word becomes "$PS_VAR"."""
    m = FILE_CALL.match(word.raw)
    tool = FILE_TOOLS.get(m.group(1).lower()) if m else None
    if tool is None or _match(word.raw, m.end(), ")") != len(word.raw):
        return None
    args, depth, start, body = [], 0, 0, word.raw[m.end():-1]
    for i, c in enumerate(body + ","):
        depth += c in "([{" and 1 or c in ")]}" and -1 or 0
        if c == "," and depth == 0:
            args.append(body[start:i].strip())
            start = i + 1
    keep = 2 if tool in ("cp", "mv") else 1
    paths = []
    for arg in args[:keep]:
        toks = lex(arg, lambda inner: _translate(inner, _DEPTH[0] + 1) or ":")
        paths.append(toks[0][1].posix if len(toks) == 1 and toks[0][0] == "word" else '"$PS_VAR"')
    rest = [a for a in args[keep:] if "(" in a]  # later arguments run too: their groups are checked
    cmd = f": {tool[1:]} {paths[0]}" if tool.startswith(":") else tool + _tail(paths)
    return (_translate("; ".join(rest)) + " ; " if rest else "") + cmd


def _risky(words):
    first = words[0]
    static = STATIC_CALL.match(first.raw)
    if static and static.group(1).lower() not in SAFE_TYPES:
        return True
    return any(RISKY_METHOD.search(LITERAL_TEXT.sub("", w.raw)) for w in words)


def _command(words, call=False):
    first, rest = words[0], words[1:]
    if call or (first.raw == "." and rest):
        target, args = (first, rest) if call else (rest[0], rest[1:])
        if not target.lit:
            return dyn(_posix(words))
        return _named(target.text, args) if call else ". " + target.posix + _tail([w.posix for w in args])
    filed = _file_call(first) if len(words) == 1 else None
    if filed is not None:
        return filed
    if _risky(words):
        return dyn(_posix(words))
    if first.bare and first.lit and not NUMBER.match(first.text):
        low = first.text.lower()
        if low in KEYWORDS:
            return " ".join([":"] + [w.posix for w in rest])
        return _named(first.text, rest)
    return " ".join(["echo"] + [w.posix for w in words])


def _assign(name, words, redirs):
    name = re.sub(r"^(?:\w+:)", "", name)
    name = name if re.fullmatch(r"[A-Za-z_]\w*", name) else "PS_VAR"
    if not words:
        return name + "="
    head = words[0]
    if head.bare and head.lit and not NUMBER.match(head.text):
        value = "$(" + " ".join([_command(words)] + redirs) + ")"
    elif len(words) == 1:
        value = head.posix
    else:
        value = "$(: " + _posix(words) + ")"
    return name + "=" + value


def _statement(words, redirs, call, assign):
    if assign:
        return _assign(assign[0], words, redirs)
    cmd = _command(words, call) if words else ":"
    return " ".join([cmd] + redirs)


JOIN = {";": " ; ", "|": " | ", "&&": " && ", "||": " || ", "\n": "\n", "&": " & "}


def _translate(text, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError("nested too deeply")
    saved = _DEPTH[0]
    _DEPTH[0] = depth
    try:
        tokens = lex(text, lambda inner: _translate(inner, depth + 1) or ":")
        out, words, redirs, assign, call = [], [], [], None, False

        def flush():
            nonlocal words, redirs, assign, call
            if words or redirs or assign or call:
                out.append(("c", _statement(words, redirs, call, assign)))
            words, redirs, assign, call = [], [], None, False

        i = 0
        while i < len(tokens):
            kind = tokens[i][0]
            if kind == "word":
                words.append(tokens[i][1])
            elif kind == "assign":
                assign = tokens[i][1:]
            elif kind == "redir":
                op = tokens[i][1]
                if op.endswith(("&1", "&2")):
                    redirs.append(op)
                else:
                    if i + 1 >= len(tokens) or tokens[i + 1][0] != "word":
                        raise ValueError("redirection without a target")
                    i += 1
                    target = tokens[i][1]
                    dest = "/dev/null" if target.text.lower() in ("$null", "nul") else target.posix
                    redirs.append(op + ("" if op[0].isdigit() else " ") + dest)
            else:
                op = tokens[i][1]
                if op == "&" and not (words or redirs or assign):
                    call = True
                else:
                    flush()
                    prev = out[-1] if out else None
                    skip = op in (";", "\n") and (prev is None or prev[0] == "s")
                    if not skip:
                        out.append(("s", op))
            i += 1
        flush()
        while out and out[-1][0] == "s" and out[-1][1] in (";", "\n"):
            out.pop()
        if out and (out[0][0] == "s" or (out[-1][0] == "s" and out[-1][1] != "&")):
            raise ValueError("dangling operator")
        return "".join(JOIN[v] if k == "s" else v for k, v in out)
    finally:
        _DEPTH[0] = saved


def translate(command):
    """POSIX-shaped text for a PowerShell command, or None when it cannot be parsed."""
    if not isinstance(command, str):
        return None
    try:
        return _translate(command)
    except (ValueError, RecursionError):
        return None


def as_bash(payload):
    """The payload of a PowerShell tool call as the Bash payload the guards check; any other payload is returned as is."""
    if not isinstance(payload, dict) or payload.get("tool_name") != "PowerShell":
        return payload
    out = {**payload, "tool_name": "Bash", "host_tool_name": "PowerShell"}
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict) and isinstance(tool_input.get("command"), str):
        translated = translate(tool_input["command"])
        out["tool_input"] = {**tool_input, "command": UNPARSEABLE if translated is None else translated}
    return out
