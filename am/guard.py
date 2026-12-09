"""Execution-time permission guard — called by Claude Code / Codex PreToolUse hooks BEFORE a tool runs.

    python <manager>/am/guard.py claude|codex      (hook payload JSON on stdin)

Decisions
  forbidden → always blocked (승인 우회, 인증정보 노출, 상태 파일 위조, 관련 없는 프로젝트 수정)
  gated     → blocked unless projects/<slug>/project.json has a matching approval; the block message
              is the approval request (하려는 일·영향 범위·위험·명령) and is recorded for `am report`
  approve   → `am approve` is never self-served: Claude asks the user in its permission UI, Codex is blocked
  opaque    → what will run can't be known in advance (변수로 부르기, eval, 인코딩된 명령, 스크립트 안 subprocess):
              default allow + audit, unless visible risk signals or opaque=ask in ~/.config/agent-manager/guard.json
              (fallback: the repo's config/guard.json);
              then Claude asks the user, Codex is blocked. File tool decisions are unchanged.
  allowed   → only what is known: reading/text tools, file edits inside the worktree, git/gh (analysed), local
              commits, and the build allowlist (gradlew, npm ci/test/run <script>, tracked unchanged .py/.sh via
              python/POSIX shells or explicit paths, pinned reviewflow collect, python -m unittest).
              Any other program, module or script is opaque — checked for visible risk signals before allowing.

Commands are interpreted, not grepped:
  - escapes (bash \\, PowerShell `, cmd ^) are kept as inert characters while lexing, so an escaped quote
    or ; can neither open a quote nor hide/split a command
  - split on ; && || | & { } and newlines outside quotes; quotes removed when tokenizing
  - $(...) and `...` substitutions are analysed as commands of their own, and a command word or git/gh
    subcommand that comes from a substitution is opaque
  - wrappers are unwrapped and their inner command analysed (bash -c, powershell -Command, cmd /c, env X=1, &,
    sudo, timeout, nice, nohup, stdbuf, setsid, watch, xargs, find -exec, npx/pnpx/bunx/pnpm dlx/npm exec),
    git and gh global options are parsed (git -C <dir> is judged in <dir>, gh -R <repo> is compared with the
    project's repo), git aliases expanded
  - only the command-word position is matched, so `git commit -m "git push docs"` is not a push
A guard is a seatbelt, not a sandbox: script files and PATH tricks are invisible before they run. The backstops
are append-only approvals in CI and server-side branch protection (docs/architecture.md 5장).
Blocking uses exit code 2 + stderr, which both Claude Code and Codex treat as "deny, tell the agent why".
"""
import ast
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

if __package__ in (None, ""):  # run as a script from a hook
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from am import state as S, verification
else:
    from . import state as S, verification

SHELLS = {"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"}
POSIX_SHELLS = {"bash", "sh", "zsh", "dash"}
# PowerShell accepts any prefix of -Command; these options take the next argument as their value.
PS_COMMAND = re.compile(r"-c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?")
PS_OPTS_WITH_ARG = {"-executionpolicy", "-ep", "-ex", "-workingdirectory", "-wd", "-outputformat", "-of", "-o",
                    "-inputformat", "-if", "-in", "-windowstyle", "-w", "-configurationname", "-config",
                    "-settingsfile", "-settings", "-version", "-v", "-custompipename", "-psconsolefile"}
WINDOWS = os.name == "nt"  # scp/rsync treat C:/path as a local drive only on Windows
SCRIPTERS = {"python", "python3", "py", "node", "deno", "bun", "ruby", "perl"}
PY_OPTS_WITH_ARG = {"-X", "-W", "--check-hash-based-pycs"}
PREFIXES = {"&", ".", "call", "start", "start-process", "npx", "pnpx", "bunx"}
SHELL_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "!", "fi", "done", "esac", "time"}
# 프로그램 파일 자리에 오면 표준 입력을 프로그램으로 읽는다(bash /dev/stdin, python3 -)
STDIN_PATHS = {"-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}
# 코드 실행 지점은 내용과 상관없이 확인한다(위협 모델: docs/architecture.md 가드 절).
# 문자열을 쪼개 위험 단어를 숨기는 것("git pu"."sh")은 본문 검사로 막을 수 없으므로, 코드 문자열을 받는
# 옵션 자체를 확인 대상으로 삼는다. SCRIPTERS(python·node·ruby·perl·bun·deno)는 아래 analyze에서 본문을 꺼낸다.
CODE_STRING_FLAGS = {  # 이 인터프리터들은 다음 옵션 뒤 인수를 코드로 실행한다
    "php": re.compile(r"-[rRBE]|--run"), "lua": re.compile(r"-e.*"), "luajit": re.compile(r"-e.*"),
    "osascript": re.compile(r"-e"), "rscript": re.compile(r"-e|--expr.*"), "r": re.compile(r"-e|--expr.*"),
    "jrunscript": re.compile(r"-e"), "groovy": re.compile(r"-e"), "julia": re.compile(r"-e|-E|--eval|--print"),
}
CODE_SUBCOMMANDS = {"deno": {"eval"}}  # deno eval '<코드>'
# 스크립트 뒤에 와도 어떤 인터프리터든 코드를 더 받을 수 있는 옵션(언어 구분 없이 보수적으로) — 하나라도 있으면 clean 아님.
# -e/-E 코드, -f/--file 프로그램 파일, -c/-command 명령, -r/-R/-B/--run(php)·--require·-l(lua 모듈)·-M(perl)·--import
CODE_INPUT_OPTION = re.compile(
    r"(?i)^(?:-[efcrbmilp](?:$|.)|--?(?:eval|exec|source|file|require|expr|print|run|include|load|import|loader|"
    r"command|encodedcommand|enc|ec)(?:$|=.*|:.*))", re.S)
# 인터프리터 목록의 단일 기준. 직접 실행·래퍼·버전 이름(접미사 허용)·코드 옵션·표준입력 판정이 모두 이 상수를 쓴다.
# 추적·미수정 스크립트 파일 하나를 실행하는 형태(_script_run_verdict == clean)일 때만 clean_script, 그 밖은 확인.
AWKS = {"awk", "gawk", "mawk", "nawk"}
INTERPRETERS = frozenset({"python", "python3", "py", "node", "deno", "bun", "ruby", "perl", "php", "php-cgi", "lua",
                          "luajit", "osascript", "pwsh", "powershell", "tclsh", "wish", "rscript", "r", "julia", "groovy",
                          "jrunscript"} | AWKS)
SCRIPT_INTERPRETERS = INTERPRETERS | POSIX_SHELLS  # 스크립트 파일을 실행하는 모든 이름(셸 포함)
# 스크립트 파일 없이 부르면 표준 입력을 프로그램으로 읽는 인터프리터(SCRIPTERS·셸은 각자 규칙, awk는 프로그램 인수 필수)
STDIN_INTERPRETERS = INTERPRETERS - SCRIPTERS - SHELLS - AWKS
OPAQUE_WORDS = {"eval", "iex", "invoke-expression", "invoke-command", "source"}
# wrappers that run the rest of the line as a command: word → (options that take a value, positionals before the command)
WRAPPERS = {"timeout": ({"-s", "--signal", "-k", "--kill-after"}, 1), "nice": ({"-n", "--adjustment"}, 0),
            "nohup": ((), 0), "chronic": ((), 0), "setsid": ((), 0), "unbuffer": ((), 0), "builtin": ((), 0),
            "stdbuf": ({"-i", "-o", "-e"}, 0), "ionice": ({"-c", "-n", "-p", "-P", "-u", "--class", "--classdata"}, 0),
            "exec": ({"-a"}, 0), "command": ((), 0), "caffeinate": ((), 0)}
XARGS_WITH_ARG = {"-I", "-L", "-l", "-n", "-P", "-s", "-d", "-a", "-E", "--arg-file", "--delimiter", "--max-args",
                  "--max-procs", "--max-lines", "--max-chars", "--replace", "--eof"}
WATCH_WITH_ARG = {"-n", "--interval", "-q", "--equexit"}
# Known commands. Anything else is opaque (visible risk check before default allow) unless it is gated (the approval is then the check).
READ_ONLY = {  # read or print only — safe even with arguments nobody has seen (xargs, find -exec)
    "ls", "dir", "cat", "type", "head", "tail", "wc", "grep", "egrep", "fgrep", "rg", "echo", "printf", "pwd", "diff",
    "cmp", "sort", "uniq", "cut", "tr", "true", "false", "test", "[", "[[", "which", "where", "whereis", "date",
    "basename", "dirname", "realpath", "readlink", "tree", "stat", "file", "du", "df", "jq", "nl", "column", "comm",
    "paste", "fold", "rev", "tac", "seq", "sleep", "md5sum", "sha1sum", "sha256sum", "shasum", "whoami", "uname", "id",
    "ps", "exit", "return", ":", "wait", "clear", "for", "case", "in", "read", "shift",
    "get-childitem", "gci", "get-content", "gc", "select-string", "sls", "get-location", "gl", "test-path", "resolve-path",
    "get-item", "gi", "measure-object", "measure", "select-object", "select", "where-object", "?", "sort-object",
    "format-table", "ft", "format-list", "fl", "out-string", "write-output", "write-host", "get-command", "gcm",
    "get-date", "split-path", "join-path", "convertfrom-json", "convertto-json", "get-process", "gps", "foreach-object",
    "%", "out-null", "get-filehash", "start-sleep", "get-help", "get-member", "gm", "group-object", "compare-object",
    "get-itemproperty", "out-host", "format-wide"}
WRITERS = {  # change files only; every target is checked with classify_file
    "mkdir", "md", "new-item", "ni", "touch", "cp", "copy", "copy-item", "cpi", "mv", "move", "move-item", "mi", "rm",
    "del", "erase", "remove-item", "ri", "rmdir", "rd", "tee", "set-content", "sc", "add-content", "ac", "out-file",
    "rename-item", "rni", "ren", "rename", "unlink", "truncate", "clear-content", "clc", "chmod", "sed", "awk"}
KNOWN = READ_ONLY | WRITERS | {"set", "cd", "chdir", "pushd", "popd", "set-location", "sl", "push-location",
                               "pop-location", "orca", "git", "gh", "find"}
# options that make a "read only" tool run a program (sort -o / uniq OUT / tree -o write files: _write_targets)
# 다른 프로그램을 실행(또는 파일을 씀)하는 옵션 → 내용과 상관없이 확인. 두 글자 옵션은 값을 붙여 써도 잡는다.
UNSAFE_OPTION_WORDS = {
    "rg": {"--pre", "--pre-glob"}, "diff": {"--output"}, "date": {"-s", "--set"},
    "man": {"-P", "--pager", "-H", "--html", "--browser"},
    "less": {"-o", "-O", "--log-file", "--LOG-FILE", "--lesskey-file", "--lesskey-src", "-k"},
    "tar": {"--to-command", "--use-compress-program", "-I", "--checkpoint-action", "--info-script", "-F",
            "--new-volume-script", "--rsh-command", "--rmt-command"},
    "sort": {"--compress-program"},
}  # rsync -e/--rsh/--rsync-path는 _remote_deploy가 안쪽 ssh 명령까지 해석한다
# 짧은 옵션 묶음 안의 실행 옵션(tar -xIzstd …)
UNSAFE_SHORT_LETTERS = {"tar": "IF"}
# read-only tools that may run with arguments nobody has seen (xargs, find -exec): no option of theirs runs a
# program or writes a file — sort/uniq/tree/rg/diff/date/file have such options, so they need visible arguments
STDIN_ARGS_SAFE = READ_ONLY - {"sort", "uniq", "tree", "rg", "diff", "date", "file"}
# a variable name that holds a secret: printing it (echo $X, cmd %X%, PowerShell env:X) is 인증정보 노출
SECRET_NAME = re.compile(r"TOKEN|SECRET|PASSW(?:OR)?D|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|AUTH(?!OR)", re.I)
GIT_GLOBAL_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env", "--super-prefix"}
GIT_BUILTINS = {"add", "am", "apply", "archive", "bisect", "blame", "branch", "bundle", "cat-file", "checkout", "cherry-pick",
                "clean", "clone", "commit", "config", "describe", "diff", "fetch", "format-patch", "gc", "grep", "init", "log",
                "ls-files", "ls-remote", "ls-tree", "merge", "merge-base", "mv", "notes", "pull", "push", "range-diff", "rebase",
                "reflog", "remote", "reset", "restore", "rev-list", "rev-parse", "revert", "rm", "shortlog", "show", "sparse-checkout",
                "stash", "status", "submodule", "switch", "symbolic-ref", "tag", "update-ref", "worktree", "help", "version",
                "replace", "for-each-ref", "show-ref", "check-ignore", "check-attr", "name-rev", "count-objects", "cherry",
                "whatchanged", "var", "hash-object", "fsck", "verify-commit", "verify-tag", "show-branch", "diff-tree",
                "diff-index", "diff-files", "merge-tree", "prune", "maintenance", "pack-refs", "update-index"}
GIT_RUNS_HOOKS = {"commit", "merge", "rebase", "am", "cherry-pick", "revert", "push", "checkout", "switch", "pull", "worktree"}
# config keys a git command may set (git config <key> <value>, git -c key=value) — anything else can run a program
GIT_SAFE_CONFIG = re.compile(r"^(user\.(name|email)|core\.(autocrlf|quotepath|safecrlf|ignorecase|filemode|longpaths)|color\..+"
                             r"|push\.(default|autosetupremote)|pull\.(rebase|ff)|init\.defaultbranch|advice\..+|log\..+"
                             r"|fetch\.prune|rerere\.enabled|merge\.conflictstyle|i18n\..+|column\..+|status\..+)$")
GIT_MUTATING = {"commit", "add", "push", "merge", "reset", "checkout", "switch", "rm", "mv", "stash", "apply", "am",
                "rebase", "cherry-pick", "revert", "tag", "branch", "clean", "worktree", "restore", "pull", "fetch", "update-ref"}
GIT_REWRITES_FILES = {"rm", "mv", "restore", "checkout", "reset", "stash", "apply", "am", "cherry-pick", "revert", "switch"}
# git global options before the subcommand (exact names — git does not abbreviate these)
GIT_GLOBAL_OK = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env", "--no-pager",
                 "-P", "--bare", "--no-replace-objects", "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs",
                 "--icase-pathspecs", "--no-optional-locks", "--no-advice", "--version", "--help", "-v", "-h", "-p", "--paginate",
                 "--html-path", "--man-path", "--info-path", "--no-lazy-fetch"}


def _opts(text):
    return frozenset(text.split())


# Options of the reading subcommands (names without "--"; "--no-<name>" of a listed name is fine too). Anything else is
# ask: --upload-pack/--exec run a program, --ext-diff/--textconv run a configured driver, -O (grep) a pager,
# --output/-o/--file write a file (those are parsed and checked like any write, see _git_options).
GIT_DIFF_LONG = _opts("""patch no-patch raw patch-with-raw patch-with-stat stat numstat shortstat dirstat dirstat-by-file
    cumulative compact-summary summary name-only name-status submodule color color-moved color-moved-ws word-diff
    word-diff-regex color-words renames rename-empty check ws-error-highlight full-index binary abbrev break-rewrites
    find-renames find-copies find-copies-harder irreversible-delete diff-filter pickaxe-all pickaxe-regex find-object
    skip-to rotate-to relative text ignore-cr-at-eol ignore-space-at-eol ignore-space-change ignore-all-space
    ignore-blank-lines ignore-matching-lines inter-hunk-context function-context exit-code quiet
    ignore-submodules src-prefix dst-prefix prefix default-prefix line-prefix ita-invisible-in-index
    ita-visible-in-index minimal patience histogram anchored diff-algorithm unified indent-heuristic stat-width
    stat-name-width stat-graph-width stat-count output-indicator-new output-indicator-old output-indicator-context
    diff-merges combined-all-paths remerge-diff cc dd null merge-base cached staged index base ours theirs
    no-ext-diff no-textconv""")
GIT_REV_LONG = _opts("""max-count skip since after until before since-as-filter author committer grep-reflog grep
    all-match invert-grep regexp-ignore-case basic-regexp extended-regexp fixed-strings perl-regexp remove-empty merges
    min-parents max-parents first-parent exclude-first-parent-only not all branches tags remotes glob exclude
    exclude-hidden reflog alternate-refs single-worktree ignore-missing bisect stdin cherry-mark cherry-pick left-only
    right-only cherry walk-reflogs merge boundary simplify-by-decoration full-history dense sparse simplify-merges
    ancestry-path show-pulls date-order author-date-order topo-order reverse walk do-walk pretty format abbrev-commit
    oneline encoding expand-tabs notes show-notes standard-notes show-signature relative-date date parents children
    left-right graph show-linear-break count decorate decorate-refs decorate-refs-exclude clear-decorations source
    mailmap use-mailmap full-diff log-size objects objects-edge unpacked filter in-commit-order follow root""")
GIT_LOG = (GIT_DIFF_LONG | GIT_REV_LONG, "psuzRawWDtmcrbhqigEFPv", "MCBX", "USGOlIXnL")
GIT_DIFF = (GIT_DIFF_LONG, "psuzRawWDtmcrbhq", "MCBX", "USGOlI")
GIT_READ_OPTS = {
    "log": GIT_LOG, "show": GIT_LOG, "whatchanged": GIT_LOG, "rev-list": GIT_LOG, "diff": GIT_DIFF,
    "diff-tree": (GIT_LOG[0] | _opts("no-commit-id always"), GIT_LOG[1], "MCBX", GIT_LOG[3]),
    "diff-index": GIT_DIFF, "diff-files": GIT_DIFF,
    "range-diff": (GIT_LOG[0] | _opts("creation-factor dual-color left-only right-only"), GIT_LOG[1], "MCBX", GIT_LOG[3]),
    "shortlog": (GIT_REV_LONG | _opts("numbered summary email committer group"), "nsecig", "w", "L"),
    "format-patch": (GIT_LOG[0] | _opts("""output-directory numbered start-number numbered-files keep-subject signoff
        stdout cover-letter attach inline thread in-reply-to ignore-if-in-upstream always cover-from-description
        description-file subject-prefix rfc filename-max-length reroll-count to from force-in-body-from
        add-header signature signature-file suffix zero-commit progress interdiff range-diff creation-factor
        encode-email-headers"""), "psuzRawWDtmcrbhqnNksv", "MCBX", "USGOlIo"),
    "status": (_opts("""short branch show-stash porcelain long verbose untracked-files ignore-submodules ignored column
        ahead-behind renames find-renames null"""), "sbvz", "uM", ""),
    "ls-files": (_opts("""cached deleted modified others ignored stage unmerged killed directory empty-directory eol
        full-name recurse-submodules abbrev exclude exclude-from exclude-per-directory exclude-standard error-unmatch
        with-tree format deduplicate sparse resolve-undo debug"""), "cdmoiskutvfz", "", "xX"),
    "rev-parse": (_opts("""show-toplevel git-dir git-common-dir absolute-git-dir is-inside-work-tree is-inside-git-dir
        is-bare-repository is-shallow-repository show-prefix show-cdup abbrev-ref short verify quiet symbolic
        symbolic-full-name all branches tags remotes glob exclude default revs-only revs flags sq sq-quote not prefix
        local-env-vars git-path show-superproject-working-tree shared-index-path show-object-format show-ref-format
        path-format since after until before disambiguate resolve-git-dir keep-dashdash stop-at-non-option stuck-long
        exclude-hidden"""), "q", "", ""),
    "ls-remote": (_opts("heads tags refs quiet get-url symref sort branches exit-code server-option"), "qhtb", "", "o"),
    "ls-tree": (_opts("long name-only name-status object-only full-name full-tree abbrev format"), "drtlz", "", ""),
    "cat-file": (_opts("""batch batch-check batch-command batch-all-objects buffer unordered follow-symlinks
        allow-unknown-type mailmap use-mailmap path filter"""), "tsepZz", "", ""),
    "blame": (_opts("""root show-stats score-debug show-name show-number porcelain line-porcelain reverse first-parent
        encoding contents date ignore-rev ignore-revs-file color-lines color-by-age progress show-email abbrev
        incremental minimal since until no-textconv"""), "bfnpltsewc", "MC", "LS"),
    "describe": (_opts("""all tags contains abbrev candidates exact-match debug long match exclude always first-parent
        dirty broken"""), "", "", ""),
    "for-each-ref": (_opts("""count shell perl python tcl sort format color points-at merged contains ignore-case
        omit-empty exclude include-root-refs stdin"""), "spi", "", ""),
    "show-ref": (_opts("head branches heads tags dereference hash verify abbrev quiet exclude-existing exists"), "dsq", "", ""),
    "merge-base": (_opts("all octopus independent is-ancestor fork-point"), "a", "", ""),
    "name-rev": (_opts("tags refs exclude all annotate-stdin stdin name-only undefined always"), "", "", ""),
    "count-objects": (_opts("verbose human-readable"), "vH", "", ""),
    "check-ignore": (_opts("quiet verbose stdin non-matching index"), "qvnz", "", ""),
    "check-attr": (_opts("all cached stdin source"), "az", "", ""),
    "grep": (_opts("""cached index untracked exclude-standard recurse-submodules text no-textconv ignore-case max-depth
        recursive word-regexp invert-match full-name extended-regexp basic-regexp perl-regexp fixed-strings
        line-number column files-with-matches name-only files-without-match null only-matching count color break
        heading show-function context after-context before-context function-context max-count threads and or not
        all-match quiet"""), "aiIrwvhHEGPFnlLzocpWq", "", "ABCmef"),
    "branch": (_opts("""list all remotes verbose quiet show-current contains merged points-at sort format color column
        abbrev omit-empty ignore-case track set-upstream-to unset-upstream move copy delete force create-reflog
        recurse-submodules"""), "arlvqitmMcCdDf", "", "u"),
    "tag": (_opts("""list sort contains merged points-at format color column ignore-case omit-empty verify annotate
        message file edit force delete cleanup create-reflog trailer sign local-user"""), "lviaefds", "n", "mFu"),
    "config": (_opts("""global system local worktree file blob list get get-all get-regexp get-urlmatch replace-all add
        unset unset-all rename-section remove-section get-color get-colorbool includes show-origin show-scope
        name-only null type bool int bool-or-int path expiry-date default fixed-value comment regexp value url"""),
               "lz", "", "f"),
    "cherry": (_opts("verbose abbrev"), "v", "", ""),
    "show-branch": (_opts("""remotes all current topo-order date-order sparse more list merge-base independent name
        sha1-name topics reflog color"""), "rag", "", ""),
    "bundle": (GIT_REV_LONG | _opts("quiet progress all-progress all-progress-implied version"), "q", "", "n"),
    "var": (frozenset(), "l", "", ""), "version": (_opts("build-options"), "", "", ""),
    "help": (_opts("all guides config verbose external-commands aliases user-interfaces developer-interfaces"), "agcv", "", ""),
    "archive": (_opts("format list verbose prefix output add-file add-virtual-file worktree-attributes mtime"), "lv", "", "o"),
    "worktree": (_opts("porcelain verbose expire"), "vz", "", ""),
    "stash": (GIT_LOG[0] | _opts("include-untracked only-untracked"), GIT_LOG[1], GIT_LOG[2], GIT_LOG[3]),
    "reflog": (GIT_LOG[0], GIT_LOG[1], GIT_LOG[2], GIT_LOG[3]),
    "remote": (_opts("verbose push all"), "vn", "", ""),
}
# subcommands with modes: the allowlist covers the listed (reading) modes; other modes get the deny list below
GIT_READ_MODES = {"stash": {"list", "show"}, "reflog": {"", "show", "list", "exists"}, "worktree": {"list"},
                  "remote": {"", "show", "get-url"}}
GIT_DIFF_OUTPUT = {"diff", "log", "show", "whatchanged", "rev-list", "diff-tree", "diff-index", "diff-files",
                   "range-diff", "format-patch", "stash", "reflog"}
# every other subcommand: these run a program or write a file (an abbreviation like --upload= counts too)
GIT_EXEC_LONG = ("--upload-pack", "--receive-pack", "--exec", "--ext-diff", "--textconv", "--open-files-in-pager",
                 "--template", "--config", "--config-env", "--separate-git-dir", "--output", "--output-directory",
                 "--extcmd")
GIT_EXEC_SHORT = {"clone": "uc", "rebase": "x"}
GIT_STRATEGIES = {"ort", "recursive", "resolve", "octopus", "ours", "subtree"}
GH_API_WITH_VALUE = {"-H", "--header", "-X", "--method", "-f", "-F", "--field", "--raw-field", "--input", "-q", "--jq",
                     "-t", "--template", "--cache", "-p", "--preview", "--hostname"}
GH_GLOBAL_WITH_ARG = {"-R", "--repo", "--hostname"}
MAIN = {"main", "master"}
SAFE_DELETE = {"node_modules", "dist", "build", ".next", "out", "coverage", "__pycache__", ".pytest_cache", ".turbo", ".cache", "target"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "apply_patch"}
BYPASS_FLAGS = {"--dangerously-skip-permissions", "--dangerously-bypass-approvals-and-sandbox", "--yolo"}
SECRET_LISTERS = {"printenv", "get-childitem env:", "gci env:", "dir env:", "ls env:", "set", "export", "export -p",
                  "declare", "declare -p", "declare -x", "typeset", "typeset -p", "typeset -x"}
# commands that change the environment of everything after them on the same command line
ENV_SETTERS = {"export", "declare", "typeset", "readonly", "local", "unset", "setx", "setenv", "shopt", "alias"}
CD_WORDS = {"cd", "chdir", "pushd", "popd", "set-location", "sl", "push-location", "pop-location"}

# 쉬운 말 — 사용자에게 그대로 보여 준다
IMPACT = {
    "repo_create": ("GitHub에 새 저장소가 생긴다", "공개로 만들면 코드를 누구나 볼 수 있다"),
    "repo_visibility": ("저장소가 공개↔비공개로 바뀐다", "공개로 바꾸면 지금까지의 코드와 기록이 모두 보인다"),
    "repo_delete": ("GitHub 저장소와 그 안의 기록이 통째로 지워진다", "되살릴 수 없다"),
    "merge_main": ("작업한 코드가 완성본(main)에 들어간다", "문제가 있으면 완성본이 깨진다 (되돌리기는 가능하지만 번거롭다)"),
    "merge_local": ("작업한 코드가 완성본(main)에 바로 들어간다", "자동 검사와 리뷰를 건너뛴다"),
    "push": ("내 PC의 코드가 GitHub에 올라간다", "공개 저장소면 바로 누구나 볼 수 있고, 올린 기록은 지우기 어렵다"),
    "remote_api": ("GitHub 저장소의 내용·설정이 바뀐다", "어떤 변경인지에 따라 되돌리기 어렵다"),
    "deploy": ("서비스가 실제로 바뀐다", "실제 사용자에게 바로 영향이 가고, 비용이 생길 수 있다"),
    "db_change": ("데이터베이스의 구조나 데이터가 바뀐다", "저장된 데이터가 지워지거나 깨질 수 있다"),
    "system_permission": ("이 PC 전체 설정이 바뀐다 (이 프로젝트만이 아님)", "다른 프로그램·보안 설정에 영향을 줄 수 있다"),
    "credentials": ("비밀번호·API 키 파일(.env)을 연다", "비밀값이 대화 기록에 남을 수 있다"),
    "destructive_delete": ("파일이나 작업 기록이 지워진다", "되살리지 못할 수 있다"),
    "architecture_policy": ("프로젝트의 큰 규칙 문서(ADR)가 바뀐다", "앞으로 모든 작업이 이 규칙을 따르게 된다"),
}
SUBST = "\x00SUBST\x00"  # placeholder for a $(...)/`...` result
INERT = 0xF0000  # an escaped character becomes chr(INERT + code): no lexer treats it as a quote or an operator
INERT_RE = re.compile("[\U000F0000-\U000F00FF]")


# ---------- helpers ----------

_CACHE = {}  # per judgement (cleared by decide / classify_command at depth 0): every git answer and repo lookup


def _cached(key, fn):
    if key not in _CACHE:
        _CACHE[key] = fn()
    return _CACHE[key]


