"""Run focused guard mutations in memory; never change the working tree."""
import importlib.util
import io
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from am import guard  # noqa: E402


def main():
    spec = importlib.util.spec_from_file_location("guard_cases", ROOT / "tests/test_guard.py")
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    source = (ROOT / "am/guard.py").read_text(encoding="utf-8")
    # (label, guard.py text, mutated text, BuildAllowlistTest test that must fail) — one allow condition removed at a time
    mutations = [
        ("T5 read output", 'and not script_stdin and _write_targets(word, args, seg):',
         'and False:', 'test_t5_unsafe_combinations'),
        ("T5 compound find", 'if compound and words and _word(words[0]) == "find" and any(',
         'if False and any(', 'test_t5_unsafe_combinations'),
        ("T5 cd containment", "                    _under(target, initial_top) or\n",
         "                    True or\n", 'test_t5_unsafe_combinations'),
        ("heredoc body", "out += _check_script(body, head, cwd, root, python=python)",
         "out += []", "test_review_heredoc_interpreter_variants"),
        ("exact terminator", r"(?P=tag)(?:\n|$)", r"(?P=tag)[ \t]*(?:\n|$)", "test_review_heredoc_exact_terminator"),
        # 깨끗한 추적 스크립트에 heredoc을 주는 경우(`python scripts/check.py <<EOF`)를 프로그램으로 잘못 보면 허용된다
        ("heredoc stdin shape", 'return word in ("python", "py", "node") and args in ([], ["-"])',
         'return word in ("python", "py", "node")', "test_heredoc_to_a_clean_tracked_script_is_not_a_stdin_program"),
        ("user guard file", "    return target == folder or target.startswith(folder + os.sep) or folder.startswith(target + os.sep)\n",
         "    return False\n", "AutoGatesTest.test_agents_cannot_change_the_user_file"),
        ("user folder scope", "    folder = _norm(S.user_guard_file().parent).casefold()",
         "    folder = _norm(S.user_guard_file()).casefold()", "AutoGatesTest.test_the_whole_user_folder_is_user_only"),
        ("dd of= target", '    elif word == "dd":  # dd of=FILE', '    elif False:  # dd of=FILE',
         "AutoGatesTest.test_the_whole_user_folder_is_user_only"),
        ("powershell changed paths", "    if any(_is_user_config(p, cwd) for p in _ps_changed_paths(word, args)):",
         "    if False:", "AutoGatesTest.test_user_folder_principle_table"),
        # -Value·내용 위치 인수를 경로로 보면 정상 쓰기(Set-Content -Value "~")가 막힌다
        ("powershell content not path", "        paths = paths or positional[:1]\n",
         "        paths = paths + positional\n", "AutoGatesTest.test_user_folder_principle_table"),
        ("powershell link only", 'if cmdlet == "new-item" and any(t not in ("file", "directory") for t in types):',
         'if True:', "AutoGatesTest.test_user_folder_principle_table"),
        ("powershell link target", "            paths += named.get(\"-target\", []) + named.get(\"-value\", [])\n",
         "            paths += []\n", "AutoGatesTest.test_user_folder_principle_table"),
        ("powershell write targets",
         '    cmdlet = PS_WRITE_CMDLETS.get(word)\n    if cmdlet in ("set-content", "add-content", "out-file", "new-item", "clear-content"):',
         '    cmdlet = None\n    if cmdlet in ("set-content", "add-content", "out-file", "new-item", "clear-content"):',
         "AutoGatesTest.test_user_folder_principle_table"),
        ("home variables",
         'path = re.sub(r"^(?:\\$\\{?HOME\\}?|\\$env:(?:USERPROFILE|HOME)|%USERPROFILE%|%HOME%)(?=/|$)", "~", path, flags=re.I)',
         "path = path", "AutoGatesTest.test_user_folder_principle_table"),
        ("ln source side", '"clc", "rmdir", "rd", "ln", "link", "shred"):', '"clc", "rmdir", "rd", "shred"):',
         "AutoGatesTest.test_the_whole_user_folder_is_user_only"),
        ("baseline", "    base = _baseline(top)\n    rels = sorted(set(rels))",
         "    base = _git(top, \"rev-parse\", \"HEAD\")\n    rels = sorted(set(rels))",
         "test_review_committed_script_and_index_flags"),
        ("baseline reflog", 'return base if sha == base and TRUSTED_REFLOG.match(subject) else ""',
         "return base", "test_reverify_b_forged_baseline_is_not_trusted"),
        ("baseline origin url", 'if not base or not re.match(r"^(?:https|ssh|git)://|^[\\w.-]+@[\\w.-]+:", url):',
         "if not base:", "test_reverify_b_forged_baseline_is_not_trusted"),
        ("replace objects", 'NO_REPLACE = "--no-replace-objects"', 'NO_REPLACE = "--no-pager"',
         "test_reverify_b_forged_baseline_is_not_trusted"),
        ("ref commands", "if _rewrites_refs(sub, sargs, args[:len(args) - len(rest)]):", "if False:",
         "test_reverify_b_baseline_ref_commands_need_a_person"),
        (".git writes", 'elif ".git" in [part.lower() for part in (*p.parts, *Path(os.path.realpath(str(p))).parts)]:', "elif False:",
         "test_reverify_b_baseline_ref_commands_need_a_person"),
        ("index flags", ' and flags.get(r) == "H"', "", "test_review_committed_script_and_index_flags"),
        ("build inputs", 'if not _clean_build_inputs(cwd, "gradle") or not _clean_script(toks[0], cwd, None):', "if False:", "test_review_changed_build_inputs"),
        ("ignored npm inputs", 'NPM_INPUTS = ("package.json", "package-lock.json", "npm-shrinkwrap.json", ".npmrc")',
         'NPM_INPUTS = ("package.json", "package-lock.json", "npm-shrinkwrap.json")',
         "test_reverify_f_trusted_npm_script_env_and_ignored_inputs"),
        ("environment", 'out.append(_finding("opaque", seg, reason="환경 변수 접두가 실행 동작을 바꿀 수 있음"))',
         "pass", "test_review_environment_prefixes"),
        ("same-line environment", "if not trusted and _changes_env(words):", "if False:",
         "test_reverify_c_environment_changed_on_the_same_line"),
        ("cd after keywords", "words = _lead(tokens(seg))", "words = tokens(seg)", "test_reverify_d_cd_variants"),
        ("package runners", 'out.append(_finding("opaque", seg, reason="허용 목록 밖 패키지 실행기"))', "pass",
         "test_reverify_e_package_runners_and_npm_options"),
        ("npm global options", "i += 2 if args[i] in NPM_OPTS_WITH_ARG else 1", "break",
         "test_reverify_e_package_runners_and_npm_options"),
        ("npm name", 'if re.search(r"deploy|release|publish|push", name, re.I):',
         "if False:", "test_review_npm_deploy_scripts"),
        ("npm body", "out.extend(classify_command(body, cwd, root, depth + 1, trusted=bool(allowed)))",
         "out.extend([])", "test_review_npm_deploy_scripts"),
        ("unittest paths", "return _unittest_args(args[isolated + 2:], cwd) and", "return True and",
         "test_reverify_g_h_unittest_paths_interpreter_names_and_shadowing"),
        ("script siblings", 'if _git(top, "ls-files", "--others", "-z", "--", spec):', "if False:",
         "test_reverify_g_h_unittest_paths_interpreter_names_and_shadowing"),
        # (interpreter names: removed in round 4 — an unrecognised pythonw is now opaque by default ask, so the
        #  mutation only makes the guard stricter)
        # 4차: 기본 ask 구조
        ("default ask", "if not explained and not trusted:", "if False:", "test_r4_unlisted_programs_modules_and_scripts_ask"),
        # 인터프리터 공통 판정(_script_run_verdict)도 python -m <다른 모듈>을 막는다 — 두 층을 함께 없애야 의미 있는 변형
        ("python -m other modules",
         ('reason = f"python -m {module}은 자동 허용 목록 밖(unittest만 허용)"',
          'word == "python" and args[:2] == ["-m", "am"] and _own_am(cwd) or not script_form'),
         ("ok = True",
          'word == "python" and args[:1] == ["-m"] or not script_form'),
         "test_r4_unlisted_programs_modules_and_scripts_ask"),
        ("unknown git subcommand", 'if not re.fullmatch(r"-.*", sub):', "if False:", "test_r4_unlisted_programs_modules_and_scripts_ask"),
        ("gh groups", 'if pos and (pos[0] not in GH_GROUPS or pos[0] == "auth" and pos[1:2] != ["status"]):', "if False:",
         "test_r4_unlisted_programs_modules_and_scripts_ask"),
        ("wrappers", "toks = drop_opts(toks[1:], with_value)[positional:]", "break", "test_r4_wrappers_are_analysed_not_trusted"),
        ("xargs arguments", 'if ctx.get("stdin_args") and word not in STDIN_ARGS_SAFE:', "if False:", "test_r4_wrappers_are_analysed_not_trusted"),
        ("find -exec", "if _word(inner[0]) not in STDIN_ARGS_SAFE:", "if False:", "test_r4_wrappers_are_analysed_not_trusted"),
        ("escapes kept while lexing", "        cmd = bash_escapes(cmd)\n", "        cmd = restore(bash_escapes(cmd))\n",
         "test_r4_escaped_quote_does_not_hide_a_command"),
        ("unittest shadowing", '(isolated or not _shadowed(cwd, "unittest"))', "True", "test_r4_unittest_shadowing"),
        ("read-only npm first", "allowed = not readonly and ", "allowed = ", "test_r4_read_only_npm_runs_no_git_and_npm_test_few"),
        ("variable arguments", "if not trusted and word not in READ_ONLY and re.search(", "if False and re.search(",
         "test_r4_git_default_ask"),
        ("git config keys", "            if not GIT_SAFE_CONFIG.match(key):", "            if False:", "test_r4_git_default_ask"),
        ("in-tree hooks", "if sub in GIT_RUNS_HOOKS and not _hooks_clean(where):", "if False:", "test_r4_in_tree_hooks_must_match_baseline"),
        ("git option analysis", 'out += _git_options(sub, sargs, seg, cwd, where, root)',
         'out += []', 'test_t4_git_execution_options'),
        ("git output targets", 'targets.append((out_long[name], val))',
         'pass', 'test_t4_output_paths'),
        ("read tool output targets", 'targets += _output_operands(word, args)',
         'pass', 'test_t4_output_paths'),
        ("cmd secret expansion", 'out += _cmd_variables(" ".join(args), seg)',
         'out += []', 'test_t4_secret_expansions'),
        ("powershell env drive", 'if m and (not m.group(1) or re.search(r"[*?\\[]", m.group(1)) or SECRET_NAME.search(m.group(1))):',
         'if False:', 'test_t4_secret_expansions'),
        ("sibling explanation", 'if blockers:', 'if False:', 'test_t4_sibling_message'),
        ("stdin output tools", 'STDIN_ARGS_SAFE = READ_ONLY - {"sort", "uniq", "tree", "rg", "diff", "date", "file"}',
         'STDIN_ARGS_SAFE = READ_ONLY', 'test_t4_hooks_and_unknown_outputs'),
        # T10 auto_gates — "Class.test" runs a test outside BuildAllowlistTest
        ("auto_gates approve list", 'if any(f["kind"] == "approve" and f.get("gate") not in auto for f in findings):',
         'if any(f["kind"] == "approve" and False for f in findings):',
         "AutoGatesTest.test_am_approve_for_listed_gate_needs_no_prompt"),
        # 이 매니저의 am인지는 인터프리터 공통 판정(_script_run_verdict)과 approve 분기 두 곳에서 본다 — 둘 다 없애야 의미 있는 변형
        ("auto_gates approve own am",
         ('ok, reason = gate is None or (python and _own_am(cwd)), ',
          'word == "python" and args[:2] == ["-m", "am"] and _own_am(cwd) or not script_form'),
         ('ok, reason = True, ',
          'word == "python" and args[:2] == ["-m", "am"] or not script_form'),
         "AutoGatesTest.test_am_approve_for_listed_gate_needs_no_prompt"),
        ("auto_gates approve options", "            if a.startswith(\"-\"):\n                return None\n            pos.append(a)",
         "            pos.append(a)", "AutoGatesTest.test_am_approve_for_listed_gate_needs_no_prompt"),
        ("auto_gates gate list", 'automatic = [f for f in missing if f["slug"] and f["gate"] in auto]',
         'automatic = [f for f in missing if f["slug"]]', "AutoGatesTest.test_unlisted_deploy_still_blocked"),
        ("auto_gates mixed commands", "    if not missing:  # 묻는 작업이", "    if True:  # 묻는 작업이",
         "AutoGatesTest.test_unlisted_deploy_still_blocked"),
        ("guard.json is a state file", "        if target == protected or protected.startswith(target + os.sep):\n            return True",
         "        if False:\n            return True", "AutoGatesTest.test_agents_cannot_change_the_setting"),
        ("auto_gates protected tree", "    if protected:\n        msg = \"[am guard] 상태 파일(승인 기록)",
         "    if False:\n        msg = \"[am guard] 상태 파일(승인 기록)",
         "AutoGatesTest.test_git_rewriting_the_manager_tree_is_never_automatic"),
        ("folders holding state files", "_is_state_file(a, cwd, root) or _holds_state_file(a, cwd, root) for a in args",
         "_is_state_file(a, cwd, root) for a in args", "AutoGatesTest.test_agents_cannot_change_the_setting"),
        # T12 code_execution — 사용자 설정이 allow일 때만, 글자 위험 신호·사용자 폴더·디코드는 그대로
        ("code_execution default ask", '_code_execution_policy(root) == "allow"', "True",
         "CodeExecutionSettingTest.test_default_still_asks"),
        ("code_execution only when allowed", 'strict = [f for f in opaque if not (code_allow and f.get("code_exec"))]',
         'strict = [f for f in opaque if not f.get("code_exec")]', "CodeExecutionSettingTest.test_default_still_asks"),
        # 18a93fe: 본문 위험 신호는 _code_risks 한 함수로 모았다(인라인·heredoc·파이프·별칭 공통)
        ("code_execution keeps risk signals", "if label not in RELAXED_SKIP and re.search(pattern, text, re.I)]", "if False]",
         "CodeExecutionSettingTest.test_allow_keeps_deploy_and_risk_signals"),
        # 디코드는 본문(_code_risks)과 명령줄 전체 두 곳에서 본다 — 파이프 앞 단계도 본문이 되었으므로 둘 다 없애야 의미 있는 변형
        ("code_execution keeps decode",
         ("    if re.search(CODE_EXEC_DECODE, text, re.I):", "if relaxed and re.search(CODE_EXEC_DECODE, command, re.I):"),
         ("    if False:", "if False:"),
         "CodeExecutionSettingTest.test_allow_keeps_deploy_and_risk_signals"),
        ("code_execution keeps user folder", "    risks += [label for label, pattern in CODE_EXEC_RISK_SIGNALS",
         "    risks += [label for label, pattern in ()", "CodeExecutionSettingTest.test_allow_keeps_forbidden_user_folder_and_state_files"),
        # PR #18 Codex 검토 6건 — 인라인·heredoc·파이프·저장 별칭이 같은 판정
        ("code_execution heredoc body", 'out.append(_finding("body", head, body=body))', "pass",
         "CodeExecutionSameVerdictTest.test_deploy_output_same_verdict_every_form"),
        ("code_execution body findings decided",
         'for f in findings if f["kind"] == "body" and (r := _code_risks(f["body"]))]',
         'for f in findings if f["kind"] == "body" and False and (r := _code_risks(f["body"]))]',
         "CodeExecutionSameVerdictTest.test_deploy_output_same_verdict_every_form"),
        ("code_execution pipe producers", 'if piped[index] and any(f.get("stdin_program") for f in found):', "if False:",
         "CodeExecutionSameVerdictTest.test_deploy_output_same_verdict_every_form"),
        ("code_execution stored alias body", "code_exec=True, body=alias,", 'code_exec=True, body="",',
         "CodeExecutionSameVerdictTest.test_stored_alias_body_checked_like_inline"),
        ("code_execution alias keeps checking", 'reason="명령 안에서 git 별칭을 새로 정의"))\n                continue',
         'reason="명령 안에서 git 별칭을 새로 정의"))\n                return out',
         "CodeExecutionSameVerdictTest.test_inline_alias_does_not_skip_later_checks"),
        ("code_execution bypass flags", '("승인 우회 옵션", "|".join(re.escape(f) for f in sorted(BYPASS_FLAGS))',
         '("승인 우회 옵션", "(?!x)x"', "CodeExecutionSameVerdictTest.test_bypass_flags_in_code_body"),
        ("code_execution word boundary", 'r"\\b(?:" + pattern + r")\\b") for pattern, _ in TRIPWIRES]',
         "pattern) for pattern, _ in TRIPWIRES]", "CodeExecutionSameVerdictTest.test_safe_code_allowed_every_form"),
        ("code_execution script findings", 'return _finding("opaque", seg, reason=reason, code_exec=True, body=body, **kw)',
         'return _finding("opaque", seg, reason=reason, code_exec=False, body=body, **kw)',
         "CodeExecutionSettingTest.test_allow_runs_code_and_records"),
        ("code_execution rebase exec only", 'rebase_exec = sub == "rebase" and ', "rebase_exec = False and ",
         "CodeExecutionSettingTest.test_allow_runs_code_and_records"),
    ]
    killed = 0
    for label, old, new, test in mutations:
        # a tuple of anchors mutates every layer of a deliberately doubled check at once
        pairs = list(zip(old, new)) if isinstance(old, tuple) else [(old, new)]
        mutated = source
        for o, n in pairs:
            if source.count(o) != 1:
                raise RuntimeError("Mutation anchor changed: " + label)
            mutated = mutated.replace(o, n)
        try:
            exec(compile(mutated, str(ROOT / "am/guard.py"), "exec"), guard.__dict__)
            cls, _, name = test.rpartition(".")
            result = unittest.TextTestRunner(stream=io.StringIO()).run(
                unittest.TestSuite([getattr(cases, cls or "BuildAllowlistTest")(name)]))
            caught = bool(result.failures) and not result.errors
            killed += caught
            print(label + (": killed" if caught else ": SURVIVED/ERROR"), flush=True)
        finally:
            exec(compile(source, str(ROOT / "am/guard.py"), "exec"), guard.__dict__)
    print(f"{killed}/{len(mutations)} killed")
    return 0 if killed == len(mutations) else 1


if __name__ == "__main__":
    sys.exit(main())