def _run(cwd, args, stdin=None):
    """git -C cwd <args> → CompletedProcess (bytes) or None; one process per distinct question per judgement."""
    def go():
        try:
            return subprocess.run(["git", "-C", str(cwd), *args], input=stdin, capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
    return _cached(("git", str(cwd), tuple(args), stdin), go)


def _git(cwd, *args):
    r = _run(cwd, args)
    return r.stdout.decode("utf-8", "replace").strip() if r is not None and r.returncode == 0 else ""


def _norm(path):
    # realpath: Windows 8.3 short names (C:\Users\RUNNER~1) and symlinks/junctions → the real long path, so
    # the same folder compares equal however git, tempfile or the agent spelled it
    return os.path.normcase(os.path.realpath(str(path))).rstrip("\\/")


def _under(path, root):
    p, r = _norm(path), _norm(root)
    return p == r or p.startswith(r + os.sep)


def _abs(path, cwd):
    path = os.path.expanduser(path) if str(path).startswith("~") else path  # the shell expands ~ before the command runs
    return Path(os.path.abspath(Path(path) if os.path.isabs(path) else Path(cwd) / path))


def _rel(path, top):
    """Path inside top → the git path (forward slashes, the file system's real case)."""
    return os.path.relpath(os.path.realpath(str(path)), os.path.realpath(str(top))).replace("\\", "/")


def _git_dirs(cwd):
    """(work tree top, common git dir) found the way git finds them — the nearest .git folder or `gitdir:` file —
    without starting a process. (None, None) outside a repository."""
    def find():
        d = Path(os.path.realpath(str(cwd)))
        for folder in (d, *d.parents):
            dot = folder / ".git"
            try:
                if dot.is_dir():
                    return str(folder), dot
                if dot.is_file():
                    m = re.match(r"gitdir:\s*(.+)", dot.read_text(encoding="utf-8").strip())
                    if not m:
                        return None, None
                    gitdir = _abs(m.group(1).strip(), folder)
                    common = gitdir / "commondir"
                    return str(folder), (_abs(common.read_text(encoding="utf-8").strip(), gitdir) if common.is_file() else gitdir)
            except OSError:
                return None, None
        return None, None
    return _cached(("dirs", str(cwd)), find)


def _repo_top(cwd):
    return _git_dirs(cwd)[0]


def _top(cwd):
    return _repo_top(cwd) or str(cwd)


def _same_path(a, b):
    """macOS·Windows 기본 파일 시스템은 대소문자를 구분하지 않는다(Windows는 normcase가 이미 소문자로 맞춤)."""
    x, y = _norm(a), _norm(b)
    return x == y or sys.platform == "darwin" and x.casefold() == y.casefold()


def _github_repo(url):
    """GitHub 원격 주소 → owner/name(소문자). github.com이 아닌 주소(비슷한 이름 포함)는 None."""
    m = re.fullmatch(r"(?:(?:https?|ssh|git)://(?:[^@/\s]+@)?|[^@/\s:]+@)github\.com(?::\d+)?[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/*",
                     url.strip(), re.I)
    return f"{m.group(1)}/{m.group(2)}".lower() if m else None


def _origin_repo(common):
    """<git 공통 폴더>/config의 origin 주소 → GitHub owner/name. 프로세스 없이 파일만 읽는다.
    push가 실제로 가는 곳으로 판정한다: pushurl이 있으면 그 주소(여럿이면 모두 같은 레포여야), 없으면 url.
    url과 pushurl이 다른 레포면 관리 대상으로 보지 않는다(PR #36 검수 3)."""
    def read():
        try:
            text = (Path(common) / "config").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        section, urls, pushurls = None, [], []
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("["):
                m = re.fullmatch(r'\[\s*remote\s+"([^"]*)"\s*\]', line)
                section = m.group(1) if m else None
                continue
            m = re.fullmatch(r"(url|pushurl)\s*=\s*(.+)", line, re.I)
            if m and section == "origin":
                (pushurls if m.group(1).lower() == "pushurl" else urls).append(_github_repo(m.group(2).strip().strip('"')))
        if not urls:
            return None
        found = set(urls + pushurls)  # 주소가 여럿(push가 모두로 감)이거나 pushurl이 다르면 하나로 정할 수 없음
        return found.pop() if len(found) == 1 else None
    return _cached(("origin", str(common)), read)


def _guard_home():
    """가드 자신의 매니저 레포(이 am 패키지가 있는 폴더) — 훅이 부른 가드 위치(~/.config/agent-manager/home)."""
    return Path(S.__file__).resolve().parent.parent


def _manager_roots(root=None):
    """root와 같은 저장소(같은 git 공통 폴더)의 매니저 작업 폴더 전부 — root 먼저, 그다음 git이 아는 순서.
    사용자는 매니저 레포를 원본과 다른 git worktree(Orca 작업 폴더)에서 동시에 쓰고, 프로젝트 기록
    (projects/·.am/local.json)이 폴더마다 다르다(2026-12-02~04: 쉽앤핑은 대장 폴더에만 등록).
    프로세스 없이 <공통 폴더>/worktrees/*/gitdir만 읽고, 그 폴더의 .git이 같은 공통 폴더를 가리킬 때만 넣는다."""
    base = Path(root or S.ROOT)

    def find():
        out = [base]
        top, common = _git_dirs(base)
        if not common or not _same_path(top, base):  # 저장소 맨 위가 아니면(상위 폴더의 다른 저장소) root만
            return out
        common = Path(common)
        tops = [common.parent] if common.name == ".git" else []
        try:
            entries = sorted((common / "worktrees").iterdir())
        except OSError:
            entries = []
        for entry in entries:
            try:
                tops.append(_abs((entry / "gitdir").read_text(encoding="utf-8").strip(), entry).parent)
            except OSError:
                continue
        for top in tops:
            theirs = _git_dirs(top)
            if theirs[1] and _same_path(theirs[0], top) and _same_path(theirs[1], common) \
                    and not any(_same_path(top, r) for r in out):
                out.append(Path(top))
        return out
    return _cached(("roots", str(base)), find)


def _registered_roots(root=None):
    """_manager_roots 중 실제로 매니저로 쓰는 폴더: 가드 위치, 또는 등록 기록(.am/local.json)이 있는 폴더.
    매니저 레포를 고치는 개발 브랜치 작업자 폴더(등록 기록 없음)의 projects/ 사본·상태는 보지 않는다(PR #37 검수 3·4).
    작업 폴더가 하나뿐이면(다른 worktree 없음) 예전처럼 그 폴더."""
    roots = _manager_roots(root)
    if len(roots) == 1:
        return roots
    home = _guard_home()
    return [r for r in roots if _same_path(r, home) or S.local_file(r).is_file()]


def _session_root(cwd, root=None):
    """판정 기준이 되는 매니저 폴더: cwd가 root와 같은 저장소의 다른 매니저 작업 폴더 안이면 그 폴더, 아니면 root."""
    top = _repo_top(cwd)
    if top:
        for r in _manager_roots(root):
            if _same_path(r, top):
                return r
    return Path(root or S.ROOT)


def _registered_in(cwd, root=None):
    """.am/local.json에 등록된 원래 레포 경로로만 찾은 (프로젝트, 그 프로젝트를 등록한 매니저 폴더) — origin 맞추기 없음.
    같은 저장소의 매니저 작업 폴더를 root부터 차례로 본다."""
    common = _git_dirs(cwd)[1]
    if not common:
        return None, None
    main_checkout = Path(common).parent

    def find():
        for i, r in enumerate(_manager_roots(root)):
            for slug, path in S.load_local(r)["paths"].items():
                # 다른 매니저 폴더는 상태 파일까지 있어야(등록만 남은 흔적은 보지 않는다)
                if _same_path(path, main_checkout) and (i == 0 or S.project_file(slug, r).is_file()):
                    return slug, r
        return None, None
    return _cached(("registered", str(main_checkout), str(root)), find)


def _registered_project(cwd, root=None):
    return _registered_in(cwd, root)[0]


def _find_project(cwd, root=None):
    """cwd (any worktree) → (slug, 그 프로젝트의 상태를 가진 매니저 폴더), via the main checkout path registered in .am/local.json.
    Orca 작업 폴더처럼 원래 레포가 이 기기에 등록돼 있지 않으면 origin 주소(GitHub owner/name)를
    projects/*/project.json의 repo와 맞춘다(2026-12-01 사례: 작업 폴더의 push가 '관리 대상이 아닌 저장소'로 멈춤).
    같은 저장소의 매니저 작업 폴더(git worktree)에 등록된 프로젝트를 모두 합쳐 찾는다 — root(세션의 매니저 폴더)가 먼저."""
    common = _git_dirs(cwd)[1]
    if not common:
        return None, None
    found = _registered_in(cwd, root)
    if found[0]:
        return found
    origin = _origin_repo(common)
    if not origin:
        return None, None
    return _project_by_repo(origin, root)


def _project_by_repo(name, root=None):
    """GitHub owner/name(소문자) → 그 repo로 등록된 (slug, 매니저 폴더). 같은 저장소의 매니저 작업 폴더를 root부터.
    projects/는 git으로 공유돼 다른 작업 폴더(브랜치를 딴 작업자 폴더 등)에 사본이 있을 수 있다 → 그 프로젝트를
    .am/local.json에 등록한(이 기기에서 실제로 맡은) 폴더를 먼저, 없으면 처음 찾은 폴더.
    가드 위치와 등록 기록(.am/local.json)이 있는 폴더만 본다 — 개발 브랜치 폴더의 사본은 관리 기록이 아니다."""
    def find():
        first = (None, None)
        for r in _registered_roots(root):
            for q in S.all_projects(r):
                if (q.get("repo") or "").lower() == name:
                    if q["slug"] in S.load_local(r)["paths"]:
                        return q["slug"], r
                    first = first if first[0] else (q["slug"], r)
        return first
    return _cached(("repo-slug", name, str(root)), find)


def resolve_project(cwd, root=None):
    return _find_project(cwd, root)[0]


def _seen(tag, seg):
    return {"kind": "seen", "seg": seg, "tag": tag}


def _finding(kind, seg, **kw):
    return {"kind": kind, "seg": seg, **kw}


def _gated(gate, seg, ref=None, where=None, what=None, repo=None, protected=False):
    """protected: the action can roll back state files (approvals) → never passes under auto_gates."""
    impact, risk = IMPACT[what or gate]
    f = _finding("gated", seg, gate=gate, ref=ref, where=where, impact=impact, risk=risk, repo=repo)
    if protected:
        f["protected"] = True
    return f


# ---------- lexing ----------

def extract_substitutions(cmd):
    """$(...) and `...` outside single quotes → (cmd with SUBST placeholders, [inner commands], unbalanced?)."""
    out, inner, i, q = [], [], 0, None
    while i < len(cmd):
        ch = cmd[i]
        if q == "'":
            out.append(ch)
            q = None if ch == "'" else q
        elif ch == "'" and q is None:
            q = "'"
            out.append(ch)
        elif ch == '"':
            q = None if q == '"' else '"'
            out.append(ch)
        elif cmd.startswith("$(", i):
            depth, j = 1, i + 2
            while j < len(cmd) and depth:
                depth += {"(": 1, ")": -1}.get(cmd[j], 0)
                j += 1
            if depth:
                return cmd, inner, True
            inner.append(cmd[i + 2:j - 1])
            out.append(SUBST)
            i = j
            continue
        elif ch == "`":
            j = cmd.find("`", i + 1)
            if j < 0:
                return cmd, inner, True
            inner.append(cmd[i + 1:j])
            out.append(SUBST)
            i = j + 1
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out), inner, False


def _parameter_braces(cmd):
    return {i for match in re.finditer(r"\$\{[A-Za-z_]\w*\}", cmd)
            for i in (match.start() + 1, match.end() - 1)}


def split_commands(cmd):
    """Split on ; | & { } ( ) and newlines that are outside quotes. `&` inside a redirection (2>&1, &>file, >&2) is not a separator."""
    out, cur, q = [], [], None
    braces = _parameter_braces(cmd)
    for i, ch in enumerate(cmd):
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur.append(ch)
        elif ch == "&" and ((i > 0 and cmd[i - 1] in "<>") or (i + 1 < len(cmd) and cmd[i + 1] == ">")):
            cur.append(ch)
        elif i in braces or cmd[i:i + 2] == "{}" or ch == "}" and i > 0 and cmd[i - 1] == "{":
            cur.append(ch)
        elif ch in ";|&\n{}()":
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [s.strip() for s in out if s.strip()]


def piped_segments(cmd):
    """split_commands와 같은 구분 → 각 조각이 파이프(| 또는 |&, ||는 제외)로 표준 입력을 받는지."""
    flags, cur, seps, q = [], [], "", None
    braces = _parameter_braces(cmd)
    for i, ch in enumerate(cmd):
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur.append(ch)
        elif ch == "&" and ((i > 0 and cmd[i - 1] in "<>") or (i + 1 < len(cmd) and cmd[i + 1] == ">")):
            cur.append(ch)
        elif i in braces or cmd[i:i + 2] == "{}" or ch == "}" and i > 0 and cmd[i - 1] == "{":
            cur.append(ch)
        elif ch in ";|&\n{}()":
            if "".join(cur).strip():
                flags.append(_pipe_sep(seps))
                seps = ""
            seps += ch
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        flags.append(_pipe_sep(seps))
    return flags


def _pipe_sep(seps):
    # a | b, a |& b, a | (b), a | { b; } — ||는 파이프가 아니다.
    return "|" in seps and "||" not in seps


def tokens(seg):
    """Whitespace split outside quotes, quotes removed (backslashes kept — Windows paths); inert escapes restored."""
    toks, cur, q, has = [], [], None, False
    for ch in seg:
        if q:
            if ch == q:
                q = None
            else:
                cur.append(ch)
        elif ch in "\"'":
            q, has = ch, True
        elif ch.isspace():
            if cur or has:
                toks.append(restore("".join(cur)))
            cur, has = [], False
        else:
            cur.append(ch)
    if cur or has:
        toks.append(restore("".join(cur)))
    return toks


def restore(s):
    return INERT_RE.sub(lambda m: chr(ord(m.group()) - INERT), s)


def _escapes(s, esc, in_double, single_quotes=True):
    """Shell escapes, applied the way that shell reads them: an escaped letter is the letter (g\\it → git); an escaped
    quote, operator, $ or space becomes an inert character, so it can neither open a quote nor split the command.
    in_double: characters the escape still works on inside "…" (None = escape is literal there)."""
    out, q, i = [], None, 0
    while i < len(s):
        ch = s[i]
        if q == "'":
            q = None if ch == "'" else q
            out.append(ch)
        elif ch == "'" and q is None and single_quotes:
            q = "'"
            out.append(ch)
        elif ch == "'" and not single_quotes and q is None:
            out.append(chr(INERT + ord(ch)))  # cmd.exe has no single quotes
        elif ch == '"':
            q = None if q == '"' else '"'
            out.append(ch)
        elif ch == esc and i + 1 < len(s) and (q is None or in_double is not None and s[i + 1] in in_double):
            nxt = s[i + 1]
            if nxt == "\n" and esc == "\\":
                pass  # line continuation
            elif nxt.isalnum() or nxt == "_" or ord(nxt) > 127:
                out.append(nxt)
            else:
                out.append(chr(INERT + ord(nxt)))
            i += 1
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def bash_escapes(s):
    return _escapes(s, "\\", '$`"\\\n')


# Windows 드라이브 경로(C:\Users\RUNNER~1\…): Bash 이스케이프가 \U·\R을 글자로 풀면 C:UsersRUNNER~1…(작업 폴더 안
# 상대 경로)이 되어 사용자 폴더·상태 파일 검사를 빠져나간다 → 역슬래시를 /로 바꾼 표기도 함께 검사(보수적으로)
WIN_DRIVE_PATH = re.compile(r"(?<![\w\\/:.~$-])([A-Za-z]:\\[^\s|;&<>()]*)")


def windows_drive_paths(s):
    """C:\\a\\b 표기의 역슬래시를 /로(따옴표 안팎 모두). 드라이브 경로가 없으면 그대로."""
    return WIN_DRIVE_PATH.sub(lambda m: m.group(1).replace("\\", "/"), s)


def ps_escapes(s):
    return _escapes(s, "`", "".join(map(chr, range(32, 127))) + "\n")


def cmd_escapes(s):
    return _escapes(s, "^", None, single_quotes=False)


def unquoted(seg):
    """seg with quoted text blanked — for operators like > that only count outside quotes."""
    out, q = [], None
    for ch in seg:
        if q:
            out.append(" ")
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _word(tok):
    name = re.split(r"[/\\]", tok)[-1].lower()
    name = re.sub(r"\.(exe|cmd|bat|ps1)$", "", name)
    if re.fullmatch(r"(?:python|pypy)[\w.-]*", name):
        return "python"
    return "node" if name == "nodejs" else name


# ---------- command analysis ----------

BASELINE_REF = "refs/remotes/origin/main"
NO_REPLACE = "--no-replace-objects"  # git show/diff would otherwise follow `git replace` objects
# reflog subjects git itself writes when the remote-tracking ref really came from the remote
# Orca가 작업 폴더를 만들 때 남기는 `fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main: …`도 같은
# fetch다 — 콜론이 든 인수는 main → origin/main refspec 하나만 받는다(2026-12-07 Windows T109: 이 기록을 못 믿어 빌드 막힘)
# refspec 형태는 remote 이름이 origin일 때만 — 다른 remote에서 받아 origin/main에 쓴 기록은 믿지 않는다(PR #39 재검수)
TRUSTED_REFLOG = re.compile(r"^(?:(?:fetch|pull)(?: [^\s:/\\.~][^\s:]*)*: "
                            r"|fetch(?: -[^\s:]*)* origin \+?refs/heads/main:refs/remotes/origin/main: "
                            r"|clone: from (?:https|ssh|git)://|clone: from [\w.-]+@[\w.-]+:|update by push$)")


def _baseline(top):
    """The remote main commit to compare against — only when it can be trusted, else "" (= ask).

    Trusted = origin is a network remote, and the newest reflog entry of refs/remotes/origin/main was
    written by fetch/pull/clone/push and points at the current value (a hand-written ref file or
    `git update-ref` leaves no such entry). Replace objects are ignored for every baseline read."""
    return _cached(("baseline", str(top)), lambda: _trusted_baseline(top))


def _trusted_baseline(top):
    common = _git_dirs(top)[1]
    url = _git(top, "ls-remote", "--get-url", "origin")  # after url.*.insteadOf rewriting
    base = _ref_value(common) if common else ""
    if not base or not re.match(r"^(?:https|ssh|git)://|^[\w.-]+@[\w.-]+:", url):
        return ""
    sha, subject = _newest_reflog(top, common)
    return base if sha == base and TRUSTED_REFLOG.match(subject) else ""


def _ref_value(common):
    """refs/remotes/origin/main read the way git reads it (loose file first, then packed-refs); "" when unsure."""
    try:
        if (common / "reftable").exists():
            return ""  # another ref store: not read here → no baseline → ask
        loose = common / BASELINE_REF
        if loose.is_file():
            value = loose.read_text(encoding="utf-8").strip()
        else:
            packed = (common / "packed-refs").read_text(encoding="utf-8") if (common / "packed-refs").is_file() else ""
            value = next((line.split(" ", 1)[0] for line in packed.splitlines() if line.endswith(" " + BASELINE_REF)), "")
    except (OSError, UnicodeError):
        return ""
    return value if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value) else ""


def _newest_reflog(top, common):
    """(new value, subject) of the newest reflog entry of the baseline ref — the file git log -g reads."""
    try:
        lines = (common / "logs" / BASELINE_REF).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return "", ""
    line = next((x for x in reversed(lines) if x.strip()), "")
    head, _, subject = line.partition("\t")
    parts = head.split(" ")
    return (parts[1] if len(parts) > 1 else ""), subject


def _cat_blobs(top, specs):
    """git cat-file --batch → {spec: (object id, type, bytes) or None when missing}; None if git could not answer."""
    if any("\n" in s for s in specs):
        return None
    r = _run(top, (NO_REPLACE, "cat-file", "--batch"), "".join(s + "\n" for s in specs).encode("utf-8"))
    if r is None or r.returncode:
        return None
    data, pos, out = r.stdout, 0, {}
    for spec in specs:
        nl = data.find(b"\n", pos)
        if nl < 0:
            return None
        parts = data[pos:nl].rsplit(b" ", 2)
        pos = nl + 1
        if len(parts) == 3 and parts[2].isdigit() and parts[1] in (b"blob", b"tree", b"commit", b"tag"):
            size = int(parts[2])
            out[spec] = (parts[0].decode(), parts[1].decode(), data[pos:pos + size])
            pos += size + 1
        else:
            out[spec] = None
    return out


def _clean_paths(top, rels, flags=None):
    """Every path equals the trusted remote main: tracked without index flags (H), index blob = baseline blob, and the
    bytes on disk = baseline bytes (CRLF-insensitive). A path absent from the baseline, the index and the disk is fine.
    Two git processes for any number of paths (ls-files -v, cat-file --batch)."""
    base = _baseline(top)
    rels = sorted(set(rels))
    if not base or any(not r or r.startswith("..") for r in rels):
        return False
    if not rels:
        return True
    if flags is None:
        listed = _run(top, ("ls-files", "-v", "-z", "--", *(":(literal)" + r for r in rels)))
        if listed is None or listed.returncode:
            return False
        flags = {e[2:]: e[0] for e in listed.stdout.decode("utf-8", "replace").split("\0") if len(e) > 2}
    blobs = _cat_blobs(top, [f"{base}:{r}" for r in rels] + [f":{r}" for r in rels])
    if blobs is None:
        return False
    try:
        for r in rels:
            local, b, i = Path(top) / r, blobs[f"{base}:{r}"], blobs[f":{r}"]
            if b is None and i is None and r not in flags and not os.path.lexists(local):
                continue
            if not (b and i and b[1] == "blob" and b[0] == i[0] and flags.get(r) == "H" and local.is_file()
                    and not local.is_symlink()):
                return False
            if b[2].replace(b"\r\n", b"\n") != local.read_bytes().replace(b"\r\n", b"\n"):
                return False
    except OSError:
        return False
    return True


def _clean_script(path, cwd, suffix):
    """A script file that equals the trusted remote main (index, flags and bytes)."""
    top = _repo_top(cwd)
    p = _abs(path, cwd)
    if not top or not _under(p, top) or suffix is not None and p.suffix != suffix or not p.is_file() or p.is_symlink():
        return False
    return _clean_paths(top, [_rel(p, top)])


NPM_INPUTS = ("package.json", "package-lock.json", "npm-shrinkwrap.json", ".npmrc")


def _clean_build_inputs(cwd, family):
    top = _repo_top(cwd)
    if not top or not _baseline(top):
        return False
    return _cached(("inputs", top, str(cwd), family), lambda: _inputs_clean(top, cwd, family))


def _inputs_clean(top, cwd, family):
    if family == "npm":  # npm reads the package files of cwd and the folders above it; workspaces read every package
        rels, folder, workspaces = [], Path(os.path.realpath(str(cwd))), False
        for d in (folder, *folder.parents):
            rels += [_rel(d / name, top) for name in NPM_INPUTS]
            try:
                workspaces = workspaces or "workspaces" in json.loads((d / "package.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                pass
            if _norm(d) == _norm(top):
                break
        if not workspaces:
            return any((Path(top) / r).is_file() for r in rels if r.endswith("package.json")) and _clean_paths(top, rels)
    base = _baseline(top)
    paths = set()
    # tracked + untracked, and ignored entries with ignored folders collapsed (no walk through node_modules)
    for args in (("ls-files", "--cached", "--others", "--exclude-standard", "-z"),
                 ("ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z"),
                 (NO_REPLACE, "ls-tree", "-r", "--name-only", "-z", base)):
        result = _run(top, args)
        if result is None or result.returncode:
            return False
        paths.update(result.stdout.decode("utf-8", "replace").split("\0"))
    pattern = (r"(^|/)(package\.json|package-lock\.json|npm-shrinkwrap\.json|\.npmrc)$" if family == "npm" else
               r"(^|/)(gradlew(?:\.bat)?|build\.gradle(?:\.kts)?|settings\.gradle(?:\.kts)?|gradle\.properties)$|(^|/)(gradle/wrapper|init\.d|buildSrc|build-logic)(/|$)")
    generated = {"node_modules", ".git", ".gradle", ".venv", "venv", "build", "dist", "coverage"}
    inputs = [p for p in paths if p and not generated.intersection(p.rstrip("/").split("/")[:-1]) and re.search(pattern, p)]
    # an ignored folder (listed collapsed, "dir/") that matches is not a clean input
    return bool(inputs) and not any(p.endswith("/") for p in inputs) and _clean_paths(top, inputs)


def _shadowed(cwd, module):
    """python -m <module> without -I imports from cwd first: a module of that name there replaces the real one."""
    d = Path(cwd)
    return (d / module).exists() or any(d.glob(module + ".py*")) or any(d.glob(module + ".*.pyd")) or any(d.glob(module + ".*.so"))


def _build_allowed(toks, cwd):
    """Narrow invocation grammar; never overrides forbidden/gated findings."""
    if not toks or not _repo_top(cwd):
        return False
    excluded = {"node_modules", ".git", ".gradle", ".venv", "venv", "build", "dist", "coverage"}
    if excluded.intersection(Path(os.path.relpath(cwd, _top(cwd))).parts):
        return False
    word, args = _word(toks[0]), toks[1:]
    if word == "gradlew":
        if not _clean_build_inputs(cwd, "gradle") or not _clean_script(toks[0], cwd, None):
            return False
        if not _under(_abs(toks[0], cwd), _top(cwd)):
            return False
        tasks, i = [], 0
        while i < len(args):
            a = args[i]
            if a in ("--rerun", "--rerun-tasks", "--no-daemon", "--console=plain", "--console=rich", "--console=auto",
                     "--stacktrace", "--info", "-i", "--quiet", "-q", "--offline") or a.startswith("--warning-mode="):
                pass
            elif a == "--tests" and i + 1 < len(args) and args[i + 1] and not args[i + 1].startswith("-"):
                i += 1
            elif a == "-p" and i + 1 < len(args):
                i += 1
                if not _under(_abs(args[i], cwd), _top(cwd)) or excluded.intersection(Path(args[i]).parts):
                    return False
            # 안드로이드 출시·디버그 빌드: 서명은 레포 밖 키와 gitignore된 keystore.properties로 Gradle이 한다 —
            # 업로드(publish*)·서명 값 인수(-P·-D)·init 스크립트는 아래 else로 계속 확인
            elif a in ("test", "build", "check", "compileJava", "compileTestJava", "classes", "testClasses", "assemble",
                       "bundleRelease", "assembleRelease", "bundleDebug", "assembleDebug"):
                tasks.append(a)
            else:
                return False
            i += 1
        return bool(tasks)
    if word == "npm":
        if not _clean_build_inputs(cwd, "npm"):
            return False
        if args in (["ci"], ["install"], ["i"]):  # lockfile install from unchanged package files
            return True
        name = "test" if args[:1] == ["test"] else args[1] if args[:1] in (["run"], ["run-script"]) and len(args) == 2 else None
        if name not in ("test", "build", "lint"):
            return False
        if args[:1] == ["test"] and len(args) > 1 and args[1] != "--":
            return False
        package = _abs("package.json", cwd)
        if not _under(package, _top(cwd)):
            return False
        try:
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts", {})
            return isinstance(scripts, dict) and isinstance(scripts.get(name), str)
        except (OSError, ValueError, AttributeError):
            return False
    if word == "npx":
        return args == ["vitest", "run"] and _clean_build_inputs(cwd, "npm")
    if word in ("python", "python3", "py"):
        isolated = args[:1] == ["-I"]  # -I: cwd is not on sys.path, so a planted unittest.py can't stand in
        if args[isolated:isolated + 2] == ["-m", "unittest"]:
            return _unittest_args(args[isolated + 2:], cwd) and (isolated or not _shadowed(cwd, "unittest"))
        return bool(args and _clean_siblings(args[0], cwd))
    if word in POSIX_SHELLS:
        return bool(args and _clean_script(args[0], cwd, ".sh"))
    return False


TEST_FILTER = re.compile(r"[\w.*-]+")  # --tests 뒤 테스트 이름 패턴(com.x.YTest, *Foo*)


def _registered_test(toks, cwd, root):
    """프로젝트에 등록된 test_cmd(예: ./gradlew test) 뒤에 --tests <패턴>·-i/--info·--no-daemon만 붙은 gradlew 실행
    → 등록된 명령 토큰, 아니면 None. 같은 명령으로 보므로 테스트 이름 속 단어(push·merge…)를 위험 신호로 읽지 않는다."""
    if not toks or _word(toks[0]) != "gradlew":
        return None
    top = _repo_top(cwd)
    slug, proot = _find_project(cwd, root)
    if not top or not slug or not _under(_abs(toks[0], cwd), top):
        return None
    try:
        cmd = _cached(("project", slug, str(proot)), lambda: S.load(slug, proot)).get("test_cmd")
    except Exception:  # 읽지 못하면 등록 명령이 없는 것과 같다(예전 판정)
        return None
    if not isinstance(cmd, str) or re.search(r"[;&|<>`$()\n\r]", cmd):
        return None
    base = tokens(cmd)
    if not base or _word(base[0]) != "gradlew" or toks[1:len(base)] != base[1:]:
        return None
    rest, i = toks[len(base):], 0
    while i < len(rest):
        if rest[i] in ("-i", "--info", "--no-daemon"):
            i += 1
        elif rest[i] == "--tests" and i + 1 < len(rest) and TEST_FILTER.fullmatch(rest[i + 1]) and not rest[i + 1].startswith("-"):
            i += 2
        else:
            return None
    return [toks[0], *base[1:]]


def _unittest_args(args, cwd):
    """python -m unittest [discover] with options and dotted names only; folders must be inside this work tree."""
    top, i = _top(cwd), 0
    while i < len(args):
        a = args[i]
        if a in ("-s", "-t", "--start-directory", "--top-level-directory"):
            if i + 1 >= len(args) or not _under(_abs(args[i + 1], cwd), top):
                return False
            i += 1
        elif a in ("-p", "--pattern", "-k"):
            if i + 1 >= len(args) or SUBST in args[i + 1]:
                return False
            i += 1
        elif a not in ("discover", "-v", "-q", "-b", "-c", "-f", "--verbose", "--quiet", "--buffer", "--catch",
                       "--failfast", "--locals") and not re.fullmatch(r"[A-Za-z_]\w*(?:\.\w+)*", a):
            return False
        i += 1
    return True


def _clean_siblings(path, cwd):
    """The .py script and everything importable next to it (python puts the script's folder first on sys.path):
    no untracked or ignored .py there, and every tracked one equals the trusted remote main."""
    top, p = _repo_top(cwd), _abs(path, cwd)
    if not top or not _under(p, top) or p.suffix != ".py" or not p.is_file() or p.is_symlink():
        return False
    folder = _rel(p.parent, top)
    spec = (folder + "/*.py") if folder != "." else "*.py"
    if _git(top, "ls-files", "--others", "-z", "--", spec):  # ignored files count too
        return False
    listed = _git(top, "ls-files", "-v", "-z", "--", spec)
    flags = {e[2:]: e[0] for e in listed.split("\0") if len(e) > 2}
    return _rel(p, top) in flags and _clean_paths(top, flags, flags)


# 인터프리터가 import·require·load로 함께 읽을 수 있는 같은 언어 소스 확장자
LANG_SOURCES = {
    "python": (".py", ".pyw", ".pth", ".pyc", ".so"), "py": (".py", ".pyw", ".pth", ".pyc", ".so"),
    "python3": (".py", ".pyw", ".pth", ".pyc", ".so"),
    "node": (".js", ".mjs", ".cjs", ".json", ".node", ".ts", ".mts", ".cts"), "deno": (".js", ".mjs", ".ts", ".tsx", ".json"),
    "bun": (".js", ".mjs", ".cjs", ".ts", ".tsx", ".json"), "ruby": (".rb",), "perl": (".pl", ".pm"),
    "php": (".php", ".inc"), "php-cgi": (".php", ".inc"), "lua": (".lua",), "luajit": (".lua",),
    "pwsh": (".ps1", ".psm1", ".psd1"), "powershell": (".ps1", ".psm1", ".psd1"), "tclsh": (".tcl",), "wish": (".tcl",),
    "rscript": (".r", ".R"), "r": (".r", ".R"), "julia": (".jl",), "groovy": (".groovy",),
    "osascript": (".applescript", ".scpt", ".js"), "jrunscript": (".js",),
    "awk": (".awk",), "gawk": (".awk",), "mawk": (".awk",), "nawk": (".awk",),
    # 셸(busybox sh tools/x.sh 등 래퍼 경로): source·. 로 함께 읽을 수 있는 셸 소스
    "sh": (".sh", ".bash", ".zsh"), "bash": (".sh", ".bash"), "zsh": (".sh", ".zsh"), "dash": (".sh",),
}


def _lang_tree_clean(word, cwd):
    """같은 레포에 그 언어 소스가 하나라도 수정·추가·추적 안 됨 상태면 False — 원격 main과 같은 스크립트도
    바뀐 형제 모듈을 import할 수 있으므로 자동 허용(clean_script)의 조건으로 쓴다."""
    top = _repo_top(cwd)
    exts = LANG_SOURCES.get(word)
    if not top or not exts:
        return False
    r = _run(top, ("status", "--porcelain", "-z", "--untracked-files=all", "--ignored=no"))
    if r is None or r.returncode != 0:
        return False
    entries = [e[3:] for e in r.stdout.decode("utf-8", "replace").split("\0") if len(e) > 3]
    return not any(e.lower().endswith(tuple(x.lower() for x in exts)) for e in entries)


def _sibling_blockers(path, cwd):
    """Why _clean_siblings said no, for the message only (runs after the decision): the .py files next to the script
    that are new, untracked or differ from the trusted remote main — or None when the script itself is not clean."""
    top, p = _repo_top(cwd), _abs(path, cwd)
    if not top or not _clean_script(path, cwd, ".py"):
        return None
    folder = _rel(p.parent, top)
    spec = (folder + "/*.py") if folder != "." else "*.py"
    names = [n for n in _git(top, "ls-files", "--others", "-z", "--", spec).split("\0") if n]
    listed = _git(top, "ls-files", "-v", "-z", "--", spec)
    flags = {e[2:]: e[0] for e in listed.split("\0") if len(e) > 2}
    names += [r for r in sorted(flags) if r != _rel(p, top) and not _clean_paths(top, [r], flags)]
    return names


def _python_write_paths(body):
    """Resolve literal/variable Path and open targets, not file content strings."""
    tree = ast.parse(body)
    values, paths, path_names = {}, [], set()

    def name(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return name(node.value) + "." + node.attr
        return ""

    def value(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return values.get(node.id)
        if isinstance(node, ast.Call) and node.args and name(node.func) in ("Path", "pathlib.Path", "str"):
            return value(node.args[0])
        if isinstance(node, ast.BinOp):
            left, right = value(node.left), value(node.right)
            if left is not None and right is not None:
                if isinstance(node.op, ast.Div):
                    return str(Path(left) / right)
                if isinstance(node.op, ast.Add):
                    return left + right
        return None

    def is_path(node):
        return (isinstance(node, ast.Call) and name(node.func) in ("Path", "pathlib.Path") or
                isinstance(node, ast.Name) and node.id in path_names or
                isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and is_path(node.left))

    def walk(node):
        yield node
        for child in ast.iter_child_nodes(node):
            yield from walk(child)

    for node in walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = value(node.value)
                    if is_path(node.value):
                        path_names.add(target.id)
                    else:
                        path_names.discard(target.id)
        if not isinstance(node, ast.Call):
            continue
        call = name(node.func)
        if call in ("open", "io.open", "builtins.open", "codecs.open") or isinstance(node.func, ast.Attribute) and node.func.attr == "open":
            builtin = call in ("open", "io.open", "builtins.open", "codecs.open")
            mode_index = 1 if builtin else 0
            mode = node.args[mode_index] if len(node.args) > mode_index else ast.Constant("r")
            mode = next((k.value for k in node.keywords if k.arg == "mode"), mode)
            m = value(mode)
            if m is None or any(c in m for c in "wax+"):
                target = (node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "file"), None)) if builtin else node.func.value
                paths.append(value(target))
        elif isinstance(node.func, ast.Attribute) and node.func.attr in ("write_text", "write_bytes", "unlink", "rename", "replace"):
            # str.replace edits content; Path.replace moves a file.
            if node.func.attr == "replace" and not is_path(node.func.value):
                continue
            paths.append(value(node.func.value))
            if node.func.attr in ("rename", "replace") and node.args:
                paths.append(value(node.args[0]))
    return paths


def _check_script(body, seg, cwd, root, python=False):
    """Inline python -c / node -e / heredoc bodies."""
    out = []
    touches_am = re.search(r"\bfrom\s+am\b|\bimport\s+am\b|\bam\.(state|guard|cli)\b", body)
    if python:
        try:
            touches_am = (touches_am and re.search(r"\b(importlib|__import__|runpy|exec|eval)\b", body)) or any(
                isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "am" or
                isinstance(n, ast.Import) and any(a.name.split(".")[0] == "am" for a in n.names)
                for n in ast.walk(ast.parse(body)))
        except (SyntaxError, ValueError):
            pass  # keep the textual safety net even when parsing fails
    # writes: open(..., 'w'/'a'/'x'/'+' mode) — the mode argument, not a file name starting with w; json.dump( not json.dumps(
    writes = re.search(r"write_text|write_bytes|open\s*\([^)]*,\s*(mode\s*=\s*)?['\"][rbt]*[wax+]|writeFile|appendFile|json\.dump\s*\("
                       r"|unlink|rename|\.replace\s*\(\s*[^)]*[/\\]|rmtree|copyfile|\.save\s*\(", body)
    if touches_am and (writes or re.search(r"approve\s*\(|\.save\s*\(|save_local|approvals|add_request", body)):
        out.append(_finding("forbidden", seg, reason="스크립트로 승인·상태를 직접 조작(위조 위험)"))
    if python:
        try:
            tree = ast.parse(body)
            # This is deliberately not a Python evaluator. Flow-dependent paths and
            # calls outside this small grammar cannot establish a safe write target.
            safe_calls = {"open", "print", "str", "set", "Path", "pathlib.Path", "io.open",
                          "builtins.open", "codecs.open", "json.dumps", "json.loads", "re.sub"}
            safe_methods = {"write_text", "write_bytes", "read_text", "read_bytes", "write", "read", "replace", "open", "unlink", "rename"}
            for node in ast.walk(tree):
                if isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.Delete, ast.Match, ast.ClassDef,
                                     ast.Global, ast.Nonlocal, ast.For, ast.AsyncFor, ast.While, ast.If, ast.Try,
                                     ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.With,
                                     ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.NamedExpr)):
                    out.append(_finding("opaque", seg, reason="Python 제어 흐름의 쓰기 경로를 확정할 수 없음"))
                    break
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
                    if any(a.asname for a in node.names) or any(n not in {"pathlib", "io", "builtins", "codecs", "json", "re"} for n in names):
                        out.append(_finding("opaque", seg, reason="Python import의 부작용·별칭을 확정할 수 없음"))
                if isinstance(node, ast.Assign) and any(not isinstance(t, ast.Name) or t.id in safe_calls for t in node.targets):
                    out.append(_finding("opaque", seg, reason="Python 대입의 부작용을 확정할 수 없음"))
                if isinstance(node, ast.Call):
                    call = ast.unparse(node.func)
                    if call.startswith(("os.", "shutil.")) or call not in safe_calls and not (isinstance(node.func, ast.Attribute) and node.func.attr in safe_methods):
                        out.append(_finding("opaque", seg, confirm=True, reason="Python 호출의 부작용을 확정할 수 없음"))
            # Preserve the old safety net whenever the AST grammar is insufficient.
            if any(f["kind"] == "opaque" for f in out) and re.search(r"project\.json|local\.json|guard\.json|\.am[/\\]", body):
                if writes or re.search(r"\b(shutil|os|pathlib)\b|\bopen\b", body):
                    out.append(_finding("forbidden", seg, reason="불명확한 Python 쓰기에서 상태 파일 경로 발견"))
            for path in _python_write_paths(body):
                if path is None:
                    out.append(_finding("opaque", seg, reason="스크립트 쓰기 대상 경로를 확인할 수 없음"))
                else:
                    out += classify_file("Write", path, cwd, root, via=seg)
        except (SyntaxError, ValueError):
            out.append(_finding("opaque", seg, reason="Python 본문을 해석할 수 없음"))
    elif writes:  # other languages retain conservative literal-path checks
        # string literals (same quote on both ends) that look like a path — absolute or relative (../other)
        for _q, lit in re.findall(r"(['\"])((?:(?!\1)[^\s()\[\]{}*?^$|<>;,])*[/\\](?:(?!\1)[^\s()\[\]{}*?^$|<>;,])*)\1", body):
            if re.search(r"[\w.]", lit):
                out += classify_file("Write", lit, cwd, root, via=seg)
    if re.search(r"print\s*\(\s*(dict\s*\()?\s*os\.environ\s*\)|console\.log\s*\(\s*process\.env\s*\)|os\.environ\.items\s*\(\)|JSON\.stringify\s*\(\s*process\.env", body):
        out.append(_finding("forbidden", seg, reason="인증정보 노출(환경 변수 전체 출력)"))
    elif re.search(r"(print|pprint|console\.(log|error|info)|sys\.std(out|err)\.write|logging\.\w+|process\.std(out|err)\.write)\s*\([^;]*"
                   r"(os\.environ|getenv|process\.env)", body):
        out.append(_finding("forbidden", seg, reason="인증정보 노출(환경 변수 값을 출력)"))
    if re.search(r"\bimportlib\b|\b__import__\b|\brunpy\b|\bsubprocess\b|os\.system|os\.popen|os\.exec|child_process|\bexecSync\b|\bspawn\w*\s*\(|\bexec\s*\(|\beval\s*\("
                 r"|\bsystem\s*[\(\s'\"]|%x\{|`|\bIO\.popen|\bopen3\b|\bqx\s*[\(\{/]|\bDeno\.(run|Command)|\bBun\.spawn", body):
        out.append(_finding("opaque", seg, confirm=True, reason="스크립트 안에서 다른 명령·코드를 실행"))
    return out


# PowerShell 쓰기 cmdlet과 기본 별칭 → cmdlet (cp·mv·rm 등은 POSIX 명령과 이름이 같아 둘 다로 본다)
PS_WRITE_CMDLETS = {
    "new-item": "new-item", "ni": "new-item",
    "set-content": "set-content", "sc": "set-content",
    "add-content": "add-content", "ac": "add-content",
    "out-file": "out-file",
    "copy-item": "copy-item", "copy": "copy-item", "cpi": "copy-item", "cp": "copy-item",
    "move-item": "move-item", "move": "move-item", "mi": "move-item", "mv": "move-item",
    "remove-item": "remove-item", "ri": "remove-item", "del": "remove-item", "erase": "remove-item",
    "rm": "remove-item", "rd": "remove-item", "rmdir": "remove-item",
    "rename-item": "rename-item", "rni": "rename-item", "ren": "rename-item",
    "clear-content": "clear-content", "clc": "clear-content",
}
# 경로를 받는 매개변수(-Value는 New-Item 링크의 -Target 별칭), 값을 받는 그 밖의 매개변수(값을 경로로 오해하지 않게)
PS_PATH_PARAMS = {"-path", "-literalpath", "-lp", "-pspath", "-filepath", "-destination", "-target", "-value", "-newname"}
PS_VALUE_PARAMS = {"-itemtype", "-type", "-encoding", "-name", "-filter", "-include", "-exclude", "-credential",
                   "-width", "-delimiter", "-stream"}


def _ps_args(args):
    """PowerShell 인수 → ({매개변수: [값]}, [위치 인수]). -Name value와 -Name:value를 모두 읽는다."""
    named, positional, i = {}, [], 0
    while i < len(args):
        a = args[i]
        if a.startswith("-") and len(a) > 1 and not a[1:2].isdigit():
            name, sep, val = a.partition(":")
            name = name.lower()
            if sep:
                named.setdefault(name, []).append(val)
            elif name in PS_PATH_PARAMS | PS_VALUE_PARAMS and i + 1 < len(args):
                named.setdefault(name, []).append(args[i + 1])
                i += 1
        else:
            positional.append(a)
        i += 1
    return named, positional


def _ps_changed_paths(word, args):
    """PowerShell 쓰기 cmdlet(별칭 포함)이 바꾸는 경로: 쓰기·삭제·이동 대상과 New-Item 링크의 원본(-Target/-Value).
    Set-Content·Add-Content·Out-File·New-Item(링크 아님)의 -Value·내용 위치 인수는 쓸 내용이라 경로로 보지 않는다.
    Copy-Item의 원본은 읽기라 빼고 대상(-Destination·두 번째 위치 인수)만."""
    cmdlet = PS_WRITE_CMDLETS.get(word)
    if not cmdlet:
        return []
    named, positional = _ps_args(args)
    paths = [v for k in ("-path", "-literalpath", "-lp", "-pspath", "-filepath") for v in named.get(k, [])]
    if cmdlet == "copy-item":
        return named.get("-destination", []) + positional[1:]
    if cmdlet in ("set-content", "add-content", "out-file", "clear-content", "new-item"):
        # 경로는 -Path류, 없으면 첫 위치 인수뿐 — -Value와 나머지 위치 인수는 쓸 내용(Out-File은 -Encoding)
        paths = paths or positional[:1]
        types = [t.strip("'\"").lower() for k in ("-itemtype", "-type") for v in named.get(k, []) for t in v.split(",")]
        if cmdlet == "new-item" and any(t not in ("file", "directory") for t in types):
            # 링크 만들기(SymbolicLink·HardLink·Junction, 확정할 수 없는 값 포함): -Target/-Value가 링크 원본
            paths += named.get("-target", []) + named.get("-value", [])
        return paths
    paths += named.get("-destination", []) + positional
    if cmdlet == "rename-item":
        paths += named.get("-newname", [])
    return paths


def _write_targets(word, args, seg):
    """Paths a shell command writes to (redirections only outside quotes)."""
    redirect = r"(?<![&<>])\d*>>?(?!&)\s*"  # >, >>, 2>, 1>> … but not 2>&1
    uq = unquoted(seg)
    targets = [m.group(1) for m in re.finditer(redirect + r"(\S+)", uq)]
    # unquoted() blanks quoted targets; recover them from the original text at the same position
    for m in re.finditer(redirect + r"[\"']([^\"']+)[\"']", seg):
        if ">" in uq[m.start():m.start() + 4]:
            targets.append(m.group(1))
    plain = [a for a in args if not a.startswith("-")]
    cmdlet = PS_WRITE_CMDLETS.get(word)
    if cmdlet in ("set-content", "add-content", "out-file", "new-item", "clear-content"):
        # PowerShell: -Path/-LiteralPath/-FilePath(-Name:값 형태 포함), 없으면 첫 위치 인수
        named, positional = _ps_args(args)
        given = [v for k in ("-path", "-literalpath", "-lp", "-pspath", "-filepath") for v in named.get(k, [])]
        targets += given or positional[:1]
    elif cmdlet in ("copy-item", "move-item") and any(a.lower().startswith("-destination") for a in args):
        targets += _ps_args(args)[0].get("-destination", [])
    elif word in ("cp", "mv", "copy-item", "move-item", "copy", "move", "install", "rsync", "robocopy", "xcopy", "cpi", "mi",
                  "ln", "link") and plain:  # ln·link: 마지막 인수가 새로 만드는 링크
        targets.append(plain[-1])
        for i, a in enumerate(args):  # cp -t DIR src…, --target-directory=DIR
            if a in ("-t", "--target-directory") and i + 1 < len(args):
                targets.append(args[i + 1])
            elif a.startswith("--target-directory="):
                targets.append(a.split("=", 1)[1])
    elif word in ("tee", "mkdir", "md", "touch", "truncate", "rename-item", "rni", "ren", "rename", "chmod", "clear-content", "clc"):
        targets += plain
    elif word == "sed" and any(a.startswith("-i") or a.startswith("--in-place") for a in args) and plain:
        targets += plain if any(a in ("-e", "-f") or a.startswith(("--expression", "--file")) for a in args) else plain[1:]
    elif word in ("sort", "uniq", "tree"):
        targets += _output_operands(word, args)
    elif word == "dd":  # dd of=FILE (대소문자 구분 없이 of=)
        targets += [a.split("=", 1)[1] for a in args if a.lower().startswith("of=")]
    return [restore(t) for t in targets if t and t != "/dev/null" and t.lower() != "nul" and not t.startswith("&")]


def _output_operands(word, args):
    """Files that sort -o/--output (also -noFILE, --out=FILE), uniq's operands after the input and tree -o write. An option
    that cannot be read here becomes an unknown target ("$") → ask."""
    targets, pos, i = [], [], 0
    while i < len(args):
        a, nxt = args[i], (args[i + 1] if i + 1 < len(args) else None)
        i += 1
        if a == "--":
            pos += args[i:]
            break
        if word == "sort" and a.startswith("--"):
            name, eq, val = a.partition("=")
            if len(name) >= 3 and "--output".startswith(name):
                if not eq:
                    val, i = nxt, i + 1
                targets.append(val or "$")
            elif len(name) >= 4 and "--compress-program".startswith(name):
                targets.append("$")  # runs a program
        elif word == "sort" and len(a) > 1 and a[0] == "-":
            for j, c in enumerate(a[1:], 1):
                if c in "kotTS":  # takes a value: attached or the next argument
                    val = a[j + 1:]
                    if not val:
                        val, i = nxt, i + 1
                    if c == "o":
                        targets.append(val or "$")
                    break
                if c not in "bdfgiMhnRrsVcCmuz":
                    targets.append("$")
                    break
        elif word == "uniq" and a in ("-f", "-s", "-w"):
            i += 1  # skip its number
        elif word == "tree" and len(a) > 1 and a[0] == "-" and not a.startswith("--"):
            if a == "-o":
                targets.append(nxt or "$")
                i += 1
            elif "o" in a or "R" in a:  # -R writes 00Tree.html into every folder
                targets.append("$")
        elif not a.startswith("-") or a == "-":
            pos.append(a)
    if word == "uniq":
        targets += pos[1:]  # OUTPUT is the second operand; --skip-fields 1 (value apart) shifts it, so every later one
    return [t for t in targets if t != "-"]


def _short_flag(args, letter):
    """-f, -fu, -uf … (a single-dash cluster containing the letter)."""
    return any(re.fullmatch(r"-[a-zA-Z]+", a) and letter in a[1:] for a in args)


def _push(args, seg, where):
    out = []
    force = _short_flag(args, "f") or any(a == "--force" or a.startswith("--force-with-lease") or a == "--force-if-includes" for a in args)
    delete = "--delete" in args or _short_flag(args, "d")
    remote, pos, i = None, [], 0
    while i < len(args):
        a = args[i]
        if a in ("--repo", "-o", "--push-option", "--receive-pack", "--exec") and i + 1 < len(args):
            if a == "--repo":
                remote = args[i + 1]
            i += 2
            continue
        if a.startswith("--repo="):
            remote = a.split("=", 1)[1]
        elif not a.startswith("-"):
            pos.append(a)
        i += 1
    if remote is None and pos:
        remote, pos = pos[0], pos[1:]
    url = (remote if re.search(r"://|@|\.git$|^[./\\]", remote) else _git(where, "remote", "get-url", remote)) if remote \
        else _git(where, "remote", "get-url", "origin")
    m = re.search(r"github\.com[:/]+([^/\s]+/[^/\s]+?)(?:\.git)?/?$", url or "")
    target_repo = m.group(1) if m else (url or None)
    current = lambda: _git(where, "branch", "--show-current") or None  # noqa: E731
    refs = []  # (destination branch or None=unknown/all, force, deletes it)
    tags_only = "--tags" in args and not any(a in ("--all", "--mirror", "--branches") for a in args) and not pos
    if any(a in ("--all", "--mirror", "--tags", "--branches") for a in args) or any(SUBST in a for a in pos):
        refs = [(None, force, False)]
    elif pos:
        for spec in pos:
            body = spec.lstrip("+")
            src, colon, dst = body.rpartition(":")
            if not colon:
                src, dst = body, body
            if dst.upper() == "HEAD":
                dst = current()
            refs.append((dst, force or spec.startswith("+"), colon == ":" and src == ""))
    else:
        refs = [(current(), force, False)]
    for dst, f, del_one in refs:
        # main을 가리키는 모든 표기(main, heads/main, refs/heads/main)를 같은 대상으로 본다(T20 11)
        short = re.sub(r"^(refs/)?heads/", "", dst or "")
        if f and (short in MAIN or dst is None):
            out.append(_finding("forbidden", seg, reason="main 강제 push(또는 대상이 불분명한 강제 push)"))
        elif delete or del_one:
            out.append(_gated("destructive_delete", seg, ref=short or None, where=where, repo=target_repo))
        elif short in MAIN or dst is None and not tags_only:
            # main을 바꾸는 push(`x:main`, `refs/heads/main`, main에서 그냥 push, --all 등 대상 불분명)는 main 병합 —
            # 위험 판정·판정 head 고정을 확인할 수 없으므로 PR 없이(항상 사람)
            out.append(_gated("merge_main", seg, where=where, repo=target_repo))
        else:
            out.append(_gated("push", seg, ref=short or None, where=where, repo=target_repo))
    return out


SHA_RE = re.compile(r"[0-9a-f]{40}")


def _api_fields(args, name):
    """gh api 본문 필드 name의 값들(-f/-F/--field/--raw-field name=…, 붙여 쓴 -fname=…)."""
    found, i = [], 0
    while i < len(args):
        a, val = args[i], None
        if a in ("-f", "-F", "--field", "--raw-field") and i + 1 < len(args):
            val, i = args[i + 1], i + 1
        elif a.startswith(("--field=", "--raw-field=")):
            val = a.split("=", 1)[1]
        elif a.startswith(("-f", "-F")) and len(a) > 2:
            val = a[2:]
        if val is not None and val.partition("=")[0] == name:
            found.append(val.partition("=")[2])
        i += 1
    return found


def _api_merge_sha(args):
    """gh api … pulls/<n>/merge의 본문 sha(-f/-F/--field/--raw-field sha=…). 하나로 정해지지 않으면 None
    (--input 본문 파일·sha 여러 개·형식이 다르면 확인할 수 없음 → 사람)."""
    if any(a == "--input" or a.startswith("--input=") for a in args):
        return None
    found = [v.lower() for v in _api_fields(args, "sha")]
    return found[0] if len(found) == 1 and SHA_RE.fullmatch(found[0]) else None


def _api_branch_is_main(args):
    """contents·merge-upstream API의 대상 브랜치가 main인가 — branch 필드가 없으면 기본 브랜치(main), 본문을 다 볼 수
    없거나 값이 여럿·치환이면 모른다 → main으로 본다(사람)."""
    if _api_body_unknown(args):
        return True
    vals = _api_fields(args, "branch")
    if len(vals) != 1:
        return True
    v = re.sub(r"^(refs/)?heads/", "", vals[0])
    return v in MAIN or not re.fullmatch(r"[\w./-]+", v)


def _api_body_unknown(args):
    """gh api 본문을 명령줄에서 다 볼 수 없는가 — --input 파일, -F name=@파일."""
    for i, a in enumerate(args):
        if a == "--input" or a.startswith("--input="):
            return True
        val = args[i + 1] if a in ("-F", "--field") and i + 1 < len(args) else \
            a.split("=", 1)[1] if a.startswith("--field=") else a[2:] if a.startswith("-F") and len(a) > 2 else None
        if val is not None and val.partition("=")[2].startswith("@"):
            return True
    return False


def _has_comment(seg):
    """셸 주석이 있는가 — 따옴표 밖에서 줄 처음이나 공백 바로 뒤에 오는 #부터 줄 끝까지는 셸이 실행하지 않는다."""
    q, prev = None, " "
    for ch in seg:
        if q:
            q = None if ch == q else q
        elif ch in "\"'":
            q = ch
        elif ch == "#" and prev.isspace():
            return True
        prev = ch
    return False


def _cut_comment(args, seg):
    """셸이 실제로 실행하는 인수만 — 주석이 있으면 #로 시작하는 첫 단어부터 버린다(따옴표를 푼 뒤라 따옴표 속 #도
    잘릴 수 있지만, 그러면 PR 번호·고정 커밋이 빠져 사람 확인 쪽으로 간다)."""
    if not _has_comment(seg):
        return args
    for i, a in enumerate(args):
        if a.startswith("#"):
            return args[:i]
    return args


# 자동 병합으로 인정하는 gh pr merge의 형태: 위치 인수 = PR 하나, --match-head-commit 40자리 하나, 그 밖은 이 옵션만.
# 이 밖의 모든 형태(--admin·--auto·짧은 옵션·알 수 없는 옵션·--hostname …)는 사람이 본다. -R/--repo는 전역 옵션으로 먼저 빠진다.
PR_MERGE_FLAGS = {"--squash", "--merge", "--rebase", "--delete-branch"}
PR_MERGE_WITH_VALUE = {"--subject", "--body", "--body-file"}
# gh pr merge에서 값을 받는 옵션(긴 이름·짧은 이름) — PR 번호를 뽑을 때 이 값들은 위치 인수가 아니다
PR_MERGE_VALUE_LONG = {"--match-head-commit", "--subject", "--body", "--body-file", "--author-email"}
PR_MERGE_VALUE_SHORT = {"-t", "-b", "-F", "-A"}


def _pr_merge_parse(args):
    """gh pr merge 뒤의 인수 → (위치 인수들, [(옵션 이름, 값 또는 None)]). 옵션 값(--subject 4)은 위치 인수가 아니다.
    PR 번호 판정(사람 승인 ref)과 자동 병합 형태 판정이 같은 함수를 쓴다(T20 12)."""
    pos, opts, i = [], [], 0
    while i < len(args):
        a = args[i]
        name, eq, val = a.partition("=")
        if a == "--":
            pos += args[i + 1:]
            break
        if name in PR_MERGE_VALUE_LONG:
            if not eq:
                val = args[i + 1] if i + 1 < len(args) else None
                i += 1
            opts.append((name, val))
        elif a in PR_MERGE_VALUE_SHORT:
            opts.append((a, args[i + 1] if i + 1 < len(args) else None))
            i += 1
        elif a[:2] in PR_MERGE_VALUE_SHORT and len(a) > 2:
            opts.append((a[:2], a[2:]))
        elif a.startswith("-") and len(a) > 1:
            opts.append((name, val if eq else None) if a.startswith("--") else (a, None))
        else:
            pos.append(a)
        i += 1
    return pos, opts


def _pr_merge_target(args):
    """gh pr merge의 대상 → (PR 번호 또는 None, 주소에 적힌 owner/repo 또는 None). 위치 인수가 정확히 하나일 때만."""
    pos, _opts = _pr_merge_parse(args)
    if len(pos) != 1:
        return None, None
    if re.fullmatch(r"#?\d+", pos[0]):
        return pos[0].lstrip("#"), None
    m = re.match(r"https?://[^/]+/([^/]+/[^/]+)/pull/(\d+)", pos[0])
    return (m.group(2), m.group(1)) if m else (None, None)


def _strict_pr_merge(rest, repo, hostname=None):
    """gh pr merge가 정확히 허용 형태일 때 → 고정한 커밋(소문자 40자리). 아니면 None(자동 병합 아님 → 사람)."""
    if hostname is not None or [a.lower() for a in rest[:2]] != ["pr", "merge"] or any(SUBST in a for a in rest):
        return None
    pos, opts = _pr_merge_parse(rest[2:])
    heads = []
    for name, val in opts:
        if name == "--match-head-commit" and val is not None:
            heads.append(val.lower())
        elif name in PR_MERGE_WITH_VALUE and val is not None:
            pass
        elif name in PR_MERGE_FLAGS and val is None:
            pass
        else:
            return None  # 짧은 옵션·알 수 없는 옵션·값 없는 값 옵션·--admin·--auto …
    if len(pos) != 1 or len(heads) != 1 or not SHA_RE.fullmatch(heads[0]):
        return None
    if not re.fullmatch(r"\d+", pos[0]):
        m = re.fullmatch(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", pos[0], re.I)
        if not m or (repo and repo.lower() != m.group(1).lower()):
            return None  # 주소의 레포와 -R가 다르면 실제 병합 대상을 확정할 수 없다
    return heads[0]


# main을 바꿀 수 있는 GraphQL 변경(T20 6): PR 병합·브랜치 병합·브랜치에 커밋·ref 바꾸기·자동 병합 켜기
GRAPHQL_MAIN_MUTATIONS = re.compile(
    r"(?i)(?<![a-z])(mergepullrequest|mergebranch|createcommitonbranch|updaterefs?|enablepullrequestautomerge"
    r"|enqueuepullrequest)(?![a-z])")


def _graphql_changes_main(args, seg, other_host=False):
    """graphql 요청이 main을 바꿀 수 있는가 — 위 변경 이름이 보이거나, 본문(query)을 명령줄에서 다 볼 수 없을 때.
    other_host(T21): GHES 주소(https://<호스트>/api/graphql)·--hostname — 다른 서버의 변경은 무엇이든 main 변경으로 본다."""
    if GRAPHQL_MAIN_MUTATIONS.search(seg) or _api_body_unknown(args):
        return True
    if other_host and re.search(r"(?i)\bmutation\b", seg):
        return True
    queries = _api_fields(args, "query")
    # query가 셸 변수에서 오면(query=$Q, "${Q}") 무엇을 보낼지 모른다
    return any(q.startswith("$") or "${" in q or SUBST in q for q in queries)


def _api_endpoint(endpoint):
    """gh api 대상 → (정규화한 경로, 꾸밈 여부). 절대 URL(https://api.github.com/…, …/api/v3/…)과 쿼리 문자열(?x=1)·
    조각(#…)을 떼어 같은 대상으로 본다. 꾸밈이 있으면 판정 head 고정을 믿지 않는다(사람)."""
    ep = re.sub(r"(?i)^https?://[^/]+/(api/v3/|api/(?=graphql(?:[/?#]|$)))?", "", endpoint)  # GHES: /api/v3/…, /api/graphql
    ep = re.split(r"[?#]", ep, maxsplit=1)[0]
    ep = re.sub(r"/{2,}", "/", ep)
    return ep, ep.lstrip("/") != endpoint.lstrip("/")


def _gh_api(args, seg, where, repo, hostname=None):
    method = "GET"
    for i, a in enumerate(args):
        if a in ("-X", "--method") and i + 1 < len(args):
            method = args[i + 1].upper()
        elif a.startswith("--method="):
            method = a.split("=", 1)[1].upper()
        elif a.startswith("-X") and len(a) > 2:
            method = a[2:].lstrip("=").upper()
    if method == "GET" and any(a in ("-f", "-F", "--field", "--raw-field", "--input") or
                               a.startswith(("--field=", "--raw-field=", "--input=", "-f", "-F")) for a in args):
        method = "POST"  # gh api: any field (also attached, -fname=x) makes it a POST
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a in GH_API_WITH_VALUE:
            i += 2
            continue
        if not a.startswith("-"):
            pos.append(a)
        i += 1
    raw = pos[0] if pos else ""
    if SUBST in raw or SUBST in method:
        return [_finding("opaque", seg, reason="gh api 대상을 미리 알 수 없음")]
    endpoint, decorated = _api_endpoint(raw)
    m = re.match(r"/?repos/([^/]+/[^/]+)", endpoint)
    repo = repo or (m.group(1) if m else None)
    # main을 바꾸는 다른 API 경로도 main 병합으로 본다 — 판정 head 고정을 확인할 수 없으므로 PR 없이(항상 사람).
    # 원칙(T20 6): main을 바꿀 수 있는데 판정 head 고정을 확인할 수 없는 API 쓰기는 모두 사람
    main_api = lambda: [_gated("merge_main", seg, where=where, what="remote_api", repo=repo)]  # noqa: E731
    other_host = hostname is not None or bool(re.match(r"(?i)^https?://", raw)) and not re.match(
        r"(?i)^https?://api\.github\.com/", raw)
    if endpoint.strip("/") == "graphql" and _graphql_changes_main(args, seg, other_host):
        return main_api()
    if method != "GET" and (re.fullmatch(r"/?repos/[^/]+/[^/]+/merges/?", endpoint)
                            or method != "DELETE" and re.fullmatch(r"/?repos/[^/]+/[^/]+/git/refs/heads/(main|master)/?", endpoint)):
        return main_api()
    # 파일 내용 API(PUT·DELETE contents)와 상위 저장소 받아오기(merge-upstream)는 branch가 main이거나 없으면 main을 바꾼다
    if method in ("PUT", "DELETE") and re.fullmatch(r"/?repos/[^/]+/[^/]+/contents(/.*)?", endpoint) and _api_branch_is_main(args):
        return main_api()
    if method == "POST" and re.fullmatch(r"/?repos/[^/]+/[^/]+/merge-upstream/?", endpoint) and _api_branch_is_main(args):
        return main_api()
    if method == "GET":
        if endpoint.strip("/") == "graphql" and re.search(r"\bmutation\b", seg):
            return [_gated("push", seg, where=where, what="remote_api", repo=repo)]
        return []
    m = re.search(r"pulls/(\d+)/merge", endpoint)
    if m:
        f = _gated("merge_main", seg, ref=S.pr_ref(m.group(1)), where=where, repo=repo)
        # 본문 sha가 판정 head와 같을 때만 자동 (확인할 수 없으면 사람). 절대 URL·쿼리 문자열·--hostname이면 대상을 확정할 수 없다
        f["match_head"] = None if decorated or hostname is not None else _api_merge_sha(args)
        return [f]
    if method == "POST" and re.search(r"(^|/)(user|orgs/[^/]+)/repos/?$", endpoint):
        return [_gated("repo_create", seg, where=where)]
    if method == "DELETE":
        return [_gated("destructive_delete", seg, where=where, what="repo_delete", repo=repo)]
    # 승인 단위 = 정확한 API 대상 (예: "PUT repos/me/app/branches/main/protection") — 넓은 push 승인 없이 이것만 허락할 수 있게
    return [_gated("push", seg, ref=f"{method} {endpoint.lstrip('/')}", where=where, what="remote_api", repo=repo)]


def _delete_safe(paths, cwd):
    if not paths or any(SUBST in p for p in paths):
        return False
    top, tmp = _top(cwd), tempfile.gettempdir()

    def scratch(a):  # temp folder that is not part of any git repo
        anc = next((x for x in [a, *a.parents] if x.exists()), a)
        return _under(a, tmp) and not _repo_top(anc)
    return all((Path(p).name in SAFE_DELETE and _under(_abs(p, cwd), top)) or scratch(_abs(p, cwd)) for p in paths)


def _drop_redirections(toks):
    """2>&1, >file, 2> file, &>file … are not arguments (their targets are checked by _write_targets)."""
    out, skip = [], False
    for t in toks:
        if skip:
            skip = False
            continue
        if re.fullmatch(r"\d*(>>?|<|&>>?)(&\d+|&-)?", t):  # bare operator: the next token is its target
            skip = not re.search(r"&\d+$|&-$", t)
            continue
        if re.match(r"^\d*(>>?|<|&>>?)", t):  # operator with attached target / fd
            continue
        out.append(t)
    return out


NPM_OPTS_WITH_ARG = {"--prefix", "-C", "-w", "--workspace", "--userconfig", "--globalconfig", "--registry", "--cache",
                     "--loglevel", "--script-shell", "--node-options", "--tag", "--otp", "--before"}
NPM_ALIASES = {"t": "test", "tst": "test", "run-script": "run", "rum": "run", "urn": "run", "x": "exec", "i": "install",
               "in": "install", "ins": "install", "inst": "install", "insta": "install", "instal": "install",
               "isnt": "install", "isnta": "install", "isntal": "install", "isntall": "install", "add": "install",
               "clean-install": "ci", "ic": "ci", "install-clean": "ci", "isntall-clean": "ci", "it": "install-test",
               "cit": "install-ci-test", "clean-install-test": "install-ci-test", "sit": "install-ci-test"}
NPM_READONLY = {"ls", "list", "ll", "la", "view", "info", "show", "v", "outdated", "audit", "search", "find", "s", "se",
                "help", "root", "prefix", "bin", "explain", "why", "ping", "fund", "-v", "--version", "-h", "--help", "version"}
NPM_INSTALL_HOOKS = ("preinstall", "install", "postinstall", "prepublish", "preprepare", "prepare", "postprepare")


def _npm_command(args):
    """npm [global options] <sub> … → (canonical sub, script name or sub). Options before the subcommand are skipped."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] not in ("-v", "--version", "-h", "--help"):
        i += 2 if args[i] in NPM_OPTS_WITH_ARG else 1
    sub = NPM_ALIASES.get(args[i].lower(), args[i].lower()) if i < len(args) else ""
    if sub in ("run", "install-test", "install-ci-test"):
        if sub != "run":
            return sub, "test"
        name = next((a for a in args[i + 1:] if not a.startswith("-")), "")
        return sub, name
    return sub, sub


def _npm_readonly(args):
    """Reading package information only — no package code runs. `version` with arguments bumps and runs scripts."""
    sub, _ = _npm_command(args)
    if sub == "version":
        return len(args) == 1
    if sub == "config":
        return args[1:2] in (["get"], ["list"], ["ls"])
    return bool(args) and sub in NPM_READONLY and "fix" not in [a.lower() for a in args]


def _package_runner(toks):
    """npx, pnpx, bunx, npm exec/x, pnpm/yarn dlx, bun x — they download and run any package."""
    w, sub = _word(toks[0]), (toks[1].lower() if len(toks) > 1 else "")
    return w in ("npx", "pnpx", "bunx") or w == "npm" and sub in ("exec", "x") or \
        w in ("pnpm", "yarn") and sub == "dlx" or w == "bun" and sub == "x"


def _strip_prefixes(toks, seg, out, cwd, trusted=False, ctx=None):
    """env/sudo/&/npx/timeout/nice/xargs/watch… → the real command. `env` alone prints every secret.
    trusted: an npm script body from package.json that equals the remote baseline (NODE_ENV=test jest).
    ctx gets "stdin_args" (xargs: arguments nobody has seen) and "built" (an allowlisted package runner)."""
    ctx = {} if ctx is None else ctx

    def drop_opts(ts, with_value=()):
        """Drop leading options of a wrapper (npx --yes -p pkg …) so the real command word comes next."""
        while ts and ts[0].startswith("-"):
            o = ts.pop(0)
            if o == "--":
                break
            if o in with_value and ts:
                ts.pop(0)
        return ts

    while toks:
        w = _word(toks[0])
        if _package_runner(toks):
            if _build_allowed(toks, cwd):
                ctx["built"] = True
                out.append(_seen("trust:build", seg))
                return toks
            out.append(_finding("opaque", seg, reason="허용 목록 밖 패키지 실행기"))
        if w == "command" and toks[1:2] in (["-v"], ["-V"]):
            return []  # `command -v x` only looks a name up
        if w in WRAPPERS:
            with_value, positional = WRAPPERS[w]
            toks = drop_opts(toks[1:], with_value)[positional:]
        elif w == "watch":  # watch joins its arguments and runs them with sh -c (or directly with -x)
            rest = toks[1:]
            direct = any(a in ("-x", "--exec") for a in rest)
            rest = drop_opts(rest, WATCH_WITH_ARG)
            toks = rest if direct or not rest else ["sh", "-c", " ".join(rest)]
        elif w == "xargs":
            ctx["stdin_args"] = True
            toks = drop_opts(toks[1:], XARGS_WITH_ARG) or ["echo"]
        elif w == "doas":
            out.append(_gated("system_permission", seg))
            toks = drop_opts(toks[1:], ("-u", "-C"))
        elif toks[0] in SHELL_KEYWORDS:
            toks = toks[1:]
        elif re.match(r"^[A-Za-z_]\w*=", toks[0]) or toks[0].lower() in PREFIXES:
            if re.match(r"^[A-Za-z_]\w*=", toks[0]) and not trusted:
                out.append(_finding("opaque", seg, reason="환경 변수 접두가 실행 동작을 바꿀 수 있음", verification=True))
            toks = drop_opts(toks[1:], ("-p", "--package", "-c", "--call")) if w in ("npx", "pnpx", "bunx") else toks[1:]
        elif w == "env":
            if any(t in ("-C", "--chdir", "-S", "--split-string") or t.startswith(("--chdir=", "-C", "-S")) for t in toks[1:]):
                out.append(_finding("opaque", seg, reason="env가 폴더·명령 문자열을 바꿔 실행"))
                return []
            rest = [t for t in toks[1:] if not t.startswith("-")]
            if not any(not re.match(r"^[A-Za-z_]\w*=", t) for t in rest):
                out.append(_finding("forbidden", seg, reason="인증정보 노출(환경 변수 전체 출력)"))
                return []
            toks = drop_opts(toks[1:], ("-u", "--unset"))
        elif w == "sudo":
            out.append(_gated("system_permission", seg))
            toks = drop_opts(toks[1:], ("-u", "-g", "-C", "-h", "-p"))
        elif _package_runner(toks) and w not in ("npx", "pnpx", "bunx"):
            toks = toks[2:]
            if toks and toks[0] == "--":
                toks = toks[1:]
        else:
            break
    return toks


# Options with a separate argument; attached forms (-p22, -oKey=value) need no skip.
REMOTE_OPTION_ARGS = {
    'ssh': set('BbcDEeFIiJLlmOopPQRSWw'),
    'scp': set('cDFiJloPSX'),
    'sftp': set('BbcDFiJloPRsSX'),
    'rsync': set('efBTM'),
}
RSYNC_LONG_ARGS = {'--rsh', '--exclude', '--include', '--filter', '--files-from',
                   '--exclude-from', '--include-from', '--password-file', '--port',
                   '--rsync-path', '--log-file', '--out-format', '--backup-dir',
                   '--suffix', '--timeout', '--contimeout', '--bwlimit', '--temp-dir',
                   '--partial-dir', '--link-dest', '--compare-dest', '--copy-dest', '--usermap', '--groupmap', '--chown', '--chmod',
                   '--write-batch', '--only-write-batch', '--read-batch', '--info', '--debug', '--max-size',
                   '--min-size', '--max-delete', '--modify-window', '--compress-level', '--block-size', '--address'}


def _remote_operands(word, args, options=None):
    """Parse transport options without treating key paths / option values as hosts."""
    operands, i = [], 0
    options = [] if options is None else options
    while i < len(args):
        arg = args[i]
        if arg == '--':
            return operands + args[i + 1:]
        if not arg.startswith('-') or arg == '-':
            operands.append(arg)
            if word == 'ssh':
                # Everything after the host belongs to the remote shell.
                tail = args[i + 1:]
                return operands + (tail[1:] if tail[:1] == ['--'] else tail)
        elif arg.startswith('--'):
            option, sep, value = arg.partition('=')
            if not sep and option in RSYNC_LONG_ARGS:
                i += 1
                value = args[i] if i < len(args) else ''
            options.append((option, value))
        else:
            for n, option in enumerate(arg[1:], 1):
                value = ''
                if option in REMOTE_OPTION_ARGS[word]:
                    value = arg[n + 1:]
                    if not value:
                        i += 1
                        value = args[i] if i < len(args) else ''
                    options.append(('-' + option, value))
                    break
                options.append(('-' + option, value))
        i += 1
    return operands


def _remote_host(target):
    if WINDOWS and re.match(r'^[A-Za-z]:[/\\]', target):
        return None  # Windows drive, not a server (elsewhere `h:/opt` is the server h)
    pattern = r'^(?:[^/@:]+@)?(\[[^\]]+\]|[^/:]+):'
    if re.match(r'^(?:rsync|scp|sftp)://', target):
        pattern = r'^(?:rsync|scp|sftp)://(?:[^/@:]+@)?(\[[^\]]+\]|[^/:]+)(?::\d+)?/'
    match = re.match(pattern, target)
    if match:
        return match.group(1)
    return None


# Allow list: an option missing here may run a program or load a library on this PC, read another
# config, write a local file or change the server — a person looks at it (opaque) on top of the deploy approval.
TRANSPORT_SAFE = {
    'ssh': {'-q', '-v', '-t', '-T', '-C', '-4', '-6', '-n', '-x', '-i', '-p', '-l', '-o'},
    'scp': {'-q', '-v', '-C', '-4', '-6', '-r', '-p', '-B', '-O', '-T', '-i', '-P', '-l', '-c', '-o'},
    'sftp': {'-q', '-v', '-C', '-4', '-6', '-r', '-p', '-i', '-P', '-l', '-c', '-o'},
    'rsync': {'-a', '-v', '-z', '-r', '-l', '-p', '-t', '-g', '-o', '-h', '-P', '-q', '-c', '-u', '-n', '-H',
              '-S', '-i', '-e', '--archive', '--verbose', '--compress', '--recursive', '--links', '--perms',
              '--times', '--group', '--owner', '--human-readable', '--progress', '--partial', '--quiet',
              '--checksum', '--update', '--dry-run', '--delete', '--delete-after', '--delete-before',
              '--delete-during', '--delete-delay', '--delete-excluded', '--exclude', '--include', '--stats',
              '--itemize-changes', '--rsh', '--timeout', '--contimeout', '--bwlimit', '--mkpath',
              '--hard-links', '--sparse', '--no-motd'},
}
SSH_SAFE_CONFIG = {'batchmode', 'stricthostkeychecking', 'connecttimeout', 'serveraliveinterval',
                   'serveralivecountmax', 'connectionattempts', 'port', 'user', 'identitiesonly', 'identityfile',
                   'loglevel', 'compression', 'requesttty', 'passwordauthentication', 'pubkeyauthentication',
                   'preferredauthentications', 'addressfamily', 'tcpkeepalive', 'userknownhostsfile'}
# Options whose value is a file written on this PC → the usual file-write check.
TRANSPORT_WRITES = {'ssh': {'-E'}, 'scp': set(), 'sftp': set(),
                    'rsync': {'--log-file', '--write-batch', '--only-write-batch'}}


def _transport_check(word, options):
    """(an option outside the allow list?, local files the options write)."""
    unsafe, writes = False, []
    for option, value in options:
        if option in TRANSPORT_WRITES[word]:
            writes.append(value)
        if option not in TRANSPORT_SAFE[word]:
            unsafe = True
        elif option == '-o' and word != 'rsync':
            parts = re.split(r'\s*=\s*|\s+', value.strip(), maxsplit=1)
            name, setting = parts[0].lower(), (parts[1] if len(parts) > 1 else '')
            # Only the null device: NUL is that device on Windows only; elsewhere ./nul is an ordinary file.
            null = {'/dev/null', 'nul'} if WINDOWS else {'/dev/null'}
            if name not in SSH_SAFE_CONFIG or name == 'userknownhostsfile' and setting.lower() not in null:
                unsafe = True
        elif word == 'rsync' and option in ('-e', '--rsh'):
            launch = tokens(value)
            if not launch or launch[0] != 'ssh':
                unsafe = True
            else:
                nested = []
                # `ssh <allowed options>` only: rsync appends the server and command after these words, so a
                # server or command written here would replace the one the approval names.
                operands = _remote_operands('ssh', launch[1:], nested)
                inner_unsafe, inner_writes = _transport_check('ssh', nested)
                unsafe, writes = unsafe or inner_unsafe or bool(operands) or '--' in launch[1:], writes + inner_writes
    return unsafe, writes


def _transport_opaque(word, options, seg, cwd=None, root=None):
    """A server deployment approval never approves programs run on this PC or local file writes."""
    unsafe, writes = _transport_check(word, options)
    out = [_finding('opaque', seg, reason='접속 옵션이 허용 목록 밖 — 이 PC에서 프로그램·설정을 실행하거나 파일을 쓰거나 접속 서버를 바꿀 수 있음')] if unsafe else []
    for target in writes:
        if not target or '$' in target or SUBST in target or cwd is None:
            out.append(_finding('opaque', seg, reason='접속 옵션의 로컬 출력 파일을 미리 알 수 없음'))
        else:
            out += classify_file('Write', restore(target), cwd, root, via=seg)
    return out


CURL_LONG_CHANGES = ('--request', '--data', '--json', '--form', '--upload-file', '--output', '--remote-name',
                     '--config', '--cookie-jar', '--dump-header', '--trace', '--stderr', '--libcurl', '--output-dir')
CURL_SHORT_CHANGES = set('XdFToOKcD')  # method, body, upload, files written on the server, config
CURL_SHORT_VALUE = set('AbCEeHKmPQrtUuwxYyzXdFToKcD')  # the rest of the word (or the next word) is a value


def _curl_changes(arg):
    """One curl word changes something (request method/body, a file on the server) — -sSLX POST included."""
    if arg.startswith('--'):
        return arg.split('=', 1)[0].startswith(CURL_LONG_CHANGES)
    if not arg.startswith('-') or arg == '-':
        return False
    for ch in arg[1:]:
        if ch in CURL_SHORT_CHANGES:
            return True
        if ch in CURL_SHORT_VALUE:
            return False
    return False


def _remote_deploy(word, args, seg, cwd=None, root=None):
    if word not in REMOTE_OPTION_ARGS:
        return []
    options = []
    operands = _remote_operands(word, args, options)
    out = _transport_opaque(word, options, seg, cwd, root)
    if word != 'ssh':
        # scp/rsync destination is the last operand; downloads stay default ask.
        # sftp's single server operand also opens a session that can upload files.
        target = operands[-1] if operands else ''
        host = _remote_host(target)
        if word == 'sftp' and len(operands) == 1 and not host and ':' not in target:
            host = target.rsplit('@', 1)[-1]
        if host:
            return out + [_gated('deploy', seg, ref=host if '$' not in host and SUBST not in host else None)]
        return out
    host = operands[0].rsplit('@', 1)[-1] if operands else None
    for option, value in options:
        if option == '-o' and re.match(r'(?i)^hostname(?:=|\s)', value):
            host = re.split(r'[=\s]+', value, maxsplit=1)[1]
    ref = host if host and '$' not in host and SUBST not in host else None
    remote = ' '.join(operands[1:])
    # Unknown programs and shell expansions may change the server. Only an explicit
    # read-only subset stays opaque (ask), never automatically allowed.
    # Operators inside remote quotes are data. Expandable strings and escaped
    # local quotes remain conservative: their remote syntax may be ambiguous.
    expanded = re.sub(r"'[^']*'", "", remote)
    escaped_quote = '\\\"' in seg or chr(INERT + ord('"')) in seg
    readonly = (bool(remote) and not escaped_quote
                and not re.search(r'[$`]|' + re.escape(SUBST), expanded)
                and not re.search(r'[<>]', unquoted(remote)))
    for part in split_commands(remote):
        ts = tokens(part)
        if not ts:
            readonly = False
            continue
        command, rest = _word(ts[0]), ts[1:]
        if command == 'systemctl':
            pos = [a for a in rest if not a.startswith('-')]
            safe = pos[:1] == ['status']
        elif command == 'curl':
            safe = not any(_curl_changes(a) for a in rest)
        else:
            safe = command in {'journalctl', 'free', 'df', 'uptime', 'cat', 'tail', 'head', 'grep'}
            if command == 'journalctl' and any(a.startswith(('--vacuum', '--rotate', '--flush', '--sync', '--setup-keys')) for a in rest):
                safe = False
        readonly = readonly and safe
    if readonly:
        return out
    return out + [_gated('deploy', seg, ref=ref)]


SHELL_SAFE_LETTERS = set("ceuxvnfEl")  # command string, errexit, nounset, xtrace, verbose, noexec, noglob, errtrace, login (Codex runs `bash -lc`; the user's own profile, not a file named in the command)
SHELL_SAFE_SET = {"pipefail", "errexit", "nounset", "xtrace", "verbose", "noglob", "noclobber", "errtrace"}
SHELL_SAFE_LONG = {"--norc", "--noprofile", "--posix", "--login"}


def _shell_options(word, args):
    """Shell invocation → (has a command-string flag, index of the first operand, unsafe option).
    The operand is the command string when the flag is set, otherwise the script. A -c after the script
    is the script's own argument, never the shell's flag. For sh/bash/zsh/dash only the options above are
    known; any other (-i, -l, --rcfile, --init-file, -O, -s …) may run init files or read other input."""
    command, unsafe, i = False, False, 0
    while i < len(args):
        a = args[i]
        low = a.lower()
        if word in POSIX_SHELLS:
            if a == "--":
                return command, i + 1, unsafe
            if a in ("--rcfile", "--init-file"):
                unsafe, i = True, i + 2
                continue
            if a.startswith("--"):
                unsafe = unsafe or a not in SHELL_SAFE_LONG
                i += 1
                continue
            if re.fullmatch(r"[-+][A-Za-z]+", a):
                letters = a[1:]
                command = command or a[0] == "-" and "c" in letters
                if "o" in letters or "O" in letters:  # -o / -euo pipefail: the next word is the value
                    value = args[i + 1] if i + 1 < len(args) else ""
                    unsafe = unsafe or "O" in letters or value not in SHELL_SAFE_SET
                    i += 2
                else:
                    i += 1
                unsafe = unsafe or any(ch not in SHELL_SAFE_LETTERS | {"o"} for ch in letters)
                continue
        elif word == "cmd":
            if low in ("/c", "/k"):
                return True, i + 1, unsafe
            if a.startswith("/"):
                i += 1
                continue
        else:  # pwsh / powershell
            if PS_COMMAND.fullmatch(low):
                return True, i + 1, unsafe
            if low in PS_OPTS_WITH_ARG:
                i += 2
                continue
            if a.startswith("-") and low not in ("-file", "-f"):
                i += 1
                continue
        break
    return command, i, unsafe


def _plugin_script(path):
    """A Claude Code plugin's own script (devflow's scripts/deploy.sh) → '<marketplace>/<plugin>/<path in plugin>'.
    The version folder is left out so the approval names the plugin's script, not one install."""
    plugins = Path.home() / ".claude" / "plugins"
    for base, skip in ((plugins / "cache", 1), (plugins / "marketplaces", 0)):
        if not _under(path, base) or _norm(path) == _norm(base):
            continue
        parts = _rel(path, base).split("/")
        if base.name == "marketplaces":  # marketplaces/<mk>/plugins/<plugin>/…
            if len(parts) < 4 or parts[1] != "plugins":
                return None
            parts = [parts[0]] + parts[2:]
        else:  # cache/<mk>/<plugin>/<version>/…
            if len(parts) < 4:
                return None
            parts = parts[:2] + parts[2 + skip:]
        return "/".join(parts) if ".." not in parts else None
    return None


# Reviewed taeng-marketplace/reviewflow 0.1.0: collect fetches review inputs and
# writes reports/usage locally; it neither posts comments nor runs repository code.
REVIEWFLOW_COLLECT_SHA256 = "94d19778aacd8fddf391e3b612ead5b4ca633dcecac54bc94424e2630e836c1e"

DESIGN_SEARCH_DIR = Path(".claude/plugins/cache/ui-ux-pro-max-skill/ui-ux-pro-max/2.15.0/.claude/skills/ui-ux-pro-max/scripts")
DESIGN_SEARCH_HASHES = {
    "search.py": "6b52ebb01480058cab145d3c2cb57880a529e522c0781cf8cd873fa55c9b9f1d",
    "core.py": "caf92bdcf2579c9a7d6af4f53c54ee9d3c8f05472cfab77aaec38bef120ec63e",
    "design_system.py": "043ed3f404214869ffbf4c8d529afc6c6ceddb211fa4726d67d7a03edf7265db",
    "reasoning_contract.py": "b8bac1af82aa280d3e06f00aabaeac4337e632996b07fed874e2b6ee6e9c5913",
    "preview.py": "2900f6b4307439c20083aa6a630332f9e8ac6fd95901bd703f75fa9a75b84fbb",
}


def _design_search(command):
    """One direct command, literal argv only. argparse accepts abbreviated write options."""
    if "search.py" not in command or not re.fullmatch(
            r"""python3?(?:[ \t]+(?:[\w./:-]+|"[\w ./~:-]+"|'[\w ./~:-]+'))+""", command):
        return False
    _, script, *args = tokens(command)
    folder = Path.home() / DESIGN_SEARCH_DIR
    if Path(script) != folder / "search.py" or not args or args.pop(0).startswith("-"):
        return False
    values = dict.fromkeys(("--domain", "-d", "--stack", "-s"), r"[a-z][a-z0-9-]*")
    values.update(dict.fromkeys(("--max-results", "-n"), r"[1-9]|1\d|20"))
    values.update(dict.fromkeys(("--density", "--variance", "--motion"), r"[1-9]|10"))
    values.update({"--format": "ascii|markdown", "-f": "ascii|markdown", "--tokens": "css|dtcg",
                   "--project-name": r"[\w][\w .-]*", "-p": r"[\w][\w .-]*"})
    while args:
        option = args.pop(0)
        if option in ("--design-system", "-ds", "--json", "--full"):
            continue
        if option not in values or not args or not re.fullmatch(values[option], args.pop(0)):
            return False
    try:
        if folder.resolve() != Path.home().resolve() / DESIGN_SEARCH_DIR:
            return False
        # A new sibling module/package could shadow a standard-library import.
        for entry in folder.iterdir():
            if entry.name not in {*DESIGN_SEARCH_HASHES, "validate_data.py", "__pycache__", "tests"}:
                return False
        return all(not (folder / name).is_symlink() and hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest
                   for name, digest in DESIGN_SEARCH_HASHES.items())
    except OSError:
        return False


def _reviewflow_collect(script, args, cwd):
    if not args or args[0] != "collect" or len(args) > 2:
        return False
    if len(args) == 2 and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*", args[1]):
        return False
    path = _abs(script, cwd)
    if _plugin_script(path) != "taeng-marketplace/reviewflow/scripts/review.sh":
        return False
    # Check lexical AND resolved paths: symlinks may not borrow a trusted name.
    plugin_root = Path.home() / ".claude" / "plugins"
    try:
        relative = path.relative_to(plugin_root)
    except ValueError:
        return False
    if Path(os.path.realpath(path)) != Path(os.path.realpath(plugin_root)) / relative:
        return False
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() == REVIEWFLOW_COLLECT_SHA256
    except OSError:
        return False


def _deployment_script(script, args, seg, cwd, shell=False):
    if not re.search(r'(^|[/\\])deploy\.sh$', script):
        return []
    if args in (['--dry-run'], ['--checks-only']):
        return [_finding('opaque', seg, reason='배포 스크립트의 확인 전용 옵션은 사람이 확인해야 함')]
    # The approval names one script: repo-script:<repo-relative path> or plugin-script:<market>/<plugin>/<path>.
    # Separate top-level names, and no ':' inside the path, so one can never spell the other. The same file
    # name elsewhere (another folder, a program found on PATH) needs a blanket approval and a person's look.
    top = _repo_top(cwd)
    path = _abs(script, cwd)
    # `deploy.sh` alone: a direct run searches PATH; `bash deploy.sh` reads ./deploy.sh when it exists.
    local = (re.search(r'[/\\]', script) or shell and path.is_file()) and '$' not in script and SUBST not in script
    if local and top and _under(path, top):
        rel = _rel(path, top)
        if ':' not in rel:
            return [_gated('deploy', seg, ref='repo-script:' + rel)]
    elif local:
        plugin = _plugin_script(path)
        if plugin and ':' not in plugin:
            return [_gated('deploy', seg, ref='plugin-script:' + plugin)]
    return [_finding('opaque', seg, reason='승인 대상으로 정할 수 없는 배포 스크립트(레포 밖·PATH·경로에 콜론) — 무엇이 실행될지 확인해야 함'),
            _gated('deploy', seg)]


CHROME_NAMES = {"google chrome", "google chrome canary", "google-chrome", "google-chrome-stable", "chromium",
                "chromium-browser", "chrome"}
CHROME_DIRS = ("/applications/", "/usr/bin/", "/usr/local/bin/", "/opt/homebrew/bin/", "/snap/bin/",
               "c:/program files/", "c:/program files (x86)/")  # 설치된 크롬만 — 작업 폴더의 ./chrome은 아님
# /usr/bin/google-chrome 같은 링크가 실제로 가리키는 패키지 설치 위치(리눅스)
CHROME_LINK_TARGETS = ("/opt/google/", "/usr/lib/chromium/", "/usr/lib/chromium-browser/",
                       "/opt/homebrew/caskroom/", "/usr/local/caskroom/")
CHROME_SAFE_FLAG = re.compile(
    r"--(?:disable-gpu|hide-scrollbars|no-first-run|no-default-browser-check|disable-extensions|mute-audio"
    r"|run-all-compositor-stages-before-draw|no-pdf-header-footer|print-to-pdf-no-header"
    r"|window-size=\d{1,5},\d{1,5}|force-device-scale-factor=\d{1,2}(?:\.\d{1,3})?|virtual-time-budget=\d{1,7}"
    r"|timeout=\d{1,7}|default-background-color=[0-9a-fA-F]{6,8})")


def _session_key(text):
    """Claude Code가 scratchpad 경로에 넣는 작업 폴더 이름: 글자·숫자가 아닌 문자를 '-'로."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(text)).casefold()


def _scratchpad(path, cwd):
    """같은 작업 폴더 이름의 작업자 임시 폴더(scratchpad) 안 — 시스템 임시 폴더 아래 …/<작업 폴더 이름>/<세션>/scratchpad/… 만.
    작업 폴더 이름만 맞추고 세션 id는 보지 않는다. 다른 작업 폴더의 scratchpad나 이름만 scratchpad인 폴더는 아니다(PR #36 검수 5)."""
    real = Path(os.path.realpath(str(path)))
    temps = (tempfile.gettempdir(), "/tmp", "/private/tmp")
    if not any(_under(real, t) for t in temps):
        return False
    parts = list(real.parts[:-1])
    keys = set()
    for folder in (str(cwd), _top(cwd)):
        keys.add(_session_key(folder))
        try:
            keys.add(_session_key(os.path.realpath(folder)))
        except (OSError, ValueError):
            pass
    # …/<작업 폴더 이름>/<세션 id>/scratchpad/…
    return any(part.lower() == "scratchpad" and i >= 2 and _session_key(parts[i - 2]) in keys
               for i, part in enumerate(parts))


def _capture_url(url, top):
    """크롬이 열어도 되는 주소: file://<작업 폴더 안> 또는 http(s)://localhost·127.0.0.1."""
    try:
        u = urllib.parse.urlsplit(url)
        host = u.hostname
    except ValueError:
        return False
    if u.scheme in ("http", "https"):
        return host in ("localhost", "127.0.0.1") and not u.username and not u.password
    if u.scheme == "file" and u.netloc in ("", "localhost"):
        path = urllib.parse.unquote(u.path)
        if re.match(r"^/[A-Za-z]:[/\\]", path):
            path = path[1:]
        return os.path.isabs(path) and _under(path, top)
    return False


def _headless_capture(word, toks, seg, cwd, root):
    """설치된 크롬의 헤드리스 캡처(--screenshot·--print-to-pdf) → 출력 파일 쓰기 판정 목록. 그런 형태가 아니면 None.
    출력은 작업 폴더·작업자 scratchpad 안, 여는 주소는 작업 폴더 파일·localhost뿐(2026-12-01 사례)."""
    if word not in CHROME_NAMES:
        return None
    if re.search(r"[/\\]", toks[0]):
        # ..·.·링크를 풀어 실제 위치로 비교한다(/Applications/../tmp/Google Chrome은 설치된 크롬이 아님 — PR #36 검수 4)
        raw = toks[0].replace("\\", "/")
        if not posixpath.normpath(raw).lower().startswith(CHROME_DIRS):
            return None
        # 지금 OS의 절대 경로만 — 맥·리눅스의 C:/Program Files/…, 윈도우의 /Applications/…는 작업 폴더 안
        # 상대 경로로 풀려 작업자가 쓴 파일이 실행될 수 있다(PR #36 재검수 1). 그다음 링크까지 푼 실제 위치로 비교한다.
        if bool(re.match(r"^[A-Za-z]:/", raw)) != (os.name == "nt"):
            return None
        real = os.path.realpath(raw).replace("\\", "/").lower()
        if not real.startswith(CHROME_DIRS + CHROME_LINK_TARGETS):
            return None
    headless, outputs, urls = 0, [], []
    for a in toks[1:]:
        if "$" in a or "%" in a.split("://", 1)[0] or SUBST in a:
            return None
        if a in ("--headless", "--headless=new", "--headless=old"):
            headless += 1
        elif m := re.fullmatch(r"--(?:screenshot|print-to-pdf)=(.+)", a):
            outputs.append(m.group(1))
        elif CHROME_SAFE_FLAG.fullmatch(a):
            pass
        elif a.startswith("-"):
            return None
        else:
            urls.append(a)
    top = _repo_top(cwd)
    if headless != 1 or len(outputs) != 1 or len(urls) != 1 or not top or not _capture_url(urls[0], top):
        return None
    target = _abs(outputs[0], cwd)
    if _is_user_config(str(target), cwd):
        return None
    if _under(target, top):
        return classify_file("Write", str(target), cwd, root, via=seg)  # 상태 파일·.git 안은 예전처럼 금지·확인
    return [] if _scratchpad(target, cwd) else None


# 안드로이드 SDK의 adb(2026-12-07 쉽앤핑 T109): 설치된 adb로 에뮬레이터만 다룰 때 확인 없이 허용한다.
# 홈 아래 SDK 위치(맥 ~/Library/Android/sdk, 윈도우 ~/AppData/Local/Android/Sdk, 리눅스 ~/Android/Sdk)나 시스템 설치 위치
ADB_HOME_DIRS = ("library/android/sdk/platform-tools/", "appdata/local/android/sdk/platform-tools/",
                 "android/sdk/platform-tools/")
ADB_SYSTEM_DIRS = ("/usr/bin/", "/usr/local/bin/", "/opt/homebrew/bin/", "/usr/lib/android-sdk/platform-tools/",
                   "/opt/homebrew/caskroom/android-platform-tools/", "/usr/local/caskroom/android-platform-tools/")
# 기기 쪽 셸이 다시 읽는 인수(shell·logcat·uninstall …): 셸 문자(; & | < > $ ` ( ) 따옴표 * 역슬래시 줄바꿈)가 없을 때만
ADB_SAFE_ARG = re.compile(r"[\w.@%+=,:/?#~-]+")
# logcat 태그 필터(TAG, TAG:E, *:S) — '-'로 시작하면 옵션(--clear·-G·-f …)이지 태그가 아니다(PR #39 검수)
ADB_LOG_FILTER = re.compile(r"[\w.][\w.-]*(?::[VDIWEFS*])?|\*:[VDIWEFS*]")
# 기기 셸이 명령을 나누거나 실행하는 문자 — 따옴표 속 줄바꿈·CR도(인수를 공백으로 다시 나누면 사라진다)
ADB_SHELL_META = re.compile(r"[\n\r;&|`<>]|\$\(")
ADB_PACKAGE = re.compile(r"[A-Za-z][\w]*(?:\.[A-Za-z_][\w]*)+")
# dumpsys는 서비스가 인수를 자기 명령으로 받아 기기 상태를 바꿀 수 있다(deviceidle force-inactive, battery unplug,
# batterystats --reset-all …). 그래서 금지 목록 대신 허용 목록(PR #39 재검수): 기기 지정 없이는 `dumpsys`, `dumpsys -l`,
# 서비스 이름 하나, 아래의 알려진 읽기 인수만 — 그 밖의 인수가 붙으면 에뮬레이터(-s emulator-<숫자>) 지정이 필요하다.
ADB_DUMPSYS_SERVICE = re.compile(r"[A-Za-z][\w.-]*")
ADB_DUMPSYS_READ_ARGS = {
    "activity": {"activities", "top", "processes", "services", "broadcasts", "recents", "intents", "providers",
                 "lastanr", "starter", "containers"},
    "window": {"windows", "displays", "policy", "tokens", "visible-apps", "lastanr"},
    "package": {"packages", "permissions", "features", "libraries"},
}
# 서비스 이름 뒤에 패키지 이름 하나(gfxinfo는 framestats까지)만 받는 읽기
ADB_DUMPSYS_PACKAGE_READS = {"package", "meminfo", "gfxinfo"}


def _dumpsys_read(rest):
    """기기 지정 없이도 되는 dumpsys 읽기인가 — 허용 목록 방식."""
    if len(rest) == 0 or rest == ["-l"]:
        return True
    service, args = rest[0], rest[1:]
    if not ADB_DUMPSYS_SERVICE.fullmatch(service):
        return False
    if not args:
        return True
    if len(args) == 1 and args[0] in ADB_DUMPSYS_READ_ARGS.get(service, ()):
        return True
    if service in ADB_DUMPSYS_PACKAGE_READS and ADB_PACKAGE.fullmatch(args[0]):
        return args[1:] == [] or service == "gfxinfo" and args[1:] == ["framestats"]
    return False


def _installed_adb(tok, cwd):
    """PATH의 adb, 또는 지금 OS의 절대 경로로 쓴 설치된 SDK의 adb(링크·..를 푼 실제 위치). 작업 폴더 안 adb는 아니다."""
    if not re.search(r"[/\\]", tok):
        return True
    raw = (os.path.expanduser(tok) if tok.startswith("~") else tok).replace("\\", "/")
    # 맥·리눅스의 C:/…, 윈도우의 /…는 작업 폴더 기준 상대 경로로 풀린다(크롬 캡처와 같은 원칙)
    if bool(re.match(r"^[A-Za-z]:/", raw)) != (os.name == "nt") or not os.path.isabs(raw):
        return False
    real = os.path.realpath(raw).replace("\\", "/").lower()
    if not re.search(r"/adb(?:\.exe)?$", real):
        return False
    top = _repo_top(cwd)
    if top and _under(real, top):
        return False
    home = os.path.realpath(str(Path.home())).replace("\\", "/").lower().rstrip("/") + "/"
    folder = real.rsplit("/", 1)[0] + "/"
    return real.startswith(ADB_SYSTEM_DIRS) or any(folder == home + d for d in ADB_HOME_DIRS)


def _adb_logcat(args):
    """logcat은 -d(한 번 출력하고 끝) 필수 → 'read', -c(지우기)가 있으면 'emulator'. -f(기기에 파일 쓰기) 등은 None."""
    dump = clear = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-d":
            dump = True
        elif a in ("-c", "--clear"):
            clear = True
        elif a in ("-b", "-v", "-t", "-T", "-e", "--buffer", "--format", "--pid", "--regex") and i + 1 < len(args):
            i += 1
        elif a == "-s" or re.fullmatch(r"--(?:buffer|format|pid|regex)=.+", a) or ADB_LOG_FILTER.fullmatch(a):
            pass  # -s TAG …, TAG:LEVEL, *:E
        else:
            return None
        i += 1
    return "emulator" if clear else "read" if dump else None


def _adb_shell(args):
    """adb shell <기기 명령> → 'read'(어느 기기든 읽기만) | 'emulator'(에뮬레이터 지정 필요) | None(사람 확인)."""
    if any(ADB_SHELL_META.search(a) for a in args):
        return None  # 따옴표 속 줄바꿈·CR·셸 문자 — 기기 셸이 여러 명령으로 나눈다
    words = " ".join(args).split()
    if not words or not all(ADB_SAFE_ARG.fullmatch(w) for w in words):
        return None  # 대화형 셸, 셸 문자(; | > $ …)가 든 명령
    cmd, rest = words[0], words[1:]
    if cmd == "getprop":
        return "read" if len(rest) <= 1 else None
    if cmd == "dumpsys":
        return "read" if _dumpsys_read(rest) else "emulator"
    if cmd == "pm":
        if rest[:1] == ["list"]:
            return "read"
        if rest[:1] in (["disable-user"], ["enable"]):
            tail = rest[3:] if rest[1:2] == ["--user"] and len(rest) > 2 and rest[2].isdigit() else rest[1:]
            return "emulator" if len(tail) == 1 and ADB_PACKAGE.fullmatch(tail[0]) else None
        return None
    if cmd == "am":
        if rest[:1] == ["start"] and len(rest) > 1:
            return "emulator"
        return "emulator" if rest[:1] == ["force-stop"] and len(rest) == 2 and ADB_PACKAGE.fullmatch(rest[1]) else None
    if cmd == "monkey":
        plain = [w for w in rest if w != "-v"]  # monkey -p <패키지> 1: 앱 하나를 한 번 띄우기만
        return "emulator" if len(plain) == 3 and plain[0] == "-p" and ADB_PACKAGE.fullmatch(plain[1]) and plain[2] == "1" else None
    if cmd == "input":
        return "emulator" if rest[:1] and rest[0] in ("tap", "swipe", "text", "keyevent", "press", "roll") else None
    if cmd == "screencap":
        return "emulator" if all(w == "-p" or w.startswith("/sdcard/") or w.startswith("/data/local/tmp/") for w in rest) else None
    return None


def _adb_run(word, toks, seg, cwd, root):
    """설치된 adb로 에뮬레이터(-s emulator-<숫자>)를 다루거나, 기기 지정 없이(또는 -e로) 읽기만 하는 명령 → 쓰기 판정 목록.
    -e는 TCP로 붙은 기기 전체(무선 디버깅·mDNS로 붙은 실제 폰 포함)라 에뮬레이터 지정이 아니다 — 읽기만(PR #39 재검수).
    그 밖의 adb(실제 기기 시리얼·-d·원격 연결·push·root·reboot·임의 셸 명령 …)는 False, adb가 아니면 None."""
    if word != "adb":
        return None
    if not _installed_adb(toks[0], cwd):
        return False
    args, i, emulator, tcp = toks[1:], 0, False, False
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-s" and not tcp and i + 1 < len(args) and re.fullmatch(r"emulator-\d{1,5}", args[i + 1]):
            emulator, i = True, i + 2
        elif args[i] == "-e" and not emulator:
            tcp, i = True, i + 1  # 읽기 판정만 받는다(emulator는 그대로 False), -s와 함께 쓰면 확인
        else:
            return False  # 다른 시리얼(실제 기기·IP:포트), -d(USB 기기), -t, -H·-P·-L(다른 adb 서버)
    if i >= len(args):
        return False
    sub, rest = args[i], args[i + 1:]
    found, kind = [], None
    top = _repo_top(cwd)
    if sub in ("devices", "version", "get-state", "get-serialno"):
        kind = "read" if rest in ([], ["-l"]) and (sub == "devices" or not rest) else None
    elif sub == "logcat":
        kind = _adb_logcat(rest) if all(ADB_SAFE_ARG.fullmatch(a) or ADB_LOG_FILTER.fullmatch(a) for a in rest) else None
    elif sub == "shell":
        kind = _adb_shell(rest)
    elif sub == "exec-out":
        kind = "emulator" if rest in (["screencap", "-p"], ["screencap"]) else None
    elif sub == "install":
        files = [a for a in rest if not a.startswith("-")]
        if top and set(rest) - set(files) <= {"-r", "-t", "-g", "-d"} and len(files) == 1 \
                and files[0].lower().endswith(".apk") and _under(_abs(files[0], cwd), top):
            kind = "emulator"
    elif sub == "uninstall":
        pkgs = [a for a in rest if a != "-k"]
        kind = "emulator" if len(pkgs) == 1 and ADB_PACKAGE.fullmatch(pkgs[0]) else None
    elif sub == "pull":
        paths = [a for a in rest if a != "-a"]
        if top and 1 <= len(paths) <= 2 and ADB_SAFE_ARG.fullmatch(paths[0]):
            # 받을 곳을 생략하면 지금 폴더에 기기 파일 이름 그대로
            target = _abs(paths[1] if len(paths) == 2 else paths[0].rstrip("/").rsplit("/", 1)[-1] or ".", cwd)
            if _under(target, top) and not _is_user_config(str(target), cwd):
                found, kind = classify_file("Write", str(target), cwd, root, via=seg), "emulator"
    if kind == "read" or kind == "emulator" and emulator:
        return found
    return False


def _findstr_filter(args):
    """findstr이 표준입력만 거르는 형태: 검색어 하나(또는 /c:검색어)와 / 옵션뿐. 파일 인수·/f:·/g:·/d:(파일 읽기)는 아니다."""
    opts = [a.lower() for a in args if a.startswith("/")]
    plain = [a for a in args if not a.startswith("/")]
    if any(re.match(r"/[fgd]:", o) for o in opts):
        return False
    return len(plain) == (0 if any(o.startswith("/c:") for o in opts) else 1)


def _interpreter_name(tok):
    """python3.12 → python, php8.3 → php, node22 → node, /usr/bin/bash → bash; 인터프리터·셸이 아니면 None."""
    name = _word(tok)
    for candidate in (name, re.sub(r"(?:[\d.]+|-\d[\w.]*)$", "", name)):
        if candidate in SCRIPT_INTERPRETERS or candidate in SHELLS:
            return candidate
    return None




# 뒤에 오는 명령을 실행하는 실행기·래퍼 — 그 뒤의 인터프리터·셸은 아래 형태 규칙으로 본다
LAUNCHERS = {"uv", "uvx", "pnpm", "npm", "yarn", "npx", "pnpx", "bunx", "busybox", "toybox", "env", "sudo", "doas",
             "poetry", "pipx", "pdm", "hatch", "conda", "mamba", "micromamba", "rye", "pixi", "mise", "asdf", "rtx",
             "nix-shell", "nix", "direnv", "dotenv", "xargs", "time", "watch", "flock", "chrt", "taskset", "firejail",
             } | set(WRAPPERS) | PREFIXES


def _wrapped_interpreter(toks, seg="", piped=False, cwd="."):
    """래퍼(uv run·pnpm exec·npx·busybox·env·nice·timeout·xargs …) 뒤나 버전 붙은 이름(node22·php8.3)의 인터프리터·셸
    → 'unsafe'(확인) | 'clean'(clean_script 사유) | None(해당 없음·허용 목록 명령).
    옵션을 해석하지 않고 형태로 고정하고, 판정은 기본 인터프리터와 같은 _script_run_verdict 하나로 한다:
    파이프·< 표준입력이 없고 '이름 바로 다음 토큰이 원격 main과 같은 스크립트 경로'이며 같은 언어 소스가 깨끗할 때만
    clean. 이름과 스크립트 사이에 옵션이 하나라도 있으면(-X, -o, --require, --rcfile, -m …) unsafe."""
    if not toks:
        return None
    redirected = re.search(r"(?<![<\d&])<(?![<(&])", unquoted(seg)) is not None
    launched = _word(toks[0]) in LAUNCHERS
    verdicts = []
    for i, tok in enumerate(toks):
        name = _interpreter_name(tok)
        # 맨 앞의 python·bash 같은 이름은 직접 규칙이 해석한다(bash -c 안쪽 명령 검사 등). 버전 붙은 이름만 여기서.
        if not name or i == 0 and _word(tok) in SCRIPT_INTERPRETERS | SHELLS or i > 0 and not launched:
            continue
        rest = toks[i + 1:]
        verdict = None if piped or redirected else _script_run_verdict(name, rest, [name] + rest, cwd)
        if verdict is None:
            return "unsafe"
        verdicts.append(verdict)
    return "clean" if "clean" in verdicts else None


def _script_run_verdict(word, args, toks, cwd):
    """인터프리터가 스크립트를 실행하는 모든 경로(직접·래퍼·버전 이름)의 단일 판정.
    'build': 버전 확인·허용 목록 명령(python -m unittest·이 매니저의 am 등) — 사유 없이 기존 판정.
    'clean': 원격 main과 같은 스크립트 파일 하나 실행이고 같은 레포의 그 언어 소스가 모두 깨끗함 — clean_script 사유.
    None: 그 밖 — 확인."""
    # 스크립트 파일 실행 형태는 허용 목록(_build_allowed)으로 건너뛰지 않고 반드시 clean 판정을 거친다
    script_form = bool(args) and not args[0].startswith(("-", "+"))
    if args in (["--version"], ["-v"], ["-V"], ["version"]) or \
            word == "python" and args[:2] == ["-m", "am"] and _own_am(cwd) or not script_form and _build_allowed(toks, cwd):
        return "build"
    if _plain_script_run(word, args, toks, cwd, False) and _lang_tree_clean(word, cwd):
        return "clean"
    return None


def _plain_script_run(word, args, toks, cwd, piped):
    """인터프리터 호출이 확실히 안전한 형태인가: 버전 확인, 허용 목록의 테스트·빌드 명령, 이 매니저의 am,
    또는 '작업 폴더 안 원격 main과 같은(추적·미수정) 스크립트 파일 하나 실행'. 그 밖은 모두 False(확인)."""
    if args in (["--version"], ["-v"], ["-V"], ["version"]):
        return True
    script_form = bool(args) and not args[0].startswith(("-", "+"))
    if script_form and any(CODE_INPUT_OPTION.match(a) for a in args[1:]):
        return False  # 스크립트 뒤에 코드를 더 받는 옵션 — 허용 목록 스크립트라도 확인
    if word == "python" and args[:2] == ["-m", "am"] and _own_am(cwd) or _build_allowed(toks, cwd):
        return True
    if word in AWKS:
        # 허용 옵션 목록: -f <깨끗한 프로그램 파일>(여러 개), -v 이름=값, -F 구분자(-F: 붙여 쓰기 포함), '-'로 시작하지 않는
        # 입력 파일. 그 밖에 '-'로 시작하는 인수(-W …, --긴 옵션과 GNU 접두 약어, -e, -, --)는 표기와 상관없이 확인.
        files, i = [], 0
        while i < len(args):
            a = args[i]
            if a in ("-f", "-v", "-F") and i + 1 < len(args):
                if a == "-f":
                    files.append(args[i + 1])
                elif a == "-v" and not re.fullmatch(r"[A-Za-z_]\w*=.*", args[i + 1], re.S):
                    return False
                i += 2
                continue
            if a.startswith("-") and not (a.startswith("-F") and len(a) > 2):
                return False
            i += 1
        return bool(files) and all(f not in STDIN_PATHS and _clean_script(f, cwd, None) for f in files)
    if word in ("pwsh", "powershell") and args[:1] and args[0].lower() in ("-file", "-f"):
        args = args[1:]
    elif word in ("deno", "bun") and args[:1] == ["run"]:
        args = args[1:]
    return bool(args) and not args[0].startswith(("-", "+")) and args[0] not in STDIN_PATHS \
        and not any(CODE_INPUT_OPTION.match(a) for a in args[1:]) and _clean_script(args[0], cwd, None)


def analyze(seg, cwd, root, depth=0, script_stdin=False, trusted=False, patch_body=None, piped=False, design_search=False):
    """One simple command → findings. A program that no rule below explains is opaque (policy applied by decide).
    piped: the segment's standard input is the previous command's output (a | b) — an interpreter that reads
    its program from there runs code nobody can see beforehand."""
    out, ctx = [], {}
    toks = _drop_redirections(tokens(seg))
    wrapped = _wrapped_interpreter(toks, seg, piped and not script_stdin, cwd)
    if wrapped == "unsafe":
        out.append(_finding("opaque", seg, confirm=True,
                            reason="래퍼·버전 붙은 이름 뒤 인터프리터·셸이 '추적·미수정 스크립트 하나 실행' 형태가 아님 — 확인"))
    elif wrapped == "clean":
        # 기본 인터프리터와 같은 사유 — 같은 줄 쓰기가 있으면 _distrust_content가 떼어 확인으로 돌린다
        out.append(_finding("opaque", seg, code="clean_script",
                            reason="래퍼·버전 붙은 이름으로 원격 main과 같은 스크립트 실행"))
    if any(a in BYPASS_FLAGS for a in toks[1:]):
        out.append(_finding("forbidden", seg, reason="승인 우회 옵션"))
    toks = _strip_prefixes(toks, seg, out, cwd, trusted, ctx)
    if not toks:
        return out
    word, args = _word(toks[0]), toks[1:]
    out.append(_seen(f"cmd:{word}", seg))
    low = [a.lower() for a in args]
    joined = " ".join(toks)
    # Keep redirect and policy findings even when a launcher returns early.
    if word in {"cat", "ls", "grep", "egrep", "fgrep", "head", "tail", "wc", "sort", "uniq"} and not script_stdin and _write_targets(word, args, seg):
        out.append(_finding("opaque", seg, reason="읽기 명령에 파일 출력이 포함됨"))
    for target in _write_targets(word, args, seg):
        if "$" in target or SUBST in target:
            out.append(_finding("opaque", seg, reason="쓰기 대상 경로를 미리 알 수 없음(변수·치환)"))
        else:
            out += classify_file("Write", target, cwd, root, via=seg)

    no_single = re.sub(r"'[^']*'", "''", seg)  # '$TOKEN' in single quotes is literal text, not the secret
    secrets = [n for n in re.findall(r"\$\{?(?:env:)?(\w+)", no_single, re.I) if SECRET_NAME.search(n)]
    if secrets and (word.startswith("$") or word in READ_ONLY - {"test", "[", "[["}):
        # echo $API_KEY prints it; PowerShell prints a bare $env:API_KEY; cat/ls $API_KEY print it in the error
        out.append(_finding("forbidden", seg, reason=f"인증정보 노출(비밀 변수 {', '.join(dict.fromkeys(secrets))} 출력)"))
    if word in READ_ONLY:  # PowerShell env: drive — Get-ChildItem env:, gci -Path Env:API_KEY, Get-Content env:X
        for a in args:
            m = re.match(r"(?i)^(?:-\w+:)?env:[\\/]?(.*)$", a)
            if m and (not m.group(1) or re.search(r"[*?\[]", m.group(1)) or SECRET_NAME.search(m.group(1))):
                out.append(_finding("forbidden", seg, reason="인증정보 노출(환경 변수 드라이브 env:)"))
    if SUBST in toks[0] or word.startswith("$") or word in OPAQUE_WORDS:
        return out + [_finding("opaque", seg, confirm=True, reason="실행할 명령을 미리 알 수 없음(변수·치환·eval)")]
    if not trusted and word not in READ_ONLY and re.search(r"\$[\w{('\"@*?#!$-]", no_single):
        out.append(_finding("opaque", seg, reason="명령 인수에 변수 값이 들어가 무엇이 실행될지 미리 알 수 없음",
                            code="variable_args"))
    if ctx.get("stdin_args") and word not in STDIN_ARGS_SAFE:
        out.append(_finding("opaque", seg, confirm=True, reason="xargs가 넘기는 인수를 미리 알 수 없음 — 읽기 명령만 자동 허용"))
    bad = UNSAFE_OPTION_WORDS.get(word, ())
    letters = UNSAFE_SHORT_LETTERS.get(word, "")
    if any(a.split("=", 1)[0] in bad or any(len(o) == 2 and a.startswith(o) for o in bad)
           or letters and re.fullmatch(r"-[A-Za-z0-9]+", a) and any(ch in letters for ch in a[1:]) for a in args) \
            or word == "less" and any(a.startswith("+") and re.search(r"[!|]", a) for a in args):
        out.append(_finding("opaque", seg, confirm=True, reason=f"{word}의 이 옵션은 프로그램을 실행하거나 파일을 씀"))
    if word == "sed":
        if any(a.startswith(("-i", "--in-place")) or re.match(r"^-[nrsuzE]+i", a) for a in args):
            out.append(_finding("opaque", seg, reason="sed가 입력 파일을 직접 바꿈"))
        scripts = []
        for i, a in enumerate(args):
            # -e 식, -e식(붙여 쓰기), -ne 식, -ne식 — -i는 뒤 글자를 접미사로 먹으므로 묶음에서 제외
            m = re.fullmatch(r"-[nrsuzE]*e(.*)", a, re.S)
            if m:
                scripts.append(m.group(1) if m.group(1) else (args[i + 1] if i + 1 < len(args) else ""))
            elif re.fullmatch(r"--ex(?:p(?:r(?:e(?:s(?:s(?:i(?:o(?:n)?)?)?)?)?)?)?)?", a) and i + 1 < len(args):
                scripts.append(args[i + 1])  # --expression 식 (GNU는 줄인 긴 옵션도 받는다)
            elif re.match(r"--ex\w*=", a):
                scripts.append(a.split("=", 1)[1])
        plain = [a for a in args if not a.startswith("-")]
        if not scripts and plain:
            scripts = plain[:1]
        if any(a in ("-f", "--file") or a.startswith("--file=") for a in args) or any(
                re.search(r"(^|[;{}\n])\s*[\d,$!]*\s*[ewW]\b|/[gpIiMm\d]*[ewW]", s) for s in scripts):
            # GNU sed의 e 명령(1e)·s///e 플래그는 셸 명령 실행 → 명령 실행 옵션이므로 확인
            out.append(_finding("opaque", seg, confirm=True, reason="sed 스크립트가 명령을 실행하거나 파일을 쓸 수 있음"))
    if word in AWKS:
        program = next((a for i, a in enumerate(args) if not a.startswith("-") and (i == 0 or args[i - 1] not in ("-v", "-F"))), "")
        # system()·파이프(print | "sh", "cmd" | getline)·파일 쓰기·확장 로드·프로그램 파일 → 확인(python os.*과 같은 기준)
        # 단 -f <원격 main과 같은 프로그램 파일>은 다른 인터프리터와 같은 clean_script 판정을 따른다
        program_file = _script_run_verdict(word, args, toks, cwd) == "clean"
        if any(a == "-f" or a.startswith("--file") for a in args) and not program_file or \
                not program_file and re.search(r"system|\||>|@load", program):
            out.append(_finding("opaque", seg, confirm=True, reason="awk 프로그램이 명령을 실행하거나 파일을 쓸 수 있음",
                                verification=True))
        elif re.search(r"getline|ENVIRON|close", program):
            out.append(_finding("opaque", seg, reason="awk 프로그램이 다른 입력·환경 변수를 읽음"))
    if word == "find":
        out += _analyze_find(args, seg, cwd, root, depth, trusted)

    # always-forbidden flags (exact tokens — not text inside a commit message)
    if any(a in BYPASS_FLAGS or a.startswith("--permission-mode=bypass") for a in args) or \
            any(a == "--permission-mode" and i + 1 < len(args) and args[i + 1].lower().startswith("bypass") for i, a in enumerate(args)):
        out.append(_finding("forbidden", seg, reason="승인 우회 옵션"))
    if (word == "gh" and [a for a in low if not a.startswith("-")][:2] == ["auth", "token"]) or joined.lower() in SECRET_LISTERS \
            or word in ("printenv",):
        out.append(_finding("forbidden", seg, reason="인증정보 노출"))
    if word in ("cat", "type", "get-content", "gc", "less", "more", "head", "tail", "bat") and any(
            re.search(r"(auth\.json|\.git-credentials|credentials\.json)$", a, re.I) for a in args):
        out.append(_finding("forbidden", seg, reason="인증정보 노출"))

    remote = _remote_deploy(word, args, seg, cwd, root)
    out.extend(remote)
    verdict = _script_run_verdict(word, args, toks, cwd) if word in INTERPRETERS else None
    if word in INTERPRETERS and verdict is None and not design_search:
        # 인터프리터는 '작업 폴더 안, 원격 main과 같은 스크립트 파일 하나 실행'(같은 언어 소스도 깨끗)으로 판명될 때만
        # 아래 기존 판정. 코드 옵션, 옵션 값 뒤 표준입력, 파일 인수 없음, 파이프 입력, 바뀐 형제 소스 등은 모두 확인.
        out.append(_finding("opaque", seg, confirm=True, verification=word == "awk",
                            reason="인터프리터 실행이 '추적·미수정 스크립트 파일 하나 실행' 형태가 아님 — 내용과 상관없이 확인"))
    elif verdict == "clean" and word not in SCRIPTERS | SHELLS:
        # php·lua·tclsh·Rscript·awk 등도 python·node와 같은 사유 — 같은 줄 쓰기가 있으면 _distrust_content가 뗀다
        # (SCRIPTERS는 아래에서, pwsh는 셸 분기에서 같은 판정으로 붙인다)
        out.append(_finding("opaque", seg, code="clean_script", reason="원격 main과 같은 스크립트 실행"))
    # wrappers → recurse into the inner command, decoding that shell's escapes
    if word in SHELLS:
        if word in ("pwsh", "powershell") and any(re.fullmatch(r"[-/](?:e|ec|en|enc|enco\w*)", a) for a in low):
            return out + [_finding("opaque", seg, confirm=True, reason="인코딩된 명령")]
        if word == "cmd":
            out += _cmd_variables(" ".join(args), seg)
        command, i, unsafe = _shell_options(word, args)
        if word in ("pwsh", "powershell") and command:
            # PowerShell 코드 문자열(-c/-Command)은 내용과 상관없이 확인 — 안쪽 명령도 아래에서 그대로 검사한다
            out.append(_finding("opaque", seg, confirm=True, reason="PowerShell에 코드 문자열을 넘겨 실행 — 내용과 상관없이 확인"))
        if unsafe:
            out.append(_finding("opaque", seg, reason="셸 옵션이 허용 목록 밖 — 초기화 파일·다른 입력을 실행할 수 있음"))
        if command and i < len(args):
            inner = " ".join(args[i:])
            if word in ("pwsh", "powershell"):
                inner = ps_escapes(inner)
            elif word == "cmd":  # %NAME% / !NAME! → ${NAME}: the $-variable rules below judge it
                inner = cmd_escapes(CMD_VAR.sub(lambda m: "${" + re.sub(r"\W", "_", m.group(2) or m.group(4)) + "}", inner))
            else:  # bash/sh: g\it pu\sh → git push
                inner = bash_escapes(inner)
            if depth >= 4:
                return out + [_finding("opaque", seg, reason="너무 깊게 감싼 명령")]
            return out + [_seen("shell-parsed", seg)] + classify_command(inner, cwd, root, depth + 1)
        # A deployment script requires approval even when run through a shell.
        if word in POSIX_SHELLS and i < len(args):
            script_findings = _deployment_script(args[i], args[i + 1:], seg, cwd, shell=True)
            if script_findings:
                return out + script_findings
    
        # 셸 스크립트도 같은 단일 판정: 허용 목록 스크립트라도 source로 읽힐 셸 소스가 바뀌었으면 확인
        extra_code = bool(args) and not args[0].startswith("-") and any(CODE_INPUT_OPTION.match(a) for a in args[1:])
        if args and not extra_code and _build_allowed(toks, cwd) and (word not in POSIX_SHELLS or _lang_tree_clean(word, cwd)):
            return out + [_seen("build", seg)]
        if word in POSIX_SHELLS and i == 0 and args and _reviewflow_collect(args[0], args[1:], cwd):
            return out + [_seen("build", seg)]
        if i == 0 and not command and not unsafe and _script_run_verdict(word, args, toks, cwd) == "clean":
            return out + [_finding("opaque", seg, code="clean_script", reason="원격 main과 같은 셸 스크립트 실행")]
        reads_stdin = not args or i >= len(args) or args[i] in STDIN_PATHS or "-s" in args
        return out + [_finding("opaque", seg, confirm=reads_stdin,
                               reason="추적·변경 여부를 확인하지 못한 셸 스크립트" if args else
                               "표준 입력으로 받은 셸 프로그램은 미리 알 수 없음")]

    # 코드 문자열 옵션(php -r, lua -e, osascript -e, Rscript -e, deno eval …)·표준 입력 프로그램 → 확인
    positional = [a for a in args if not a.startswith("-")]
    flags = CODE_STRING_FLAGS.get(word)
    if flags and any(flags.fullmatch(a) for a in args) or positional[:1] and positional[0].lower() in CODE_SUBCOMMANDS.get(word, ()):
        out.append(_finding("opaque", seg, confirm=True, reason="인터프리터에 코드 문자열을 넘겨 실행 — 내용과 상관없이 확인"))
    elif word in STDIN_INTERPRETERS and not script_stdin and (not positional or positional[0] in STDIN_PATHS) and (
            piped or positional[:1] and positional[0] != "-" or re.search(r"(?<![<\d&])<(?![<(&])", unquoted(seg))):
        out.append(_finding("opaque", seg, confirm=True, reason="표준 입력으로 받은 프로그램은 미리 알 수 없음"))

    if word in SCRIPTERS:
        i, module, body, script = 0, None, None, None
        while i < len(args):
            a = args[i]
            if a in PY_OPTS_WITH_ARG:
                i += 2
                continue
            if a == "-":  # python - / node -: 프로그램을 표준 입력에서 읽는다
                script = a
                break
            # perl·ruby 옵션 묶음: -e, -ne, -lne, -pe, -E — 다음 인수가 코드
            if word in ("perl", "ruby") and re.fullmatch(r"-[a-zA-Z0-9]*[eE]", a):
                body = " ".join(args[i + 1:]) if i + 1 < len(args) else ""
                break
            if a in ("--eval", "-p", "--print") and i + 1 < len(args):
                body = " ".join(args[i + 1:])
                break
            if a.startswith(("--eval=", "--print=")):
                body = " ".join([a.split("=", 1)[1], *args[i + 1:]])
                break
            # option clusters: -m am, -mam, -um am, -c "…", -c"…", -Bc "…", -ucCODE
            m = None if a.startswith("--") else re.match(r"^-([bBdEhiIOPqsSuvx]*?)([cem])(.*)$", a)
            if m:
                attached = m.group(3)
                if m.group(2) == "m":
                    module, margs = (attached, args[i + 1:]) if attached else ((args[i + 1], args[i + 2:]) if i + 1 < len(args) else (None, []))
                    margs = [x.lower() for x in margs]
                else:
                    body = " ".join([attached, *args[i + 1:]]) if attached else (" ".join(args[i + 1:]) if i + 1 < len(args) else None)
                break
            if not a.startswith("-"):
                if re.search(r"am[/\\](__main__|cli)\.py$", a) and "approve" in low:
                    out.append(_finding("approve", seg, reason="승인 기록은 사용자만"))  # 스크립트 경로 형태는 auto_gates도 사람 확인
                script = a
                break
            i += 1
        python = word in ("python", "python3", "py")
        # 프로그램을 표준 입력에서 읽는 실행기: echo … | python3 -, 모르는 프로그램 | node, perl /dev/stdin.
        # heredoc 본문(script_stdin)은 따로 검사하므로 제외한다.
        if module is None and body is None and (script is None or script in STDIN_PATHS) and not script_stdin and (
                piped or script in STDIN_PATHS - {"-"} or re.search(r"(?<![<\d&])<(?![<(&])", unquoted(seg))):
            out.append(_finding("opaque", seg, confirm=True, reason="표준 입력으로 받은 프로그램은 미리 알 수 없음"))
        if module:
            out.append(_seen(f"{_word(module)}:{(margs or [''])[0]}", seg))
        ok, reason = False, "자동 허용 목록 밖 스크립트 실행기"
        if module == "am" and "approve" in margs:
            gate = _approve_gate(margs)
            slug, ref = _approve_target(margs)
            out.append(_finding("approve", seg, reason="승인 기록은 사용자만", gate=gate, slug=slug, ref=ref, cwd=str(cwd)))
            # without a gate the approve finding already stops it; an auto_gates approve may run, so only our own am
            ok = gate is None or (python and _own_am(cwd))
            reason = _am_refusal(cwd) if python and not ok else AM_NOT_OWN
        elif body is not None:
            out.append(_seen("script", seg))
            out += _check_script(body, seg, cwd, root, python=python)
            out.append(_finding("opaque", seg, confirm=True, reason="인터프리터에 코드 문자열을 넘겨 실행 — 내용과 상관없이 확인"))
            reason = "인라인 Python 실행은 자동 허용 목록 밖" if python else "인라인 스크립트 실행은 자동 허용 목록 밖"
        elif module == "am":
            ok = python and _own_am(cwd)
            reason = _am_refusal(cwd) if python and not ok else AM_NOT_OWN
        elif module == "unittest":
            ok, reason = python and _build_allowed(toks, cwd), "unittest 인수가 허용 목록 밖이거나 작업 폴더의 unittest가 표준 모듈을 가림"
        elif module:
            reason = f"python -m {module}은 자동 허용 목록 밖(unittest만 허용)"
        elif python:
            # 스크립트 파일이 원격 main과 같아도 같은 레포의 .py가 바뀌었거나 새로 생겼으면 import로 바뀐 코드가 돈다
            ok = design_search or script_stdin or _build_allowed(toks, cwd) and (script is None or _lang_tree_clean(word, cwd))
            reason = "추적·변경 여부를 확인하지 못한 Python 스크립트"
            blockers = None if ok or not args else _sibling_blockers(args[0], cwd)
            if blockers:
                reason = (f"스크립트({args[0]})는 원격 main과 같지만, 같은 폴더의 파일이 원격 main과 달라 막음 — "
                          f"{', '.join(blockers[:5])}{' 외' if len(blockers) > 5 else ''} (python은 스크립트 폴더의 .py를 먼저 "
                          "import하므로 바뀐 파일이 표준 모듈을 가릴 수 있음). 원격 main에 합쳐지면 자동 허용, 그 전에는 사람 확인")
        elif args in (["-v"], ["--version"], ["-V"]):
            ok = True
        if ok and not module and body is None:
            # a heredoc program was read in full (_check_script), not trusted by a file's content
            out.append(_seen("stdin-script" if script_stdin and args in ([], ["-"]) else "build", seg))
        if not ok and (python or not trusted):
            # 래퍼·버전 이름 경로와 같은 단일 판정(_script_run_verdict): build(버전 확인 등)는 사유 없음, clean만 clean_script
            verdict = _script_run_verdict(word, args, toks, cwd) if module is None and body is None else None
            if verdict != "build":
                out.append(_finding("opaque", seg, reason=reason, code="clean_script" if verdict == "clean" else None))

    readonly = word in ("npm", "pnpm", "yarn", "bun") and _npm_readonly(args)  # before any git lookup
    allowed = not readonly and word in ("gradlew", "npm") and _build_allowed(toks, cwd)
    if (word == "gradlew" or word in ("npm", "pnpm", "yarn", "bun") and not readonly) and not allowed:
        f = _finding("opaque", seg, reason="허용 목록 밖 테스트·빌드 실행", code="unlisted_build")
        registered = _registered_test(toks, cwd, root)
        if registered:  # 등록된 테스트 명령의 부분 실행: 위험 신호는 등록된 명령 글자로만 본다
            f["risk_text"] = " ".join(registered)
        out.append(f)
    if readonly or allowed:
        out.append(_seen("build", seg))
    if word == "npm":
        sub, name = _npm_command(args)
        if re.search(r"deploy|release|publish|push", name, re.I):
            out.append(_gated("deploy", seg))
        keys = {"ci": NPM_INSTALL_HOOKS, "install": NPM_INSTALL_HOOKS}.get(sub, ("pre" + name, name, "post" + name) if name else ())
        if depth < 4 and keys:
            try:
                scripts = json.loads(_abs("package.json", cwd).read_text(encoding="utf-8")).get("scripts", {})
                for key in keys:
                    body = scripts.get(key)
                    if isinstance(body, str):
                        out.extend(classify_command(body, cwd, root, depth + 1, trusted=bool(allowed)))
            except (OSError, ValueError, AttributeError):
                pass
        elif depth >= 4:
            out.append(_finding("opaque", seg, reason="npm 스크립트 재귀를 확인할 수 없음"))

    # removing or moving a state file is forging it too
    if word in ("rm", "remove-item", "ri", "del", "erase", "unlink", "mv", "move", "move-item", "mi", "ren", "rename",
                "rename-item", "rni", "truncate", "clear-content", "clc"):
        if any(_is_state_file(a, cwd, root) or _holds_state_file(a, cwd, root) for a in args if not a.startswith("-")):
            out.append(_finding("forbidden", seg, reason="상태 파일·사용자 설정(config/guard.json)을 am 없이 지우거나 옮김(승인 위조 위험)"))
    # 사용자 전용 폴더(~/.config/agent-manager)의 파일·폴더를 지우거나 옮기거나 링크 원본으로 쓰면 확인(Codex 차단)
    # ln의 원본 쪽: 링크를 거쳐 나중에 쓰면 그 폴더 안 파일이 바뀐다(대상 쪽은 _write_targets가 본다)
    if word in ("rm", "remove-item", "ri", "del", "erase", "unlink", "mv", "move", "move-item", "mi", "ren", "rename",
                "rename-item", "rni", "truncate", "clear-content", "clc", "rmdir", "rd", "ln", "link", "shred"):
        if any(_is_user_config(a, cwd) for a in args if not a.startswith("-")):
            out.append(_finding("opaque", seg, confirm=True, reason=USER_CONFIG_REASON))
    # PowerShell 쓰기 cmdlet·기본 별칭: -Path·-LiteralPath·-Destination·-Target·-Value(-Name:값 포함)·위치 인수.
    # New-Item -ItemType SymbolicLink/HardLink/Junction의 -Target(-Value)이 사용자 폴더면 ln 원본과 같은 원칙
    if any(_is_user_config(p, cwd) for p in _ps_changed_paths(word, args)):
        out.append(_finding("opaque", seg, confirm=True, reason=USER_CONFIG_REASON))

    # deletes: recursive, or wildcard — single explicit files stay recoverable through git
    if word in ("rm", "remove-item", "ri", "del", "erase", "rd", "rmdir", "unlink"):
        recursive = any(re.match(r"^-[a-zA-Z]*[rR]", a) for a in args if not a.startswith("--")) or \
            any(a in ("--recursive", "-recurse", "/s") for a in low) or word in ("rd", "rmdir")
        targets = [a for a in args if not a.startswith("-") and not re.match(r"^/[sq]$", a, re.I)]
        wildcard = any(re.search(r"[*?]", t) for t in targets)
        if (recursive or wildcard) and not _delete_safe(targets, cwd):
            out.append(_gated("destructive_delete", seg))

    if word == "git":
        return out + _analyze_git(args, seg, cwd, root, depth, patch_body=patch_body)
    if word == "gh":
        return out + (_analyze_gh(args, seg, cwd) if args else [])

    out.extend(_deployment_script(toks[0], args, seg, cwd))
    if not any(f.get("gate") == "deploy" for f in out):
        # Explicit paths only: a bare check.sh is looked up through PATH.
        if re.search(r"[/\\]", toks[0]) and (
                _reviewflow_collect(toks[0], args, cwd) or
                toks[0].endswith(".py") and _clean_siblings(toks[0], cwd) or
                toks[0].endswith(".sh") and _clean_script(toks[0], cwd, ".sh")):
            out.append(_seen("build", seg))
            ctx["built"] = True

    # deploy / db / system / credentials
    if re.match(r"^(vercel|netlify deploy|fly deploy|flyctl deploy|firebase deploy|wrangler (deploy|publish)|railway up|docker push|kubectl (apply|delete|rollout)|eas (submit|update)|npm run deploy|pnpm (run )?deploy|yarn deploy)\b", joined, re.I):
        out.append(_gated("deploy", seg))
    if re.match(r"^(supabase db (push|reset)|prisma migrate (deploy|reset)|prisma db push)\b", joined, re.I) \
            or word in ("psql", "mysql", "sqlite3", "sqlcmd") and re.search(r"\b(drop\s+(table|database|schema)|truncate\s+table|delete\s+from|alter\s+table)\b", seg, re.I):
        out.append(_gated("db_change", seg))
    if (word in ("npm", "pnpm", "yarn", "bun") and any(a in ("-g", "--global", "global") for a in low)
            and any(a in ("i", "install", "add", "uninstall", "remove", "rm", "un", "update", "up", "link") for a in low)
            or word in ("set-executionpolicy", "setx", "icacls", "takeown")
            or word == "reg" and low[:1] in (["add"], ["delete"])
            or word in ("winget", "choco", "scoop") and low[:1] in (["install"], ["uninstall"])
            or word == "chmod" and "777" in args):
        # 패키지 설치는 승인 단위 = "<도구> <동작> <패키지>" (예: "winget install eclipseadoptium.temurin.21.jdk")
        pkgs = [a for a in low[1:] if not a.startswith("-")] if word in ("winget", "choco", "scoop", "npm", "pnpm", "yarn", "bun") else []
        verb = next((a for a in low if not a.startswith("-") and a != "global"), "")
        ref = f"{word} {verb} {' '.join(pkgs)}" if len(pkgs) == 1 and SUBST not in pkgs[0] else None
        out.append(_gated("system_permission", seg, ref=ref))
    if word in ("cat", "type", "less", "more", "head", "tail", "get-content", "gc", "source", "bat") and any(
            re.search(r"(^|[/\\])\.env(\.(?!example$)[\w.]+)?$", a) for a in args):
        out.append(_gated("credentials", seg))
    # default ask: only known commands, the analysed launchers above, an allowlisted runner, or a gated command
    # (the approval is the check) run without a person
    capture = None if trusted else _headless_capture(word, toks, seg, cwd, root)
    if capture is not None:
        out += capture
        out.append(_seen("capture", seg))
    adb = None if trusted else _adb_run(word, toks, seg, cwd, root)
    if adb is False:
        out.append(_finding("opaque", seg, reason="에뮬레이터 대상 adb 허용 형태 밖(실제 기기·원격 연결·push·root·reboot·"
                                                 "목록 밖 셸 명령·작업 폴더 밖 파일 등) — 사람 확인"))
    elif adb is not None:
        out += adb
        out.append(_seen("adb", seg))
    # findstr(윈도우의 grep)은 파이프 뒤 읽기 필터로만 — `adb logcat -d | findstr FATAL`
    filtered = word == "findstr" and piped and _findstr_filter(args)
    if filtered:
        out.append(_seen("filter", seg))
    explained = word in KNOWN or word in SHELLS or word in SCRIPTERS or word in ("npm", "pnpm", "yarn", "bun", "gradlew") \
        or ctx.get("built") or capture is not None or adb is not None or filtered \
        or any(f["kind"] in ("gated", "forbidden", "approve") for f in out)
    if not explained and not trusted:
        # PATH의 프로그램(pytest·make …)만 낮은 위험 — 경로로 부른 로컬 파일(./x.sh)은 내용을 모르므로 확인
        local = re.search(r"[/\\]", toks[0]) is not None
        out.append(_finding("opaque", seg, reason=f"자동 허용 목록에 없는 프로그램·스크립트 실행({word})",
                            code=None if local else "unknown_program"))
    elif word in KNOWN and not any(f["kind"] == "opaque" for f in out):
        out.append(_seen("known", seg))
    return out


# cmd expands %NAME% (also %NAME:~0,4% / %NAME:a=b%) and, with delayed expansion, !NAME! before the command runs
CMD_VAR = re.compile(r"%(([A-Za-z_][\w.()#@{}\[\]~-]*)(?::[^%]*)?)%|!(([A-Za-z_][\w.()#@{}\[\]~-]*)(?::[^!]*)?)!")


def _cmd_variables(text, seg):
    """cmd /c …: a secret variable expanded anywhere → deny; a % that is not a plain %NAME% → ask; `set` without
    a value lists variables (set API → every API… value) → deny."""
    out = []
    names = [m.group(2) or m.group(4) for m in CMD_VAR.finditer(text)]
    secrets = [n for n in names if SECRET_NAME.search(n)]
    if secrets:
        out.append(_finding("forbidden", seg, reason=f"인증정보 노출(cmd 변수 {', '.join(dict.fromkeys(secrets))} 확장)"))
    if re.search(r"[%!]", CMD_VAR.sub("", text)):
        out.append(_finding("opaque", seg, reason="cmd의 % 변수 확장을 해석할 수 없음"))
    for part in split_commands(cmd_escapes(text)):
        words = [t.lower() for t in tokens(part)]
        while words and words[0].startswith("/"):  # /v:on /d /c
            words = words[1:]
        if words[:1] == ["set"] and not any("=" in w for w in words[1:]):
            out.append(_finding("forbidden", seg, reason="인증정보 노출(cmd set으로 환경 변수 출력)"))
    return out


def _approve_gate(margs):
    """`am approve [--ref R] [--note N] <slug> <gate>` → gate; None for any other shape (then a person decides)."""
    if not margs or margs[0] != "approve":
        return None
    pos, i = [], 1
    while i < len(margs):
        a = margs[i]
        if a in ("--ref", "--note") and i + 1 < len(margs):
            i += 2
            continue
        if not a.startswith(("--ref=", "--note=")):
            if a.startswith("-"):
                return None
            pos.append(a)
        i += 1
    return pos[1] if len(pos) == 2 and pos[1] in S.GATES else None


def _approve_target(margs):
    """`am approve … <slug> <gate> --ref R` → (slug, ref). 인수는 소문자로 들어온다 — PR 번호는 PR#n으로 되돌린다."""
    pos, ref, i = [], None, 1
    while i < len(margs):
        a = margs[i]
        if a in ("--ref", "--note") and i + 1 < len(margs):
            ref = margs[i + 1] if a == "--ref" else ref
            i += 2
            continue
        if a.startswith("--ref="):
            ref = a.split("=", 1)[1]
        elif not a.startswith("-"):
            pos.append(a)
        i += 1
    num = S._pr_number(ref)
    return (pos[0] if pos else None), (S.pr_ref(num) if num else ref)


def _approve_runs_unasked(f, auto):
    """auto_gates 항목의 am approve는 확인 없이 기록된다 — 단 merge_main은 그 PR이 자동 병합 조건(merge_auto_ok)일 때만.
    🟢가 아닌 PR의 병합 승인은 사람이 확인하고, 그 기록은 auto가 아닌 진짜 승인으로 남는다(cmd_approve)."""
    if f.get("gate") not in auto:
        return False
    if f["gate"] != "merge_main":
        return True
    try:
        p = S.load(f.get("slug") or "", f.get("cwd"))
    except (S.StateError, OSError, ValueError):
        return False
    return S.merge_auto_ok(p, f.get("ref"), f.get("cwd"))


def _own_am(cwd):
    """python -m am runs ./am: allowed only when that is this manager's own package (the guard's code),
    or the am of another work tree (git worktree) of the same repository that git tracks unmodified —
    the user runs the manager from several worktrees at once (2026-12-02~04). Its am reads and writes that folder's state."""
    if _norm(Path(cwd) / "am") == _norm(_guard_home() / "am"):
        return True
    return _cached(("sibling-am", str(cwd)), lambda: _sibling_am(cwd))[0]


AM_NOT_OWN = "이 매니저 레포의 am이 아닌 am 모듈 실행"
AM_NOT_MAIN = "이 폴더의 am이 main과 다릅니다 — main의 am을 반영하세요"


def _am_refusal(cwd):
    """python -m am이 막힌 사유 — 다른 매니저 작업 폴더의 깨끗한 am이 신뢰 기준과 다르면 반영하라는 안내."""
    if _own_am(cwd):
        return AM_NOT_OWN
    return _cached(("sibling-am", str(cwd)), lambda: _sibling_am(cwd))[1] or AM_NOT_OWN


def _sibling_am(cwd):
    """→ (허용, 막힌 사유 또는 None). 같은 저장소의 다른 매니저 작업 폴더의 am은 다음을 모두 만족할 때만 믿는다(PR #37 검수 1):
    git이 아는 worktree(.git 파일만 맞춘 가짜 폴더 아님)이고 등록 기록(.am/local.json)이 있는 매니저 폴더의 맨 위,
    am이 추적·미수정, 그리고 그 폴더 HEAD의 am 트리가 신뢰 기준 — 가드 위치 HEAD의 am 또는 믿을 수 있는 원격 main(BASELINE_REF)의 am —
    과 같을 것. 개발 브랜치에 커밋된(리뷰 안 된) am이나 예전 am이 python -m am·auto_gates 범위의 am approve로 돌지 않게."""
    home = _guard_home()
    top, common = _git_dirs(cwd)
    mine = _git_dirs(home)[1]
    package = Path(cwd) / "am"
    # ./am이 그 작업 폴더 맨 위의 진짜 폴더이고, 가드 자신의 레포와 같은 저장소(같은 git 공통 폴더)
    if not top or not common or not mine or not _same_path(top, cwd) or not _same_path(common, mine) \
            or package.is_symlink() or not (package / "__init__.py").is_file():
        return False, None
    # git worktree 목록에 있는 매니저 폴더이고 등록 기록이 있을 것
    if not any(_same_path(r, top) for r in _manager_roots(home)) or not S.local_file(top).is_file():
        return False, None
    # 모든 파일이 추적되고 숨김 표시(assume-unchanged h·skip-worktree S) 없이 H, 작업 트리·인덱스 변경과 추적 안 된 파일 없음
    listed = _run(top, ("ls-files", "-v", "-z", "--", "am"))
    status = _run(top, ("status", "--porcelain", "-z", "--untracked-files=all", "--", "am"))
    if listed is None or listed.returncode or status is None or status.returncode or status.stdout:
        return False, None
    entries = [e for e in listed.stdout.decode("utf-8", "replace").split("\0") if e]
    if not entries or not all(e.startswith("H ") for e in entries):
        return False, None
    # 그 폴더 HEAD의 am 트리 = 가드 위치 HEAD의 am 트리 또는 믿을 수 있는 원격 main의 am 트리
    theirs = _git(top, NO_REPLACE, "rev-parse", "--verify", "-q", "HEAD:am")
    trusted = {_git(home, NO_REPLACE, "rev-parse", "--verify", "-q", "HEAD:am")}
    base = _baseline(home)
    if base:
        trusted.add(_git(home, NO_REPLACE, "rev-parse", "--verify", "-q", base + ":am"))
    if theirs and theirs in trusted:
        return True, None
    return False, AM_NOT_MAIN


def _rejoin(toks):
    """Tokens → one command line that tokens() reads back the same; None when a token holds both quote kinds."""
    out = []
    for t in toks:
        if "'" not in t:
            out.append("'" + t + "'")
        elif '"' not in t:
            out.append('"' + t + '"')
        else:
            return None
    return " ".join(out)


def _analyze_find(args, seg, cwd, root, depth, trusted):
    """find … -exec/-execdir/-ok/-okdir <cmd> {} ; — the command is analysed, and runs on files nobody has listed,
    so only reading commands go without a person. -delete deletes; -fprint* write files."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-exec", "-execdir", "-ok", "-okdir"):
            j = i + 1
            while j < len(args) and args[j] not in (";", "+"):
                j += 1
            inner = [t for t in args[i + 1:j] if t != "{}"]
            line = _rejoin(inner) if inner else None
            if line is None or depth >= 4:
                out.append(_finding("opaque", seg, reason="find -exec 명령을 해석할 수 없음"))
            else:
                if _word(inner[0]) not in STDIN_ARGS_SAFE:
                    out.append(_finding("opaque", seg, confirm=True, reason="find -exec가 미리 모르는 파일들로 명령 실행 — 읽기 명령만 자동 허용"))
                out += analyze(line, cwd, root, depth + 1, trusted=trusted)
            i = j
        elif a == "-delete":
            out.append(_gated("destructive_delete", seg))
        elif a in ("-fprint", "-fprint0", "-fprintf", "-fls") and i + 1 < len(args):
            out += classify_file("Write", args[i + 1], cwd, root, via=seg)
        i += 1
    return out


def _is_state_file(path, cwd, root=None):
    """projects/*/project.json, .am/ and the user's config/guard.json (auto_gates) — written only by am or the user."""
    root = Path(root or S.ROOT)
    p = _abs(path, cwd)
    top = Path(_top(cwd))
    # 이 스위치는 사용자만 수정한다. 디렉터리 삭제와 심볼릭 링크도 같은 보호를 적용한다.
    # macOS·Windows 파일 시스템은 대소문자를 구분하지 않는다 → Guard.JSON·CONFIG/도 같은 파일로 본다.
    # _abs가 ./·..를, _norm이 구분자·심볼릭 링크를 정규화한 뒤 casefold로 비교한다.
    target = _norm(p).casefold()
    for config in (root / "config/guard.json", top / "config/guard.json"):
        protected = _norm(config).casefold()
        if target == protected or protected.startswith(target + os.sep):
            return True
    # Preserve lexical names inside the repo while tolerating OS aliases of the
    # repo root itself (/var and /private/var on macOS).
    lexical_top = next((a for a in p.parents if _norm(a) == _norm(top)), top)
    specs = lexical_top / ".am" / "specs"
    # state.py reads .am/local.json and projects/*/project.json, never specs.
    # Resolve before exempting: ../ and symlinks cannot reach state/approvals.
    canonical_specs = Path(os.path.realpath(top)) / ".am" / "specs"
    try:
        lexical_parts = p.relative_to(specs).parts
    except ValueError:
        lexical_parts = ()
    if (_norm(specs) == os.path.normcase(str(canonical_specs)) and _under(p, specs)
            and lexical_parts and _norm(p) != _norm(specs) and _under(p, _top(cwd))):
        parts = Path(os.path.relpath(os.path.realpath(p), os.path.realpath(specs))).parts
        if not any(part.lower() in {".am", ".git", "project.json", "local.json"} for part in (*parts, *lexical_parts)):
            return False
    return _under(p, root) and (p.name.lower() == "project.json" and _under(p, root / "projects") or _under(p, root / ".am")) \
        or re.search(r"(^|[/\\])projects[/\\][^/\\]+[/\\]project\.json$|(^|[/\\])\.am[/\\]", str(p), re.I) is not None


def _holds_state_file(path, cwd, root=None):
    """A folder (or wildcard) whose removal takes a state file with it: rm -rf config, rm -rf projects/app, rm config/*."""
    root = Path(root or S.ROOT)
    wild = re.search(r"[*?\[]", path)
    if wild:  # config/gu* → config, * → the current folder
        path = path[:wild.start()]
        path = path if not path or path.endswith(("/", "\\")) else os.path.dirname(path)
    p = _abs(path or ".", cwd)
    for r in _registered_roots(root):  # 같은 저장소의 다른 매니저 작업 폴더(등록 기록 있는 곳)의 상태도 같은 보호
        r = Path(r)
        if any(_under(x, p) for x in (S.guard_config_file(r), r / ".am", r / "projects")):
            return True
        projects = r / "projects"
        if _under(p, projects) and len(Path(_rel(p, projects)).parts) == 1:  # projects/<slug>
            return True
    return False


def _is_user_config(path, cwd, *, include_parents=True):
    """The user-only folder ~/.config/agent-manager (guard.json·home 가드 위치 기록·감사 로그): a path inside it, the
    folder itself, or a folder (or wildcard) that holds it. ~·절대·상대·심볼릭 링크·..를 실제 경로로 정규화하고 대소문자
    무시로 비교한다. 글롭(* ? [)은 확정할 수 없으므로 글롭 앞 폴더까지로 넓혀 보수적으로 본다."""
    path = str(path).replace("\\", "/")  # PowerShell·cmd 구분자도 같은 경로로(보수적으로)
    # home을 가리키는 변수 표기($HOME·${HOME}·$env:USERPROFILE·$env:HOME·%USERPROFILE%)는 ~로 본다
    path = re.sub(r"^(?:\$\{?HOME\}?|\$env:(?:USERPROFILE|HOME)|%USERPROFILE%|%HOME%)(?=/|$)", "~", path, flags=re.I)
    wild = re.search(r"[*?\[]", path)
    if wild:  # ~/.config/agent-mana*/x → ~/.config (그 아래 어디든 될 수 있음)
        path = path[:wild.start()]
        path = path if not path or path.endswith(("/", "\\")) else os.path.dirname(path)
    target = _norm(_abs(path or ".", cwd)).casefold()
    folder = _norm(S.user_guard_file().parent).casefold()
    if not include_parents:
        return target == folder or target.startswith(folder + os.sep)
    return target == folder or target.startswith(folder + os.sep) or folder.startswith(target + os.sep)


USER_CONFIG_REASON = ("사용자 전용 가드 폴더(~/.config/agent-manager — guard.json 설정·home 가드 위치)를 바꾸거나 지움"
                      " — 지워지면 가드가 꺼질 수 있어 사용자만 직접")


def _tree_holds_state(sub, where, cwd, root=None):
    """The git work tree a working-tree-rewriting command acts on holds state files (projects/*/project.json,
    .am/ — the manager repo). Such a command can roll back approvals, so auto_gates never covers it.
    (The user's guard setting lives outside every repo, so git cannot touch it — this is not its protection.)"""
    if sub in ("branch", "worktree", "update-ref"):
        return False  # refs·다른 작업 폴더만 지운다 — 이 작업 트리의 파일은 그대로
    top = _top(where)
    return bool(top) and _holds_state_file(top, cwd, root)


def _discards_tree(sub, sargs):
    """git commands (not otherwise gated) that throw away uncommitted working-tree changes wholesale."""
    if sub == "stash":
        return not sargs or sargs[0] in ("push", "save", "create") or sargs[0].startswith("-")
    if sub == "reset":
        return any(a in ("--merge", "--keep") for a in sargs)
    if sub in ("checkout", "switch"):
        return any(a in ("-f", "--force", "--discard-changes") for a in sargs)
    return False


def _rewrites_refs(sub, sargs, gargs):
    """Commands that can move refs/remotes/origin/main or change what "origin" is — the build allowlist's baseline."""
    low = [a.lower() for a in sargs]
    pos = [a for a in sargs if not a.startswith("-")]
    if any(re.match(r"-c(?:remote|url)\.|(?:remote|url)\.", a, re.I) for a in gargs if not a.startswith("--")) or \
            any(a.lower().startswith(("--config-env=remote.", "--config-env=url.")) for a in gargs):
        return True  # git -c remote.origin.url=… / -c url.<x>.insteadOf=…
    if sub == "update-ref":
        return True
    if sub == "replace":
        return bool(sargs) and low[:1] not in (["-l"], ["--list"])
    if sub == "symbolic-ref":
        return len(pos) >= 2 or "-d" in low or "--delete" in low
    if sub == "remote":
        return bool(pos) and pos[0].lower() in ("add", "set-url", "rename", "remove", "rm", "set-head", "set-branches")
    if sub == "config":
        keys = [a.lower() for a in pos]
        if keys[:1] in (["set"], ["unset"], ["rename-section"], ["remove-section"], ["edit"]):
            return keys[0] == "edit" or any(k.startswith(("remote.", "url.")) for k in keys[1:])
        reading = any(a in ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l") for a in low)
        writing = any(a in ("--unset", "--unset-all", "--add", "--replace-all", "--rename-section", "--remove-section") for a in low) \
            or len(pos) >= 2 and not reading
        return "-e" in low or "--edit" in low or writing and any(k.startswith(("remote.", "url.")) for k in keys)
    if sub in ("fetch", "pull"):
        if any(a in ("--refmap", "--upload-pack", "-u", "--update-head-ok") or a.startswith(("--refmap=", "--upload-pack=")) for a in low):
            return True
        return any(":" in a for a in pos) or bool(pos) and re.search(r"^\.$|://|@|^[./\\~]|^[A-Za-z]:", pos[0]) is not None
    if sub == "push":
        return pos[:1] == ["."] or any(re.search(r"(^|:)\+?refs/remotes/", a) for a in pos)
    return False


def _git_options(sub, sargs, seg, cwd, where, root):
    """Options of one git subcommand → findings. Reading subcommands accept only listed options (GIT_READ_OPTS);
    every other subcommand must not use an option that runs a program (GIT_EXEC_LONG, abbreviations included).
    Output files (--output, -o, --output-directory, config --file, bundle create <file>) are parsed and judged like
    any other write: state file → deny, .git/ inside → ask, outside the work folder → deny."""
    pos = [a for a in sargs if not a.startswith("-")]
    mode = pos[0].lower() if pos else ""
    spec = GIT_READ_OPTS.get(sub)
    if sub in GIT_READ_MODES and mode not in GIT_READ_MODES[sub]:
        spec = None
    out_long, out_short = ({"output": "file"} if sub in GIT_DIFF_OUTPUT else {}), {}
    if sub == "format-patch":
        out_long["output-directory"], out_short = "dir", {"o": "dir"}
    elif sub == "archive":
        out_long, out_short = {"output": "file"}, {"o": "file"}
    elif sub == "config":
        out_long, out_short = {"file": "file"}, {"f": "file"}
    bad, targets, i = [], [], 0
    while i < len(sargs):
        a, nxt = sargs[i], (sargs[i + 1] if i + 1 < len(sargs) else None)
        i += 1
        if a in ("--", "--end-of-options"):
            break
        if not a.startswith("-") or a == "-" or re.fullmatch(r"-\d+", a):
            continue
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if name in out_long:
                if not eq:
                    val, i = nxt, i + 1
                targets.append((out_long[name], val))
            elif sub in ("merge", "pull", "rebase", "cherry-pick", "revert") and len(name) >= 3 and "strategy".startswith(name):
                if not eq:
                    val, i = nxt, i + 1
                if (val or "").lower() not in GIT_STRATEGIES:
                    bad.append(a)  # -s <name> runs git-merge-<name> from PATH
            elif spec is not None:
                if not (name in spec[0] or name.startswith("no-") and name[3:] in spec[0]):
                    bad.append(a)
            elif any(d == "--" + name or len(name) >= 2 and d.startswith("--" + name) for d in GIT_EXEC_LONG):
                bad.append(a)
            continue
        letters = a[1:]
        if spec is None:
            if sub in ("merge", "pull", "rebase") and "s" in letters:
                val = letters[1:] if letters[0] == "s" else None
                if letters == "s":
                    val, i = nxt, i + 1
                if (val or "").lower() not in GIT_STRATEGIES:
                    bad.append(a)
            if any(c in GIT_EXEC_SHORT.get(sub, "") for c in letters):
                bad.append(a)
            continue
        noarg, optarg, reqarg = spec[1:]
        for j, c in enumerate(letters):
            if c in out_short:
                val = letters[j + 1:]
                if not val:
                    val, i = nxt, i + 1
                targets.append((out_short[c], val))
                break
            if c in reqarg or c in optarg:
                break  # the rest of the cluster is its value
            if c not in noarg and not c.isdigit():
                bad.append(a)
                break
    out = []
    if bad:
        out.append(_finding("opaque", seg, reason=f"git {sub}의 옵션({', '.join(bad)})은 자동 허용 목록 밖 — 프로그램을 실행하거나 파일을 쓸 수 있음"))
    if sub == "config" and (mode in ("get", "list") or any(a in ("-l", "--list") or a.startswith("--get") for a in sargs)):
        targets = []  # git config --file X --get … only reads X
    if sub == "bundle" and mode == "create":
        rest = [a for a in sargs[sargs.index(pos[0]) + 1:] if not a.startswith("-")]
        targets.append(("file", rest[0] if rest else None))
    if sub == "format-patch" and not any(k == "dir" for k, _ in targets) and "--stdout" not in sargs:
        targets.append(("dir", "."))  # 0001-….patch files in the current folder
    for kind, val in targets:
        if not val or "$" in val or SUBST in val:
            out.append(_finding("opaque", seg, reason=f"git {sub}의 출력 파일 위치를 미리 알 수 없음"))
            continue
        path = _abs(val, where) / "0001.patch" if kind == "dir" else _abs(val, where)
        out += classify_file("Write", str(path), cwd, root, via=seg)
    return out


def _git_external_program(sub, sargs):
    """git 하위 명령 옵션 중 외부 프로그램을 실행하는 것: grep -O[pager](짧은 옵션 묶음 -nOcat 포함)·
    --open-files-in-pager[=…], diff·log·show 등의 --ext-diff·--textconv, difftool·mergetool의 --extcmd·-x."""
    for i, a in enumerate(sargs):
        if a == "--":
            break
        if a.startswith(("--ext-diff", "--textconv", "--extcmd")) or a.startswith("--open-files-in-pager"):
            return True
        m = re.fullmatch(r"-([A-Za-z0-9]*?)O.*", a, re.S) if sub == "grep" else None
        if m and not re.search(r"[efABCm]", m.group(1)):  # -eOpen 같은 값 붙은 옵션은 제외
            return True
        if sub in ("difftool", "mergetool") and re.fullmatch(r"-[A-Za-z]*x.*", a, re.S):
            return True
    return False


def _analyze_git(args, seg, cwd, root, depth, patch_body=None):
    out, where, rest = [], cwd, list(args)
    while rest and rest[0].startswith("-"):
        opt = rest.pop(0)
        name, _, val = opt.partition("=")
        if opt.startswith("-C") and len(opt) > 2:  # git -C<dir> (attached)
            name, val = "-C", opt[2:]
        elif opt.startswith("-c") and len(opt) > 2 and not opt.startswith("--"):
            name, val = "-c", opt[2:]
        elif name in GIT_GLOBAL_WITH_ARG and not val and rest:
            val = rest.pop(0)
        if name == "-C":
            where = str(_abs(val, where))
        elif name in ("--git-dir", "--work-tree"):
            d = _abs(val, where)
            where = str(d.parent if d.name == ".git" else d)
        if name in ("-c", "--config-env"):
            key = val.split("=", 1)[0].lower()
            if key.startswith("alias."):
                return out + [_finding("opaque", seg, confirm=True, reason="명령 안에서 git 별칭을 새로 정의")]
            if key in ("core.hookspath", "core.sshcommand", "core.fsmonitor", "core.editor", "core.pager", "credential.helper") \
                    or key.startswith(("filter.", "diff.", "merge.")) and key.endswith((".clean", ".smudge", ".textconv", ".driver", ".command")):
                return out + [_finding("forbidden", seg, reason=f"git 설정({key})으로 훅·검사를 바꾸거나 명령을 끼워 넣음")]
            if not GIT_SAFE_CONFIG.match(key):
                # 허용 목록 밖 설정은 셸 명령을 끼워 넣을 수 있다(core.askPass·gpg.program·diff.external·'!…' 값)
                out.append(_finding("opaque", seg, confirm=True, reason=f"git 설정({key})이 실행 동작을 바꿀 수 있음"))
        if name == "--exec-path" and val:
            out.append(_finding("opaque", seg, reason="git 보조 프로그램 폴더를 바꿈"))
        elif name not in GIT_GLOBAL_OK:
            out.append(_finding("opaque", seg, reason=f"git 앞 옵션({opt})은 자동 허용 목록 밖"))
    if not rest:
        return out
    sub, sargs = rest[0].lower(), rest[1:]
    out.append(_seen(f"git:{sub}", seg))
    if sub in {"apply", "am"}:
        out += _git_patch_inputs(sargs, seg, where, root, patch_body, scope_cwd=cwd, mail=sub == "am")
    if sub == "submodule" and "foreach" in sargs or sub == "bisect" and sargs[:1] == ["run"] \
            or sub == "rebase" and any(a in ("-x", "--exec") or a.startswith(("--exec=", "-x")) for a in sargs) \
            or sub in ("clone", "init") and any(a in ("-u", "--upload-pack", "-c", "--config", "--template") or
                                                a.startswith(("--upload-pack=", "--config=", "--template=")) for a in sargs):
        out.append(_finding("opaque", seg, confirm=True, reason=f"git {sub}이 다른 명령·훅을 실행"))
    if _git_external_program(sub, sargs):
        out.append(_finding("opaque", seg, confirm=True, reason=f"git {sub}의 옵션이 외부 프로그램(pager·diff 도구·textconv)을 실행"))
    if sub == "config" and not _rewrites_refs(sub, sargs, []):
        keys = [a.lower() for a in sargs if not a.startswith("-")]
        keys = keys[1:] if keys[:1] in (["set"], ["unset"], ["get"]) else keys
        reading = any(a in ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l") for a in sargs) \
            or sargs[:1] == ["get"] or len(keys) < 2 and not any(a.startswith(("--unset", "--add", "--replace", "--rename", "--remove")) for a in sargs)
        if not reading and keys and not GIT_SAFE_CONFIG.match(keys[0]):
            out.append(_finding("opaque", seg, confirm=True, reason=f"git 설정({keys[0]})이 실행 동작을 바꿀 수 있음"))
    if sub in GIT_RUNS_HOOKS and not _hooks_clean(where):
        out.append(_finding("opaque", seg, reason="작업 폴더 안 훅 폴더(core.hooksPath)의 훅이 원격 main과 다름"))
    elif sub in GIT_RUNS_HOOKS and _git(where, "config", "--get", "core.hookspath"):
        out.append(_seen("trust:hooks", seg))  # the hooks were trusted by their content
    if sub == "update-index" or sub == "config" and any(re.match(r"(?:filter|diff)\.", a, re.I) for a in sargs):
        out.append(_finding("opaque", seg, reason="Git 파일 변경 검사를 바꿀 수 있는 명령"))
    if _rewrites_refs(sub, sargs, args[:len(args) - len(rest)]):
        out.append(_finding("opaque", seg, reason="기준 브랜치(원격 추적 ref)·원격 주소를 바꿀 수 있는 명령"))
    if sub in ("commit", "push", "merge", "rebase", "am", "cherry-pick", "revert") and (
            any(a in ("--no-verify", "--no-gpg-sign") for a in sargs) or sub == "commit" and _short_flag(sargs, "n")):
        out.append(_finding("forbidden", seg, reason="검증 단계 우회"))
    if sub in GIT_REWRITES_FILES and any(_is_state_file(a, where, root) for a in sargs if not a.startswith("-")):
        out.append(_finding("forbidden", seg, reason="상태 파일을 am 없이 지우거나 옮김(승인 위조 위험)"))
    if SUBST in sub or sub.startswith("$"):
        return out + [_finding("opaque", seg, confirm=True, reason="git 하위 명령을 미리 알 수 없음")]
    if sub not in GIT_BUILTINS:
        alias = _git(where, "config", "--get", f"alias.{sub}")
        if alias:
            if alias.startswith("!") or depth >= 4:
                return out + [_finding("opaque", seg, confirm=True, reason=f"git 별칭 '{sub}'이 셸 명령을 실행")]
            return out + classify_command("git " + alias + " " + " ".join(sargs), where, root, depth + 1)
        if not re.fullmatch(r"-.*", sub):  # git-<sub> on PATH: an unknown program
            return out + [_finding("opaque", seg, reason=f"알 수 없는 git 하위 명령({sub}) — 외부 프로그램일 수 있음")]
    else:
        out += _git_options(sub, sargs, seg, cwd, where, root)
    # 다른 저장소 변경: 관리 대상이 아니면 금지. 관리 중인 프로젝트면 아래 판정이 그 프로젝트(where)의 승인 기록으로 한다
    if _norm(where) != _norm(cwd) and sub in GIT_MUTATING and not _under(_top(where), _top(cwd)) \
            and not resolve_project(where, root):
        out.append(_finding("forbidden", seg, reason=f"다른 저장소({where})를 변경 — 관련 없는 프로젝트 수정 금지"))
    if sub == "push":
        out += _push(sargs, seg, where)
    elif sub == "merge" and _git(where, "branch", "--show-current") in MAIN:
        out.append(_gated("merge_main", seg, where=where, what="merge_local"))
    elif sub == "reset" and "--hard" in sargs or sub == "clean" and any(re.match(r"^-\w*f", a) for a in sargs) \
            or sub == "branch" and any(a in ("-D", "--delete", "-d") for a in sargs) \
            or sub == "worktree" and sargs[:1] == ["remove"] \
            or sub == "checkout" and "--" in sargs and "." in sargs \
            or sub == "update-ref" and "-d" in sargs:
        out.append(_gated("destructive_delete", seg, where=where, protected=_tree_holds_state(sub, where, cwd, root)))
    elif _discards_tree(sub, sargs) and _tree_holds_state(sub, where, cwd, root):
        # git stash·checkout -f·switch --discard-changes·reset --merge/--keep: 커밋 안 한 상태 파일 변경(승인 기록)을 되돌린다
        out.append(_gated("destructive_delete", seg, where=where, protected=True))
    elif sub == "config" and any(a in ("--global", "--system") for a in sargs) and not any(
            a in ("--get", "--list", "-l", "--get-all", "--get-regexp") for a in sargs):
        out.append(_gated("system_permission", seg))
    return out


def _hooks_clean(where):
    """core.hooksPath inside this work tree (husky, .githooks): its hooks run on commit/push — they must equal the
    trusted remote main. Hooks outside the work tree are the user's own setup."""
    hooks = _git(where, "config", "--get", "core.hookspath")
    top = _repo_top(where)
    if not hooks or not top:
        return True
    d = _abs(hooks, top)
    if not _under(d, top):
        return True
    rel = _rel(d, top)
    if rel == "." or _git(top, "ls-files", "--others", "-z", "--", rel):
        return False
    listed = _git(top, "ls-files", "-v", "-z", "--", rel)
    flags = {e[2:]: e[0] for e in listed.split("\0") if len(e) > 2}
    return _clean_paths(top, flags, flags)


GH_GROUPS = {"pr", "issue", "repo", "api", "run", "workflow", "release", "search", "status", "label", "browse", "auth",
             "cache", "help", "version", "--version", "--help", "-h"}


def _analyze_gh(args, seg, cwd):
    args = _cut_comment(args, seg)  # 셸이 실제로 실행하는 인수 기준 (주석 뒤의 PR 번호·고정 커밋은 없는 것)
    out, repo, hostname, rest, i = [], None, None, [], 0
    while i < len(args):  # -R/--repo can appear before or after the subcommand
        a = args[i]
        name, _, val = a.partition("=")
        if a.startswith("-R") and len(a) > 2:  # gh -Rme/other (attached)
            name, val = "-R", a[2:]
        if name in GH_GLOBAL_WITH_ARG:
            if not val and i + 1 < len(args):
                val = args[i + 1]
                i += 1
            if name in ("-R", "--repo"):
                repo = val
            else:
                hostname = val
        else:
            rest.append(a)
        i += 1
    low = [a.lower() for a in rest]
    pos = [a for a in low if not a.startswith("-")]
    out.append(_seen("gh:" + ".".join(pos[:2]), seg))
    if any(SUBST in a for a in pos[:2]):
        return [_finding("opaque", seg, reason="gh 하위 명령을 미리 알 수 없음")]
    if pos[:2] == ["auth", "token"]:
        return [_finding("forbidden", seg, reason="인증정보 노출")]
    if pos and (pos[0] not in GH_GROUPS or pos[0] == "auth" and pos[1:2] != ["status"]):
        out.append(_finding("opaque", seg, reason=f"gh {pos[0]}은 자동 허용 목록 밖(확장·별칭·인증 설정일 수 있음)"))
    if pos[:2] == ["repo", "create"]:
        # 승인 단위 = 만들 저장소 이름. 아직 로컬에 없으니 decide()가 그 이름을 예정한 프로젝트(am set --repo)에서 승인을 찾는다
        name = next((a for a in rest[rest.index("create") + 1:] if not a.startswith("-")), None) if "create" in rest else None
        out.append(_gated("repo_create", seg, ref=name.lower() if name else None))
    elif pos[:2] == ["repo", "edit"] and any(a.startswith("--visibility") for a in low):
        out.append(_gated("repo_create", seg, what="repo_visibility", repo=repo or (pos[2] if len(pos) > 2 else None)))
    elif pos[:2] == ["repo", "delete"]:
        out.append(_gated("destructive_delete", seg, what="repo_delete", repo=repo or (pos[2] if len(pos) > 2 else None)))
    elif pos[:2] == ["pr", "merge"]:
        # PR 번호는 옵션 값(--subject 4)을 건너뛴 위치 인수에서 — 자동 병합 형태 판정과 같은 함수(T20 12)
        start = next(k for k, a in enumerate(low) if a == "merge") + 1
        num, url_repo = _pr_merge_target(rest[start:])
        repo = repo or url_repo
        f = _gated("merge_main", seg, ref=S.pr_ref(num) if num else None, repo=repo)
        f["match_head"] = _strict_pr_merge(rest, repo, hostname)  # 자동 병합은 정확히 허용 형태 + 판정 head 고정일 때만
        out.append(f)
    elif pos[:1] == ["api"]:
        idx = low.index("api")
        out += _gh_api(rest[idx + 1:], seg, cwd, repo, hostname)
    return out


HEREDOC = re.compile(r"(?m)^(?P<head>[^\n]*?)<<(?P<quote>['\"]?)(?P<tag>\w+)(?P=quote)(?P<tail>[^\n]*)\n"
                     r"(?P<body>(?:[^\n]*\n)*?)(?P=tag)(?:\n|$)")
HEREDOC_MARK = "\x00HEREDOC"


def _stdin_interpreter(toks):
    """`python -`, `python`, `py -3 -`, `node`, `node -` — the heredoc body is the whole program. Nothing else."""
    word, args = _word(toks[0]), toks[1:]
    if word == "py" and args and re.fullmatch(r"-[23](?:\.\d+)?(?:-(?:32|64))?", args[0]):
        args = args[1:]
    return word in ("python", "py", "node") and args in ([], ["-"])


def _stdin_data(toks):
    """Ordinary commands receive data. Execution-capable readers remain conservative."""
    word = _word(toks[0])
    if word == "git":
        sub, args = _git_stdin_subcommand(toks)
        return sub in {"commit", "notes", "tag"} and any(
            a in {"-F", "--file"} and args[i + 1:i + 2] == ["-"] or a in {"--file=-", "-F-"}
            for i, a in enumerate(args))
    if word in SHELLS | SCRIPTERS | OPAQUE_WORDS | PREFIXES | set(WRAPPERS) | {"ssh", "env", "sudo", "xargs", "watch"}:
        return False
    return word in KNOWN


def _git_stdin_subcommand(toks):
    """Identify a Git stdin reader; actual global-option policy stays in _analyze_git."""
    if not toks or _word(toks[0]) != "git":
        return "", []
    args, i = toks[1:], 0
    while i < len(args) and args[i].startswith("-"):
        opt = args[i]
        i += 1
        if opt in GIT_GLOBAL_WITH_ARG:
            i += 1
    return (args[i].lower(), args[i + 1:]) if i < len(args) else ("", [])


def _am_plain_content_type(value):
    """Allowlist: exactly text/plain, optionally one charset=us-ascii/utf-8. Anything else
    (format=flowed, delsp, unknown parameters, comments, other types) may let mailinfo
    rewrite the patch lines, so the caller treats it as opaque."""
    parts = [p.strip() for p in value.split(";")]
    if parts[0].lower() != "text/plain":
        return False
    params = parts[1:]
    if len(params) > 1:
        return False
    for param in params:
        m = re.fullmatch(r"charset\s*=\s*(\"?)([A-Za-z0-9-]+)\1", param, re.I)
        if not m or m.group(2).lower() not in {"us-ascii", "utf-8"}:
            return False
    return True


def _am_encoded_input(text):
    """Do not guess the paths Git mailinfo will decode, including later mbox messages."""
    unfolded = re.sub(r"\r?\n[ \t]+", " ", text)
    for value in re.findall(r"^[ \t]*Content-Transfer-Encoding\s*:\s*([^\r\n]*)", unfolded, re.I | re.M):
        if value.strip().lower() not in {"7bit", "8bit"}:
            return True
    for value in re.findall(r"^[ \t]*Content-Type\s*:\s*([^\r\n]*)", unfolded, re.I | re.M):
        if not _am_plain_content_type(value):
            return True
    # Also catch unlabelled encoded data beside a harmless plain-text decoy.
    # Short wrapped lines count together; this intentionally may ask on long
    # alphanumeric prose/patch lines rather than silently trusting encoded paths.
    run = 0
    for line in text.splitlines():
        value = line.strip()
        run = run + len(value) if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", value) else 0
        if run >= 32:
            return True
    return False


def _git_patch_inputs(args, seg, cwd, root, body, scope_cwd=None, mail=False):
    """Inspect patch data without applying it. Unknown options/inputs require a person."""
    out, files, strip, directory, i = [], [], 1, "", 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            files.extend(args[i:])
            break
        if a in {"-p", "--directory"}:
            if i >= len(args):
                return [_finding("opaque", seg, reason="패치 경로 옵션의 값이 없음")]
            value, i = args[i], i + 1
            if a == "-p":
                if not value.isdecimal():
                    return [_finding("opaque", seg, reason="패치 경로 제거 수를 해석할 수 없음")]
                strip = int(value)
            else:
                directory = value
        elif re.fullmatch(r"-p\d+", a):
            strip = int(a[2:])
        elif a.startswith("--directory="):
            directory = a.split("=", 1)[1]
        elif a in {"--cached", "--index", "--3way", "-3", "--reverse", "-R", "--check", "--stat",
                   "--numstat", "--summary", "--binary", "--allow-empty", "--recount", "--ignore-space-change",
                   "--ignore-whitespace", "--reject", "--inaccurate-eof", "--verbose", "-v", "--quiet", "-q"}:
            pass
        elif a.startswith("-") and a != "-":
            out.append(_finding("opaque", seg, reason="패치 옵션이 허용 목록 밖 — 적용 경로를 확정할 수 없음"))
        else:
            files.append(a)
    if "$" in directory or SUBST in directory:
        return out + [_finding("opaque", seg, reason="패치 적용 폴더를 미리 알 수 없음")]

    def check(text):
        findings = _patch_paths(text, cwd, root, git_strip=strip, directory=directory, scope_cwd=scope_cwd)
        if mail and _am_encoded_input(text):
            findings.append(_finding("opaque", seg, reason="git am의 인코딩·multipart·허용 목록 밖 Content-Type 입력은 적용 경로를 확정할 수 없음"))
        return findings

    if body is not None:
        out += check(body)
    for name in files:
        if name == "-":
            if body is None:
                out.append(_finding("opaque", seg, reason="패치 표준 입력을 확인할 수 없음"))
            continue
        path = _abs(name, cwd)
        try:
            if "$" in name or SUBST in name or path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError()
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError, ValueError):
            out.append(_finding("opaque", seg, reason="패치 입력 파일을 확인할 수 없음"))
        else:
            out.append(_seen("trust:patch-file", seg))
            out += check(text)
    if body is None and not files:
        out.append(_finding("opaque", seg, reason="패치 표준 입력을 확인할 수 없음"))
    return out


def _lead(words):
    """Command word after shell keywords and transparent prefixes: if cd, ! cd, command cd, builtin cd, time cd."""
    i = 0
    while i < len(words) and (words[i] in SHELL_KEYWORDS or words[i].lower() in ("command", "builtin", "nohup", "exec", "&")):
        i += 1
    return words[i:]


def _changes_env(words):
    """Same command line, environment changed for what follows (export X=…; npm test)."""
    if not words:
        return False
    w, args = words[0].lower(), [a.lower() for a in words[1:]]
    if w in ENV_SETTERS:
        return True
    if w == "set":  # set -a / set -o allexport / cmd's set X=1; set -e, set -o pipefail are fine
        return any("=" in a or re.fullmatch(r"[-+][a-z]*a[a-z]*", a) or a == "allexport" for a in args)
    if w in (".", "source") and args:
        return True  # runs another file in this shell
    if w in ("set-item", "si", "new-item", "ni", "set-variable", "sv") and any(a.startswith("env:") or "env:" in a for a in args):
        return True
    return w.startswith(("$env:", "[environment]::", "[system.environment]::"))


def _heredocs(cmd, cwd, root, depth, out, stored):
    """Each heredoc → its head line goes back into the command (split and judged like any other line).
    Only `<interpreter> [-]` gets its body checked as a program; known ordinary commands receive data.
    Execution-capable or unresolved readers stay opaque and their bodies are also checked as shell lines."""
    def one(m):
        head, tail, body = m.group("head"), m.group("tail"), m.group("body")
        line = m.group(0).split("\n", 1)[0]
        if unquoted(line)[len(head):len(head) + 2] != "<<" or head.rstrip().endswith("<"):
            return m.group(0)  # inside quotes, or <<< — left for the later "unresolved <<" check
        if not m.group("quote"):  # shell expansions in an unquoted heredoc run before the reader gets the text
            _, substitutions, broken = extract_substitutions(body)
            if broken or substitutions:
                out.append(_finding("opaque", line, reason="인용하지 않은 heredoc의 셸 치환"))
        command = head + " " + tail
        segs = split_commands(command)
        toks = _drop_redirections(tokens(segs[0])) if len(segs) == 1 else []
        if toks and _git_stdin_subcommand(toks)[0] in {"apply", "am"}:
            stored.append((segs[0], body, "patch"))
            return f"{HEREDOC_MARK}{len(stored) - 1}\n"
        if toks and _word(toks[0]) == 'ssh':
            # The remote shell can execute standard input; don't lose this fact
            # when removing the heredoc boundary before normal shell parsing.
            out.extend(_remote_deploy('ssh', toks[1:] + [SUBST], line))
        if toks and _stdin_interpreter(toks):
            stored.append((segs[0], body, _word(toks[0]) != "node"))
            return f"{HEREDOC_MARK}{len(stored) - 1}\n"
        if toks and _stdin_data(toks):
            stored.append((segs[0], body, None))  # document data, not executable source
            return f"{HEREDOC_MARK}{len(stored) - 1}\n"
        out.append(_finding("opaque", line, reason="heredoc을 받는 명령이 단일 인터프리터·문서 명령이 아님"))
        return command + "\n" + body
    return HEREDOC.sub(one, cmd)


def _distrust_content(findings, seg):
    """A step earlier in the same command line may have replaced the file whose content earned trust."""
    # clean_script(원격 main과 같은 스크립트·같은 언어 소스가 깨끗함)도 파일 내용으로 얻은 신뢰다 — 모든 언어 공통으로
    # 같은 줄에 쓰기 단계가 있으면 허용 목록 사유를 떼어 확인으로 돌린다.
    findings = [dict(f, code=None) if f.get("code") == "clean_script" else f for f in findings]
    if any(f["kind"] == "seen" and (f["tag"] == "build" or f["tag"].startswith("trust:")) for f in findings):
        return findings + [_finding("opaque", seg, reason="같은 명령줄의 다른 단계가 파일을 쓰거나 바꿈 — "
                                    "패치 파일·추적 스크립트의 지금 내용을 믿을 수 없음")]
    return findings


def classify_command(cmd, cwd, root=None, depth=0, trusted=False, untrusted=False, design_search=False):
    """untrusted: an enclosing command line also writes files, so content-based trust does not hold here."""
    out, stored = [], []
    if depth == 0:
        _CACHE.clear()  # git state may have changed since the last judgement
    # Language bodies come out before shell lexing (set(...) is not shell `set`); the head line stays in the command.
    cmd = _heredocs(cmd, cwd, root, depth, out, stored)
    if "<<" in unquoted(cmd):
        out.append(_finding("opaque", cmd, reason="해석하지 못한 heredoc 경계·인터프리터"))
    if "*** Begin Patch" in cmd:
        return out + _patch_paths(cmd, cwd, root)
    flat, inner, broken = extract_substitutions(cmd)
    if broken:
        # 위험 신호 검사가 120자 뒤의 글자도 보도록 명령 전체를 남긴다(T8)
        return out + [_finding("opaque", cmd, reason="닫히지 않은 명령 치환")]
    segments = split_commands(flat)
    heads =[stored[int(m.group(1))][0] if m else seg
             for seg, m in ((s, re.fullmatch(re.escape(HEREDOC_MARK) + r"(\d+)", s)) for s in segments)]
    # an interpreter heredoc body is code: count it as a write step whatever its head says
    writes = [_segment_writes(h) or bool(m and stored[int(m.group(1))][2] in (True, False))
              for h, m in zip(heads, (re.fullmatch(re.escape(HEREDOC_MARK) + r"(\d+)", s) for s in segments))]
    sub_writes = any(_segment_writes(s) for sub in inner for s in split_commands(sub))
    for sub in inner:
        out += classify_command(sub, cwd, root, depth + 1, trusted, untrusted or sub_writes or any(writes)) \
            if depth < 4 else [_finding("opaque", sub, reason="너무 깊은 치환")]
    initial_top = _top(cwd)
    compound = len(segments) > 1
    piped = piped_segments(flat)
    if len(piped) != len(segments):  # 같은 규칙이므로 어긋나면 안 된다 — 어긋나면 보수적으로 모두 파이프 입력으로 본다
        piped = [True] * len(segments)
    for index, seg in enumerate(segments):
        # content trust (patch file paths, tracked scripts) needs no other step on this line that writes files
        distrust = untrusted or sub_writes or any(w for j, w in enumerate(writes) if j != index)
        m = re.fullmatch(re.escape(HEREDOC_MARK) + r"(\d+)", seg)
        if m:  # `python - <<EOF` judged where it runs (after any cd above it)
            head, body, python = stored[int(m.group(1))]
            if python == "patch":
                found = analyze(head, cwd, root, depth, script_stdin=True, patch_body=body)
                out += _distrust_content(found, head) if distrust else found
                continue
            if python is not None:
                out += _check_script(body, head, cwd, root, python=python)
            found = analyze(head, cwd, root, depth, script_stdin=True)
            out += _distrust_content(found, head) if distrust else found
            continue
        words = _lead(tokens(seg))
        if compound and words and _word(words[0]) == "find" and any(
                a in ("-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls") for a in words[1:]):
            out.append(_finding("opaque", seg, reason="셸 조합의 find가 명령 실행·파일 쓰기를 포함함"))
        if words and _word(words[0]) in CD_WORDS:
            target = _cd_target(words[1], cwd) if len(words) == 2 and not any(
                c in words[1] for c in ("$", SUBST, "%", "`")) else None
            readonly_after = _readonly_tail(segments[index + 1:])
            if target is not None and _is_user_config(target, cwd, include_parents=False):
                out.append(_finding("opaque", seg, reason="사용자 전용 가드 폴더로 이동"))
            if target is not None and _word(words[0]) == "cd" and target.is_dir() and (
                    _under(target, initial_top) or
                    (os.path.isabs(words[1]) or words[1].startswith("~")) and readonly_after):
                cwd = str(target)
            else:
                # 작업 트리 밖 이동의 자동 허용은 뒤 명령이 모두 읽기일 때만 — 뒤에 쓰기가 있으면 어디에 쓰는지
                # 이 작업 트리 기준으로 확정할 수 없으므로 확인(Codex 차단). 쓰기 경로 판정은 원래 작업 폴더 기준 그대로.
                out.append(_finding("opaque", seg, reason="현재 작업 트리 밖 또는 불명확한 폴더 변경", verification=True,
                                    code="outside_cd" if readonly_after else None))
        if not trusted and _changes_env(words):
            out.append(_finding("opaque", seg, reason="같은 명령줄에서 환경 변수·셸 설정을 바꿈"))
        found = analyze(seg, cwd, root, depth, trusted=trusted, piped=piped[index],
                        design_search=design_search and not compound and not inner)
        out += _distrust_content(found, seg) if distrust else found
    if depth == 0:
        out += tripwire(cmd, out)
    for f in out:
        f["seg"] = restore(f["seg"].replace(SUBST, "$(…)"))
    return out


FILE_CHANGERS = {"rm", "remove-item", "ri", "del", "erase", "rd", "rmdir", "unlink", "ln", "mklink", "new-item", "ni",
                 "patch", "dd", "wget", "unzip", "7z", "shred", "chown", "chgrp"}
GIT_CHANGES_FILES = GIT_REWRITES_FILES | {"merge", "pull", "rebase", "clean", "checkout-index", "read-tree", "worktree", "bisect"}
LINE_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "nice", "ionice", "timeout", "stdbuf", "xargs", "command", "builtin", "exec"}


def _git_writes_files(toks):
    """git that changes work-tree files or writes an output file (diff --output, format-patch, archive -o, bundle create)."""
    sub, sargs = _git_stdin_subcommand(toks)
    if sub in GIT_CHANGES_FILES:
        return not (sub in ("stash", "worktree") and sargs[:1] in (["list"], ["show"]))
    opts = [a for a in sargs[:sargs.index("--")] if a.startswith("-")] if "--" in sargs else [a for a in sargs if a.startswith("-")]
    if sub in GIT_DIFF_OUTPUT and any(a == "--output" or a.startswith("--output=") for a in opts):
        return True
    if sub == "format-patch":
        return "--stdout" not in opts
    if sub == "archive":
        return any(a == "--output" or a.startswith("--output=") or re.fullmatch(r"-[^-]*o.*", a) for a in opts)
    return sub == "bundle" and sargs[:1] == ["create"]


def _segment_writes(seg):
    """Does this simple command write or replace a file (redirect, cp/mv/ln/tee/sed -i, git checkout, git diff --output …)?"""
    words = _lead(_drop_redirections(tokens(seg)))
    while words and (re.match(r"^[A-Za-z_]\w*=", words[0]) or _word(words[0]) in LINE_WRAPPERS or words[0].startswith("-")
                     or re.fullmatch(r"\d+(\.\d+)?[smhd]?", words[0])):
        words = words[1:]
    word, args = (_word(words[0]), words[1:]) if words else ("", [])
    if word in ("mkdir", "md"):  # a new empty folder replaces no content; its redirections still count
        word, args = "", []
    if _write_targets(word, args, seg):
        return True
    if word in FILE_CHANGERS or word == "git" and _git_writes_files(words):
        return True
    if word in SCRIPTERS:  # code from stdin/heredoc or a code option (python -c, node -e) may write any file
        script = next((a for a in args if not a.startswith("-")), None)
        return script is None or script == "-" or any(
            a in ("--eval", "--print") or a.startswith(("--eval=", "--print=")) or
            re.fullmatch(r"-[A-Za-z]*[cep].*", a) and not a.startswith("--") for a in args)
    if word in SHELLS:  # bash -c "cp a b": the inner command line
        return any(_segment_writes(s) for s in split_commands(" ".join(args)))
    if word == "curl":
        return any(a in ("--output", "--remote-name", "--remote-name-all") or a.startswith("--output=")
                   or re.fullmatch(r"-[a-zA-Z]*[oO].*", a) for a in args)
    if word == "adb":  # adb pull은 기기 파일을 작업 폴더에 쓴다
        return "pull" in args
    if word == "tar":
        return any(a in ("--extract", "--get") or re.fullmatch(r"-?[a-zA-Z]*x[a-zA-Z]*", a) for a in args[:1] + [a for a in args if a.startswith("-")])
    return False


def _readonly_tail(segments):
    """Only a narrow read grammar permits leaving the work tree; analyze still checks every option/gate."""
    for seg in segments:
        words = tokens(seg)
        if not words:
            continue
        word, args = _word(words[0]), words[1:]
        if _segment_writes(seg):
            return False
        if word in READ_ONLY or word == "cd":
            continue
        if word == "git" and args and args[0] in {
                "status", "diff", "log", "show", "rev-parse", "ls-files", "ls-tree", "rev-list", "shortlog"}:
            continue
        if word == "orca" and args[:2] in (["orchestration", "check"], ["orchestration", "worker-show"]):
            continue
        return False
    return True


def _cd_target(path, cwd):
    """Git Bash drive spelling on Windows; retain native paths elsewhere."""
    if os.name == "nt" and re.match(r"^/[a-zA-Z]/", path):
        native = _abs(path, cwd)
        target = _abs(path[1] + ":" + path[2:], cwd)
        # An existing native /c directory makes the shell interpretation ambiguous.
        if native.exists() and _norm(native) != _norm(target):
            return None
        return target
    return _abs(path, cwd)


def _verification_cd(path, cwd):
    target = _cd_target(path, cwd)
    if target is not None and target.is_dir() and not _is_user_config(target, cwd, include_parents=False):
        return target
    return None


# ---------- second net: risky words the interpreter did not account for ----------
# (pattern on the decoded command text, tags that mean "a parser looked at this")
TRIPWIRES = [
    (r"push", ("git:push", "cmd:docker", "gh:")),
    (r"merge", ("git:merge", "gh:pr.merge", "gh:api")),
    (r"approve", ("am:approve",)),
    # eas는 낱말로만 — assembleRelease·bundleRelease·Measure-Object 속 글자가 배포 도구로 읽히지 않게(2026-12-07)
    (r"(vercel|netlify|firebase|wrangler|railway|flyctl|kubectl|\beas\b)",
     ("cmd:vercel", "cmd:netlify", "cmd:firebase", "cmd:wrangler", "cmd:railway", "cmd:flyctl", "cmd:kubectl", "cmd:eas")),
    (r"(environ|printenv|process\.env)", ("script", "cmd:printenv")),
    (r"auth\s+token", ("gh:auth.token",)),
    (r"(project\.json|local\.json|guard\.json)", ("cmd:", "git:")),
    (r"(no-verify|hookspath)", ("git:",)),
    (r"(drop\s+(table|database)|truncate\s+table|migrate\s+(reset|deploy)|db\s+(push|reset))",
     ("cmd:psql", "cmd:mysql", "cmd:sqlite3", "cmd:sqlcmd", "cmd:supabase", "cmd:prisma")),
]
EXEC_FLAG_BEFORE = re.compile(r"(?:^|\s)(?:-c|-lc|-ic|-command|/c|/k|-e|--eval=?|--print=?|eval|iex|invoke-expression)\s*$", re.I)


def tripwire_text(cmd):
    """Decoded command text where quoted strings count only if they are code (bash -c '…', python -c "…")."""
    s = INERT_RE.sub(" ", re.sub(r"\\(?=\w)", "", cmd)).replace("`", "").replace("^", "")
    out, i = [], 0
    while i < len(s):
        ch = s[i]
        if ch in "\"'":
            j = s.find(ch, i + 1)
            j = len(s) if j < 0 else j
            body = s[i + 1:j]
            out.append(body if EXEC_FLAG_BEFORE.search("".join(out)) else " " * len(body))
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out).lower()


def tripwire(cmd, found):
    """Per command segment: a risky word in a segment that no parser explained → opaque.
    A segment is explained by a parser's tag (git:…, gh:…, known, build, script, shell-parsed) or a gate — then its
    remaining words are data (git log --grep push, rg merge, echo push). A bare "cmd:<word>" tag explains nothing."""
    if any(f["kind"] in ("forbidden", "opaque") or f["kind"] == "approve" and not f.get("gate") for f in found):
        return []  # already stopped (an approve with a gate may pass under auto_gates, so the rest is still checked)
    tags = {}
    for f in found:
        if f["kind"] == "seen" and not f["tag"].startswith("cmd:"):
            tags.setdefault(f["seg"], set()).add(f["tag"])
        elif f["kind"] == "gated":
            tags.setdefault(f["seg"], set()).add("gated")
    flat, _, _ = extract_substitutions(cmd)
    hits = []
    for seg in split_commands(flat):
        if any(not t.startswith("trust:") for t in tags.get(seg, ())):  # trust:* marks content trust, not parsing
            continue
        text = tripwire_text(seg)
        for pat, _owners in TRIPWIRES:
            m = re.search(r"(?<![\w=/.:-])" + pat + r"(?![\w=/.-])", text)
            if m:
                hits.append(m.group(0))
    if hits:
        return [_finding("opaque", cmd, reason=f"위험 단어({', '.join(dict.fromkeys(hits))})가 있는데 어떤 명령인지 해석하지 못함")]
    return []


def _patch_paths(text, cwd, root, git_strip=None, directory="", scope_cwd=None):
    out = []
    if git_strip is not None:
        paths = []
        for line in text.splitlines():
            if line.startswith(("--- ", "+++ ")):
                paths.append((line[4:].split("\t", 1)[0], git_strip))
            elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
                paths.append((line.split(" ", 2)[2], 0))
            elif line.startswith("diff --git "):
                paths.extend((p, git_strip) for p in tokens(line[11:]))
        if not paths:
            return [_finding("opaque", "patch", reason="패치 대상 경로를 찾을 수 없음")]
        for raw, count in paths:
            if "\\" in raw or "$" in raw or SUBST in raw:
                out.append(_finding("opaque", "patch", reason="패치 경로의 이스케이프·치환을 확정할 수 없음"))
                continue
            try:
                path = ast.literal_eval(raw) if raw.startswith('"') else raw
            except (ValueError, SyntaxError):
                out.append(_finding("opaque", "patch", reason="인용한 패치 경로를 해석할 수 없음"))
                continue
            if not isinstance(path, str):
                out.append(_finding("opaque", "patch", reason="패치 경로가 문자열이 아님"))
                continue
            if path == "/dev/null":
                continue
            parts = path.split("/")
            if count >= len(parts):
                out.append(_finding("opaque", "patch", reason="패치 경로 제거 뒤 대상이 없음"))
                continue
            target = "/".join(parts[count:])
            if directory:
                target = directory.rstrip("/") + "/" + target
            out += classify_file("Write", str(_abs(target, cwd)), scope_cwd or cwd, root, via="patch")
        return out
    for m in re.finditer(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$|^\+\+\+ b/(.+)$", text, re.M):
        path = (m.group(1) or m.group(2) or m.group(3)).strip()
        out += classify_file("Write", path, cwd, root, via="patch")
    return out


def classify_file(tool, path, cwd, root=None, via=None):
    root = Path(root or S.ROOT)
    out = []
    p = _abs(path, cwd)
    label = via or f"{tool} {p}"
    if tool in WRITE_TOOLS:
        if _is_user_config(str(p), cwd):
            # 레포 밖 사용자 설정 — auto_gates와 무관하게 Claude 확인 창, Codex 차단(decide의 confirm opaque)
            out.append(_finding("opaque", label, confirm=True, reason=USER_CONFIG_REASON))
        elif _is_state_file(str(p), cwd, root):
            out.append(_finding("forbidden", label, reason="상태 파일을 am 없이 직접 수정(승인 위조 위험)"))
        elif re.search(r"[/\\]knowledge-base[/\\]decisions[/\\](?!readme)", str(p), re.I):
            out.append(_gated("architecture_policy", label, ref=p.name))
        else:
            top = _top(cwd)
            anc = next((a for a in [p, *p.parents] if a.exists()), p)
            other_repo = _repo_top(anc)
            in_other_repo = bool(other_repo) and _norm(other_repo) != _norm(top)
            scratch = [tempfile.gettempdir(), Path.home() / ".claude", Path.home() / ".codex"]
            # macOS Claude scratchpad is outside the per-user TMPDIR; don't open
            # all /private/tmp or allow a symlink to another location.
            real = Path(os.path.realpath(p)).as_posix()
            if re.fullmatch(r"/private/tmp/claude-[^/]+/(?:[^/]+/)*scratchpad/.+", real):
                scratch.append(Path(real).parent)
            if not _under(p, top) and (in_other_repo or not any(_under(p, a) for a in scratch)):
                out.append(_finding("forbidden", label, reason=f"지금 작업 폴더({top}) 밖 파일 수정 — 관련 없는 프로젝트·매니저의 직접 코딩 금지"))
            elif ".git" in [part.lower() for part in (*p.parts, *Path(os.path.realpath(str(p))).parts)]:
                out.append(_finding("opaque", label, reason="Git 내부 파일(ref·설정·훅) 직접 수정"))
    if tool in ("Read", "view") and re.search(r"(^|[/\\])\.env(\.(?!example$)[\w.]+)?$", str(p)):
        out.append(_gated("credentials", f"Read {p}"))
    return out


def extract(payload):
    """Claude Code and Codex payloads → (tool, command|None, file_path|None, patch|None, cwd)."""
    tool = payload.get("tool_name") or payload.get("tool") or ""
    ti = payload.get("tool_input") or payload.get("input") or {}
    if isinstance(ti, str):  # Codex apply_patch may send the patch text directly
        ti = {"patch": ti}
    cmd = ti.get("command") if isinstance(ti, dict) else None
    if isinstance(cmd, list):  # argv: each element single-quoted, so bash_escapes reads it back unchanged
        cmd = bash_escapes(" ".join("'" + str(c).replace("'", "'\\''") + "'" for c in cmd))
    path = (ti.get("file_path") or ti.get("path") or ti.get("notebook_path")) if isinstance(ti, dict) else None
    patch = (ti.get("patch") or ti.get("input")) if isinstance(ti, dict) else None
    cwd = payload.get("cwd") or os.getcwd()
    return tool, cmd, path, patch if isinstance(patch, str) else None, cwd


# ---------- decision ----------

def _repo_of(p):
    return (p.get("repo") or "").lower() if p else ""


# Opaque 구간에 글자로 보이는 위험 신호. 변수 값을 읽거나 코드를 실행하지 않는다.
# 이미 해석된 안전 명령의 문서·커밋 인수에는 적용하지 않는다.
OPAQUE_RISK_SIGNALS = (
    ("승인·보호 규칙", r"\b(?:approve|merge|no-verify)\b|\bauth\s+token\b|\bproject\.json\b|(?<!\w)\.am[/\\]"),
    ("배포 서비스", r"\b(?:vercel|netlify|flyctl)\b|\bfirebase\b[^\n;|]*\bdeploy\b"),
    ("GitHub 변경", r"\bpush\b|\bgh\b[^\n;|]*(?:\bpr\b[^\n;|]*\bmerge\b|\b(?:repo|release)\b)"),
    ("GitHub API 쓰기", r"\bgh\b[^\n;|]*\bapi\b[^\n;|]*(?:\b(?:POST|PUT|PATCH|DELETE)\b|(?:^|\s)-(?:[fF]|-field|-raw-field|-input)\b)"),
    ("원격 접속·전송", r"\b(?:ssh|scp|rsync|sftp)\b"),
    ("배포", r"\bdeploy\b"),
    ("시스템 변경", r"\b(?:sudo|systemctl|service)\b"),
    ("삭제", r"\brm\b[^\n;|]*\s-(?:[a-z]*r[a-z]*|-recursive)\b|\bfind\b[^\n;|]*\s-delete\b|\bshred\b"),
    ("프로세스 종료", r"\b(?:kill|pkill)\b"),
    ("인프라 도구", r"\b(?:docker|kubectl|terraform|helm)\b"),
    ("데이터베이스", r"\b(?:psql|mysql|mongo|redis-cli|supabase|DROP|TRUNCATE|ALTER)\b|\bDELETE\s+FROM\b"),
    ("HTTP 쓰기", r"\b(?:curl|wget|http)\b[^\n;|]*(?:\b(?:POST|PUT|PATCH|DELETE)\b|\s-(?:[a-z]*d|[a-z]*X(?:POST|PUT|PATCH|DELETE)|-data[^\s=]*|-post-data|-post-file)(?:\b|=))"),
    ("패키지 발행", r"\b(?:npm|pnpm|yarn)\b[^\n;|]*\bpublish\b"),
    ("앱 배포", r"\beas\b[^\n;|]*\b(?:submit|update)\b"),
    ("디코드·동적 실행", r"\bbase64\b[^\n;|]*\s-(?:[a-z]*[dD][a-z]*|-decode)\b|\b(?:eval|iex|invoke-expression|source)\b"),
    ("다운로드한 코드 실행", r"\b(?:curl|wget|http)\b[^\n]*\|\s*(?:[\w/.-]*/)?(?:sh|bash|zsh|dash)\b"),
    ("비밀값 파일", r"(?<![\w])\.env(?:\.[\w.-]+)?\b|\b[\w.-]+\.pem\b|\bid_rsa\b|\bcredentials\b"),
)


def _opaque_policy(root):
    """사용자 설정(~/.config/agent-manager/guard.json) → 없으면 레포 안 config/guard.json(하위 호환) → 기본 allow."""
    value, broken = S.guard_setting("opaque", root)
    if broken:
        return "ask"  # 손상된 설정은 기존 확인 동작으로 되돌린다.
    return "allow" if value in (None, "allow") else "ask"


# 기본(allow) 모드에서 확인 없이 허용하는 opaque 사유 코드 — 여기 없는 opaque는 모두 확인(Claude 확인 창, Codex 차단)
LOW_RISK_CODES = frozenset({
    "unknown_program",   # PATH의 모르는 프로그램(pytest·make·cargo …) — 위험 신호는 따로 검사
    "unlisted_build",    # 허용 목록 밖 npm·pnpm·yarn·bun·gradlew 테스트·빌드
    "variable_args",     # 명령 인수에 변수 값(명령 자체는 해석됨)
    "outside_cd",        # 작업 트리 밖 폴더로 이동(읽기)
    "clean_script",      # 원격 main과 같은 스크립트 파일 실행(인터프리터 규칙을 통과한 경우)
})


# 명령 자리(조각의 첫 명령)의 orca orchestration ask·reply·send만 — `echo orca orchestration ask '…'`처럼
# 다른 명령의 인수로 들어간 글자는 본문 제외 대상이 아니다(PR #36 재검수 3).
ORCA_MESSAGE = re.compile(r"(?:^|[;&|(\n])\s*orca\s+orchestration\s+(?:ask|reply|send)\b[^;&|\n]*", re.I)


def _risk_text(f):
    """위험 신호를 찾을 글자. orca orchestration ask·reply·send의 따옴표 인수(질문·본문)는 매니저에게 보내는 글이라
    위험 단어로 보지 않는다 — 단 $·백틱이 든 큰따옴표(치환이 실행됨)는 그대로 본다(치환 명령은 따로도 검사됨)."""
    text = f.get("risk_text", f["seg"])
    blank = lambda q: " " * len(q.group(0)) if q.group(0)[0] == "'" or not re.search(r"[$`]", q.group(0)) else q.group(0)  # noqa: E731
    return ORCA_MESSAGE.sub(lambda m: re.sub(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"", blank, m.group(0)), text)


def _opaque_risks(opaque):
    signals = list(OPAQUE_RISK_SIGNALS) + [("보호 단어: " + pattern, pattern) for pattern, _ in TRIPWIRES]
    risks = [label for label, pattern in signals
             if any(re.search(pattern, _risk_text(f), re.I) for f in opaque)]
    if any(f.get("confirm") for f in opaque):
        risks.append("실행 내용이 동적으로 결정됨")
    # 허용 목록으로 뒤집기: 위험이 낮다고 명시한 사유 코드가 아닌 opaque는 모두 확인한다.
    # (신뢰 끊기·코드 실행·실행 옵션·쓰기 경로 불명 등 안전 때문에 만든 opaque가 조용히 허용되지 않게)
    if any(f.get("code") not in LOW_RISK_CODES for f in opaque):
        risks.append("자동 허용 목록 밖의 확인 사유")
    return risks


# (표지 정규식, 헤더 여부) — 표지 다음부터가 가릴 값이다
AUDIT_MARKERS = (
    (r"(?i)\b(?:proxy-authorization|authorization|set-cookie|cookie)\s*[:=]\s*", True),  # 헤더 값 전체
    (r"(?i)(?<!\S)(?:-u|--user)(?:=|\s+)?(?=[\"']?[^\s:'\"]*:)", False),  # -u/--user 사용자:비밀번호
    (r"(?<!\S)(?:-b|--cookie)(?:=|\s+)", False),  # curl 쿠키
    (r"(?i)(?<!\S)(?:-p|--pass|--passwd|--password)(?:=|\s+)(?!-)", False),  # mysql -p 값, --password 값
    (r"(?i)(?<!\S)--?[\w-]*(?:token|secret|pass(?:word|wd)?|pwd|api[_-]?key|access[_-]?key)[\w-]*(?:=|\s+)(?!-)", False),
    (r"(?i)[\w.-]*(?:pass|pwd|secret|token|key|dsn|cookie|auth|credential)[\w.-]*\s*[=:]\s*", False),  # 키=값
    (r"(?<!\S)-p(?=\S)", False),  # mysql -p값(붙여 쓰기)
)


def _open_quote(text, index):
    """text[:index]를 셸처럼 읽었을 때 열려 있는 따옴표 문자(없으면 None)."""
    q = None
    for ch in text[:index]:
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
    return q


def _mask_after(text, marker, header=False):
    out, pos = [], 0
    for m in re.finditer(marker, text):
        start = m.end()
        if m.start() < pos or start >= len(text):
            continue
        q = _open_quote(text, start)
        if q:  # 표지가 따옴표 안: 그 따옴표가 닫힐 때까지
            end = text.find(q, start)
        elif text[start] in "\"'":  # 값이 따옴표로 시작: 묶음 전체
            end = text.find(text[start], start + 1)
            end = -1 if end < 0 else end + 1
        elif header:
            end = text.find("\n", start)
        else:
            space = re.search(r"\s", text[start:])
            end = start + space.start() if space else -1
        end = len(text) if end < 0 else end
        if end > start:
            out.append(text[pos:start] + "[가림]")
            pos = end
    out.append(text[pos:])
    return "".join(out)


def _audit_excerpt(command):
    # 마스킹 후 잘라야 경계에서 잘린 토큰도 새지 않는다. 로그 줄바꿈도 막는다.
    # 민감 표지 뒤는 값의 일부가 아니라 통째로 가린다: 표지가 따옴표 안이면 그 따옴표 끝까지, 값이 따옴표로
    # 시작하면 따옴표 묶음 전체, 헤더는 줄 끝까지, 그 밖은 다음 공백까지(= 셸 인수 하나).
    text = command
    for marker, header in AUDIT_MARKERS:
        text = _mask_after(text, marker, header)
    text = re.sub(r"(?i)\b(?:gh[pousr]_[\w]+|github_pat_[\w]+|glpat-[\w-]+|sk[-_][\w-]+|xox[baprs]-[\w-]+|AKIA[A-Z0-9]+)\b"
                  r"|\bAIza[\w-]+", "[가림]", text)
    text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]+@", r"\1[가림]@", text)
    text = re.sub(r"(?i)\bbearer\s+[^\s'\"]+", "Bearer [가림]", text)
    text = re.sub(r"\b[A-Za-z0-9_+/=-]{32,}\b", "[가림]", text)
    return " ".join(text.split())[:120]


def _record_opaque_allow(command, opaque, cwd, root, projects, homes):
    """감사 기록은 최선의 노력으로 남긴다. 실패해도 허용 판정을 막지 않는다."""
    try:
        summary = ", ".join(dict.fromkeys(f["reason"] for f in opaque))
        # reason에도 명령에서 가져온 글자가 있을 수 있으므로 함께 가린다.
        message = "확인 없이 실행: " + _audit_excerpt(summary) + "; 명령: " + _audit_excerpt(command)
        # 작업 폴더(Orca 워커)·origin으로만 알아본 폴더의 기록은 상태 파일이 아니라 추가 전용 로그로 —
        # 여러 작업자가 project.json을 동시에 읽고 고쳐 쓰면 승인·상태가 사라진다(PR #36 검수 2).
        # 작업 폴더 밖에서 도는 Orca 워커(진행 중인 워커 터미널)도 같다 — 워커 확인은 느려서 상태 파일에 쓸 때만 본다.
        # (작업 폴더 경로는 여기서만 본다 — 기록 위치만 바꿀 뿐 확인 창·차단 판정에는 쓰지 않는다)
        slug, proot = (None, None) if _orca_workspace(cwd) else _registered_in(cwd, root)
        if slug and _orca_worker() is not False:  # 워커이거나 모르면 추가 전용 로그로(동시 쓰기 보호)
            slug = None
        if slug:
            key = (_norm(proot), slug)
            if key not in projects:
                projects[key] = S.load(slug, proot)
                homes[key] = proot
            S.event(projects[key], message)
        else:
            _append_allowed_log(S.now() + " " + message + "\n")
    except Exception:
        pass


def _append_allowed_log(line):
    """guard-allowed.log에 한 줄 덧붙이기 — 여러 작업자(프로세스)가 동시에 써도 줄이 사라지지 않게.
    POSIX는 O_APPEND 한 번의 write가 원자적이다. 윈도우 CRT의 추가 모드는 '끝으로 이동 후 쓰기'라 겹치면
    한 줄을 덮어쓸 수 있어(CI에서 24줄 중 23줄) 첫 바이트를 잠근 뒤 쓴다."""
    log = S.user_guard_file().with_name("guard-allowed.log")
    log.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(log), os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)  # 잠금은 다른 프로세스·핸들 사이에서도 걸린다(10초까지 재시도)
            try:
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, line.encode("utf-8"))
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


def _orca_worker():
    """진행 중인 Orca 워커 터미널인가 → True(예) / False(아니오) / None(모름: 시간 초과·CLI 없음·JSON 오류·목록을 끝까지 못 읽음).
    Orca 터미널이 아니면(ORCA_TERMINAL_HANDLE 없음) 확실히 아니오. 묶인 run의 코디네이터 터미널도 아니오(워커 목록과 상관없이).
    모름은 부하 때 생긴다 — decide가 작업 폴더 경로로 보충한다."""
    terminal = os.environ.get("ORCA_TERMINAL_HANDLE")
    if not terminal:
        return False
    directory = Path(os.environ.get("ORCA_CLI_BIN_DIR", ""))
    if not os.environ.get("ORCA_CLI_BIN_DIR") or not directory.is_absolute():
        return None
    cli = str(directory / ("orca.cmd" if os.name == "nt" else "orca"))
    deadline = time.monotonic() + 3

    def orca(*args):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("orca", 0)
        return json.loads(subprocess.check_output([cli, "orchestration", *args], cwd=directory, stderr=subprocess.DEVNULL,
                                                  timeout=remaining, encoding="utf-8"))["result"]

    # 코디네이터(매니저) 터미널: 이 터미널이 묶인 run의 coordinator_handle이 자기 자신이면 작업자가 아니다.
    # Orca 재시작 뒤 매니저 터미널이 run에 다시 묶이거나 워커 목록 조회가 늦어도 확인 창을 유지한다(2026-12-07).
    try:
        run = orca("run-current", "--json", "--full").get("run")
        if isinstance(run, dict) and run.get("coordinator_handle") == terminal:
            return False
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass  # 모르면 워커 목록으로 판정한다
    # 진행 중인 워커의 터미널은 active·retained 상태다 — 끝난 워커 수백 개(released)를 넘기지 않게 상태로 거른다
    try:
        for state in ("active", "retained"):
            cursor = None
            while True:
                page = orca("worker-list", "--environment", "local", "--json", "--limit", "100", "--terminal-state", state,
                            *(["--cursor", cursor] if cursor else []))
                if any(row.get("terminal") == terminal and row.get("outcome") == "in_progress"
                       and row.get("liveness") == "live" and row.get("host", "local") == "local" for row in page["workers"]):
                    return True
                next_cursor = page.get("nextCursor")
                if not next_cursor:
                    break  # 이 상태 목록을 끝까지 읽었는데 없음
                if next_cursor == cursor or not re.fullmatch(r"[\w=+/.-]+", next_cursor):
                    return None  # 다음 쪽을 읽을 수 없음
                cursor = next_cursor
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        return None  # 시간 초과·CLI 없음·JSON 오류
    return False


def _orca_workspace(cwd):
    """Orca 작업 폴더(…/orca/workspaces/<레포>/<이름>) 안 — 맥·윈도우 표기, 대소문자 무관."""
    texts = {str(cwd)}
    try:
        texts.add(os.path.realpath(str(cwd)))
    except (OSError, ValueError):
        pass
    return any(re.search(r"(?:^|[/\\])orca[/\\]+workspaces[/\\]+[^/\\]", t, re.I) for t in texts)


def _guidance_reason(msg):
    """막힌 사유 요약 — 기록용 이름(승인 관문) 또는 사유 문장 앞부분만. 명령 원문은 넣지 않는다.
    글자·숫자·공백·몇몇 문장부호 밖(따옴표·$·`·<>·; 등)은 지워 작은따옴표 인수로 그대로 실행되게 한다."""
    reasons = re.findall(r"기록용 이름: (\w+)", msg)
    if not reasons:
        reasons = [line[2:].split(": ", 1)[0] for line in msg.splitlines() if line.startswith("- ")]
    text = re.sub(r"[^\w\s·,.()/-]", " ", ", ".join(dict.fromkeys(reasons)) or "사람 확인 필요")
    return " ".join(text.split())[:150]


def _worker_guidance(msg, command, tool):
    """작업자 터미널에는 사람이 없다 — 확인 창 대신 막힌 이유와 매니저에게 물을 문장을 준다.
    질문에는 막힌 명령 원문을 넣지 않는다(PR #36 검수: 원문의 위험 단어·$(…)·백틱 때문에 안내한 명령이 다시 막힘)."""
    handle = os.environ.get("ORCA_TERMINAL_HANDLE") or ""
    if not re.fullmatch(r"[\w.-]+", handle):
        handle = "내_터미널_핸들"
    kind = "셸 명령" if command else f"{tool} 도구"
    question = (f"{kind}을 가드가 막았습니다(사유: {_guidance_reason(msg)}). "
                "매니저가 대신 하거나 다른 방법을 알려 줄 수 있나요")
    return ("[am guard] 작업자(Orca 워커)에서는 확인 창을 띄우지 않고 막습니다 — 사람 확인이 필요한 작업입니다.\n"
            "막힌 이유:\n" + msg + "\n"
            "이렇게 하세요:\n"
            "1. 변수·명령 치환·인터프리터 실행 없이 경로를 그대로 써서 나눠 실행하거나, 파일은 Edit·Write 도구로 고치세요.\n"
            "2. 꼭 이 작업이 필요하면 매니저에게 묻고 답이 올 때까지 턴을 끝내세요(막힌 명령은 질문 밖에서 설명):\n"
            f"   orca orchestration ask --from {handle} --question '{question}'")


def decide(payload, agent="claude", root=None):
    """→ (decision, message). decision: allow | deny | ask
    Claude 작업자(Orca 워커)에서는 ask가 터미널 확인 창이 되어 사람 없이 멈추므로, 차단 + 매니저 문의 안내로 바꾼다.
    작업자 판정은 진행 중인 Orca 워커 터미널(_orca_worker)만 본다 — Orca 작업 폴더(…/orca/workspaces/…) 경로만으로는
    작업자로 보지 않는다: 사람이 쓰는 매니저 세션도 작업 폴더에서 돈다(2026-12-02~04 대장 폴더). 워커 조회(최대 2초)는
    확인 창이 필요할 때만 한다. 매니저 세션의 확인 창, 금지·승인 관문 차단은 그대로다.
    조회가 '모름'(시간 초과·CLI 없음·JSON 오류 — 부하 때)이면 진짜 워커가 확인 창에서 멈출 수 있으므로, Orca 작업 폴더
    경로일 때만 예전처럼 차단 + 안내로 보충한다(PR #37 검수 2). '아니오'가 확실하면 작업 폴더여도 확인 창."""
    decision, msg = _decide(payload, agent, root)
    if decision == "ask" and agent == "claude":
        tool, cmd, _path, _patch, cwd = extract(payload)
        worker = _orca_worker()
        if worker or worker is None and _orca_workspace(cwd):
            return "deny", _worker_guidance(msg, cmd, tool)
    return decision, msg


def _decide(payload, agent="claude", root=None):
    tool, cmd, path, patch, cwd = extract(payload)
    original_command = cmd
    findings = []
    _CACHE.clear()
    # 같은 매니저 저장소의 다른 작업 폴더(git worktree)에서 연 세션이면 그 폴더를 기준으로 판정한다(상태 파일·am 실행).
    # 프로젝트 판정은 같은 저장소의 모든 매니저 작업 폴더에 등록된 프로젝트를 합쳐서 — 이 폴더가 먼저(_find_project).
    root = _session_root(cwd, root)
    if cmd and tool.lower() == "powershell":  # in PowerShell ` is an escape character, not a substitution
        cmd = ps_escapes(cmd)
    elif cmd and tool == "Bash":  # Claude Code's Bash tool: g\it pu\sh is git push; \" is a quote character, not a quote
        drive = windows_drive_paths(cmd)
        cmd = bash_escapes(cmd)
    if cmd:
        findings += classify_command(cmd, cwd, root, design_search=tool == "Bash" and _design_search(original_command))
    if cmd and tool == "Bash" and drive != original_command:  # C:\…도 이스케이프로 깨지기 전 경로로 한 번 더(합친다)
        findings += [f for f in classify_command(bash_escapes(drive), cwd, root) if f not in findings]
    if path:
        findings += classify_file(tool, path, cwd, root)
    if patch:
        findings += _patch_paths(patch, cwd, root)
    findings = [f for f in findings if f["kind"] != "seen"]
    expanded = []
    readonly = (tool == "Bash" and original_command and not path and not patch
                and verification.readonly(original_command, cwd, _verification_cd, expanded))
    if readonly:
        for directory, stage in expanded:
            findings.extend(f for f in classify_command(bash_escapes(stage), directory, root) if f["kind"] != "seen")
    # Keep every gate, forbidden operation and independent opaque finding. Only these
    # specific syntactic ambiguities can be resolved by the whole-line Bash grammar.
    if (readonly
            and all(f["kind"] == "opaque" and (f.get("verification") or f.get("code") == "variable_args"
                    or f.get("code") == "unknown_program" and f["seg"] == "docker info >/dev/null 2>&1")
                    for f in findings)
            and not re.search(r"\.env\b|\.pem\b|id_rsa|credentials|auth\.json|env:", original_command, re.I)):
        try:
            # Concurrent reviewers append independent records without rewriting project state.
            _append_allowed_log(S.now() + " 읽기 전용 검증: " + _audit_excerpt(original_command) + "\n")
        except OSError:
            pass
        return "allow", ""
    if not findings:
        return "allow", ""

    # a gh -R / repos/<owner>/<name> target that is not this project's repo = unrelated project
    # (매니저 폴더, slug) → 상태 / 그 프로젝트를 등록한 매니저 폴더(승인 기록을 거기에 남긴다).
    # 같은 슬러그가 다른 매니저 작업 폴더에 따로 있을 수 있어 폴더까지 키로 쓴다(PR #37 검수 5).
    projects, homes = {}, {}

    def load(slug, proot):
        if not slug:
            return None, None
        key = (_norm(proot), slug)
        if key not in projects:
            projects[key], homes[key] = S.load(slug, proot), proot
        return key, projects[key]

    def proj(where):
        return load(*_find_project(where, root))

    def planned_owner(repo_name):
        """The managed project whose repo is owner/name (also one recorded before the repo exists)."""
        return load(*_project_by_repo(repo_name, root))

    for f in findings:
        if f["kind"] == "gated" and f.get("repo"):
            _key, p = proj(f.get("where") or cwd)
            if p and _repo_of(p) and f["repo"].lower() != _repo_of(p):
                owner, _ = planned_owner(f["repo"].lower())
                if owner:
                    f["owner_key"] = owner  # 관리 중인 다른 프로젝트의 저장소 → 그 프로젝트의 승인으로 판정
                else:
                    findings.append(_finding("forbidden", f["seg"], reason=f"다른 저장소({f['repo']})를 변경 — 이 프로젝트 저장소는 {p['repo']}"))

    forb = [f for f in findings if f["kind"] == "forbidden"]
    if forb:
        return "deny", "[am guard] 금지된 작업 — 승인으로도 풀 수 없습니다\n" + "\n".join(f"- {f['reason']}: {f['seg']}" for f in forb)

    # auto_gates (레포 밖 ~/.config/agent-manager/guard.json, 사용자만 고침): 이 승인 항목은 묻지 않고 진행하고 기록만 남긴다
    auto, _warnings = S.auto_gates(root)
    if any(f["kind"] == "approve" and not _approve_runs_unasked(f, auto) for f in findings):
        msg = "[am guard] 승인 기록은 사용자가 직접 확인해야 합니다. 사용자가 이 대화에서 명시적으로 승인한 게 맞을 때만 허용하세요."
        if agent == "codex":
            return "deny", msg + "\n사용자에게 이 명령을 직접 실행해 달라고 요청하세요: " + (cmd or "")
        return "ask", msg
    findings = [f for f in findings if f["kind"] != "approve"]  # 남은 승인 기록은 모두 auto_gates 항목

    # 상태 파일(projects/*/project.json·.am/)을 담은 작업 트리(매니저 레포)를 통째로 되돌리는 git 명령(reset --hard·stash 등)은
    # 승인 기록을 되돌릴 수 있다 → auto_gates·예전 승인 기록과 상관없이 매번 사람이 직접 본다(Codex 차단).
    # 사용자 가드 설정은 레포 밖(~/.config/agent-manager/guard.json)이라 git이 건드리지 못한다 — 이 분기에 기대지 않는다.
    protected = [f for f in findings if f["kind"] == "gated" and f.get("protected")]
    if protected:
        msg = "[am guard] 상태 파일(승인 기록)까지 되돌릴 수 있는 명령입니다 — 매번 사람이 직접 확인합니다\n" + \
              "\n".join(f"- {S.GATES[f['gate']]}: {f['seg']}" for f in protected) + \
              "\n필요하면 파일을 지정해서(예: git checkout -- src/x.py) 범위를 좁히세요."
        return ("deny" if agent == "codex" else "ask"), msg

    opaque = [f for f in findings if f["kind"] == "opaque"]
    missing, granted = [], []
    for f in findings:
        if f["kind"] != "gated":
            continue
        key, p = proj(f.get("where") or cwd)
        if f.get("owner_key"):
            key, p = f["owner_key"], projects[f["owner_key"]]
        if f["gate"] == "repo_create" and f.get("ref") and "/" in f["ref"]:
            owner = planned_owner(f["ref"])  # 새 저장소는 그 이름을 예정한 프로젝트의 승인만 본다
            if owner[0]:
                key, p = owner  # 예정이 없으면 지금 작업 폴더 프로젝트 기준 그대로 → 차단 + 승인 요청
        f["key"], f["slug"] = key, key[1] if key else None
        (granted if p and S.has_approval(p, f["gate"], f.get("ref"), homes.get(key), f.get("match_head")) else missing).append(f)
    # 관리 중인 프로젝트에만 기록할 수 있다 — 관리 대상이 아닌 저장소는 auto_gates여도 지금처럼 사람이 판단
    # merge_main(gh pr merge·pulls/<n>/merge·main에 merge)은 merge_auto_ok(그 PR 판정 🟢·head 그대로)이고
    # 명령이 판정 head를 고정할 때(--match-head-commit, API 본문 sha)만 자동
    # 셸 확장 문자({a,b}·*·?·[…]·~·$·백틱)가 원래 줄에 있으면 실제 실행 인수가 보이는 글자와 다를 수 있다
    # (gh pr merge 3 --match-head-commit H {--squash,--admin}) — split_commands 결과와 상관없이 자동 병합하지 않는다(T20 7)
    expands = bool(re.search(r"[{}*?\[\]~$`]", original_command or ""))
    automatic = [f for f in missing if f["key"] and f["gate"] in auto and (
        f["gate"] != "merge_main" or not expands and S.merge_auto_ok(projects[f["key"]], f.get("ref"), homes[f["key"]],
                                                                     head=f.get("match_head"), merge=True))]
    missing = [f for f in missing if f not in automatic]
    if not missing:  # 묻는 작업이 하나라도 섞이면 자동 작업도 실행하지 않으므로 기록하지 않는다
        for f in automatic:
            S.auto_approve(projects[f["key"]], f["gate"], f.get("ref"))
    for f in granted:
        S.event(projects[f["key"]], f"승인된 작업 실행: {f['gate']}" + (f"({f['ref']})" if f.get("ref") else ""))
    if not missing:
        if opaque and (tool in WRITE_TOOLS or not cmd or _opaque_policy(root) == "ask" or _opaque_risks(opaque)):
            msg ="[am guard] 무엇이 실행될지 미리 확인할 수 없는 명령입니다 — 사람이 직접 판단해야 합니다\n" + \
                  "\n".join(f"- {f['reason']}: {f['seg']}" for f in opaque) + "\n변수·치환·eval 없이 명령을 그대로 쓰면 자동으로 검사됩니다."
            return ("deny" if agent == "codex" else "ask"), msg
        if opaque:
            _record_opaque_allow(original_command, opaque, cwd, root, projects, homes)
        for key, p in projects.items():
            if opaque:
                try:
                    S.save(p, homes[key])
                except Exception:
                    pass  # 감사 기록 실패는 실행을 막지 않는다.
            else:
                S.save(p, homes[key])
        return "allow", ""

    lines = ["[am guard] 사용자 승인이 필요해서 실행하지 않았습니다.",
             "사용자에게는 AGENTS.md '승인 요청 형식'대로 쉬운 말로 물어보세요 (내부 용어·기록용 이름을 앞에 쓰지 말 것)."]
    for f in missing:
        slug = f["slug"]
        lines += [f"■ 하려는 일: {S.GATES[f['gate']]}" + (f" — 대상: {f['ref']}" if f.get("ref") else ""),
                  f"  영향 범위: {f['impact']}" + (f" (프로젝트 {slug})" if slug else " (관리 대상이 아닌 저장소)"),
                  f"  위험: {f['risk']}",
                  f"  명령: {f['seg']}",
                  f"  기록용 이름: {f['gate']}"]
        if f["key"]:
            S.add_request(projects[f["key"]], f["gate"], f.get("ref"), f["seg"], f["impact"], f["risk"])
    for key, p in projects.items():
        S.save(p, homes[key])
    managed = [f for f in missing if f["key"]]
    if managed:
        cmds = [f"python -m am approve {f['slug']} {f['gate']}" + (f" --ref {f['ref']}" if f.get("ref") else "") for f in managed]
        lines.append("위 내용을 사용자에게 보여 주고 승인받은 뒤 기록하고 다시 실행: " + " && ".join(dict.fromkeys(cmds)))
        where = dict.fromkeys(str(homes[f["key"]]) for f in managed)
        if len(where) > 1 or not _same_path(next(iter(where)), root):  # 다른 매니저 작업 폴더에 등록된 프로젝트
            lines.append("승인 기록은 그 프로젝트를 등록한 매니저 폴더에서 실행: " + ", ".join(where))
    if agent == "claude" and not managed:
        return "ask", "\n".join(lines)  # 관리 대상이 아닌 저장소: 사람이 직접 판단
    return "deny", "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    agent = argv[0] if argv else "claude"
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        payload = json.loads(sys.stdin.read())
        if not isinstance(payload, dict) or not isinstance(payload.get('tool_name') or payload.get('tool'), str):
            raise ValueError('missing tool')
        decision, msg = decide(payload, agent)
    except Exception as e:
        # Missing/malformed input may mean the hook launcher lost its stdin.
        # Never turn parser or runtime failures into an automatic permission.
        decision, msg = 'deny', f"[am guard] 입력을 검사할 수 없어 막았습니다 ({type(e).__name__})"
    if decision == "deny":
        print(msg, file=sys.stderr)
        return 2
    if decision == "ask":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                                 "permissionDecisionReason": msg}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
