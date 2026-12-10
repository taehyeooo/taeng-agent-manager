"""T23 4단계 준비: 서비스 레포용 점수 복사본(am review export)과 설치 묶음(kit/service-review/)."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
sys.path.insert(0, str(TESTS))
from am import review as R, review_core as C  # noqa: E402
import test_review as TR  # noqa: E402 — 임시 git 레포 도우미(RepoCase)를 같이 쓴다

KIT = TESTS.parent / "kit" / "service-review"
_HOME = tempfile.TemporaryDirectory()


def setUpModule():
    # test_review와 같이: 공통 기본값은 이 작업 폴더의 config/review.json을 커밋한 임시 가드 위치에서 읽는다
    home = TR.make_home(Path(_HOME.name) / "home", TR.CONFIG_FILE.read_text(encoding="utf-8"))
    pointer = Path(_HOME.name) / "pointer"
    pointer.write_text(str(home), encoding="utf-8")
    for p in (patch.object(R, "HOME_POINTER", pointer), patch.object(R, "gh_json", return_value=None)):
        p.start()
        unittest.addModuleCleanup(p.stop)
    unittest.addModuleCleanup(_HOME.cleanup)


class ExportTest(unittest.TestCase):
    def test_header_hash_and_determinism(self):
        a, b = R.export_text(), R.export_text()
        self.assertEqual(a, b)  # 결정론
        first, _, body = a.partition("\n")
        m = re.fullmatch(r"# review_risk version=(\S+) sha256=([0-9a-f]{64})", first)
        self.assertTrue(m, first)
        self.assertEqual(m.group(1), R.REVIEW_VERSION)
        self.assertEqual(m.group(2), hashlib.sha256(body.encode("utf-8")).hexdigest())
        self.assertTrue(body.startswith("# 원본: taeng-agent-manager am/review.py"))
        self.assertIn("직접 고치지 말고 매니저 레포에서 export", body.splitlines()[0])
        # 표준 라이브러리만 — 패키지 상대 불러오기·상태·gh·가드 위치에 기대지 않는다
        for bad in ("from .", "import state", "gh_json", "HOME_POINTER", "agent-manager/home"):
            self.assertNotIn(bad, body)
        self.assertEqual(body.count("DEFAULT_CONFIG = json.loads("), 1)
        self.assertNotIn("DEFAULT_CONFIG = None", body)
        self.assertTrue(body.endswith('if __name__ == "__main__":\n    import sys\n    sys.exit(standalone())\n'))

    def test_export_ignores_config_key_order(self):
        """설정 키 순서만 다르면 같은 바이트 — 순서가 바뀌어 sha256이 달라지면 모든 레포 copy-check가 '다름'이 된다."""
        def reorder(v):
            if isinstance(v, dict):
                return {k: reorder(v[k]) for k in reversed(list(v))}
            return [reorder(x) for x in v] if isinstance(v, list) else v
        cfg = R.load_config()
        flipped = reorder(cfg)
        self.assertNotEqual(list(flipped), list(cfg))  # 정말 순서가 다르다
        self.assertEqual(R.export_text(flipped), R.export_text(cfg))

    def test_embedded_config_is_the_default(self):
        ns = {}
        exec(compile(R.export_text().partition("\n")[2], "review_risk.py", "exec"), ns)  # noqa: S102 — 만든 글자 그대로
        self.assertEqual(ns["DEFAULT_CONFIG"], R.load_config())
        self.assertEqual(ns["REVIEW_VERSION"], R.REVIEW_VERSION)

    def test_cli_export_writes_same_bytes_twice(self):
        from am import cli
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / ".github" / "review" / "review_risk.py"
            for _ in range(2):
                with patch("sys.stdout"):
                    cli.main(["review", "export", str(out)])
                self.assertEqual(out.read_bytes(), R.export_text().encode("utf-8"))
            self.assertNotIn(b"\r\n", out.read_bytes())

    def test_copy_info(self):
        text = R.export_text()
        info = R.copy_info(text)
        self.assertEqual((info["version"], info["body_ok"]), (R.REVIEW_VERSION, True))
        self.assertFalse(R.copy_info(text.replace("def score_changes", "def score_changez"))["body_ok"])
        self.assertIsNone(R.copy_info("print('hi')\n"))


class CopyParityTest(TR.RepoCase):
    """복사본을 임시 git 레포에서 실행한 결과 = am review score의 등급·점수·이유."""

    def setUp(self):
        super().setUp()
        self.copy = Path(self.tmp.name) / "review_risk.py"  # 레포 밖에 둔다(Actions도 RUNNER_TEMP에서 실행)
        self.copy.write_bytes(R.export_text().encode("utf-8"))

    def run_copy(self, *args, copy=None):
        r = subprocess.run([sys.executable, "-I", str(copy or self.copy), "--base", "origin/main", "--head", "origin/feat/t",
                            "--repo", "me/app", *args], cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def both(self, files):
        mgr = self.score(files, repo_name="me/app")
        got = json.loads(self.run_copy("--json"))
        return mgr, got

    def main_files(self, files):
        TR.RuleFilesTest.main_files(self, files)

    def assertSame(self, mgr, got):
        for k in ("grade", "score", "reasons", "kind", "alt_grade", "pinned", "files", "lines", "version"):
            self.assertEqual(got[k], mgr[k], k)
        self.assertEqual(got["label"], C.LABELS[mgr["grade"]])

    def test_cases_match_manager_score(self):
        self.main_files({"CLAUDE.md": "@docs/rules.md\n", "docs/rules.md": "r\n",
                         ".github/review-risk.json": json.dumps({"sensitive_paths": ["(^|/)billing2/"]})})
        cases = {
            "문서만": {"README.md": "hello\nmore\n", "docs/guide.md": "x\n"},
            "테스트 동반 코드": {"src/app.py": "y\n" + TR.lines(20), "tests/test_app.py": TR.lines(31, "t")},
            "민감 경로": {"src/auth/login.py": "changed\n" + TR.lines(20)},
            "레포 설정 민감 경로": {"src/billing2/a.py": "x\n"},
            "고정 🔴": {".github/workflows/ci.yml": "on: push\n", "docs/a.md": "y\n"},
            "규칙 파일 @불러오기": {"docs/rules.md": "r\nweaker\n"},
            "큰 변경": {f"src/m{i}.py": TR.lines(30) for i in range(16)},
        }
        grades = set()
        for name, files in cases.items():
            with self.subTest(name):
                mgr, got = self.both(files)
                self.assertSame(mgr, got)
                grades.add(mgr["grade"])
        self.assertEqual(grades, {"green", "orange", "red"})

    def test_claude_dir_link_matches(self):
        TR.RuleFilesTest.main_symlink(self, ".claude", "tools/agent")
        self.main_files({"tools/agent/settings.json": "{}\n"})
        mgr, got = self.both({"tools/agent/settings.json": "{\"hooks\": 1}\n"})
        self.assertSame(mgr, got)
        self.assertEqual(mgr["grade"], "red")

    def test_tampered_copy_is_caught(self):
        """변형 검사: 복사본 배점 하나를 바꾸면 매니저 점수와 달라진다(비교 테스트가 실패를 잡는다)."""
        bad = Path(self.tmp.name) / "bad.py"
        bad.write_text(self.copy.read_text(encoding="utf-8").replace('"code": 25', '"code": 26'), encoding="utf-8")
        mgr = self.score({"src/new.py": "x\n"}, repo_name="me/app")
        got = json.loads(self.run_copy("--json", copy=bad))
        self.assertNotEqual(got["score"], mgr["score"])
        with self.assertRaises(AssertionError):
            self.assertSame(mgr, got)

    def test_markdown_and_plain(self):
        self.branch("feat/t", {"src/auth/login.py": "changed\n" + TR.lines(20)})
        md = self.run_copy("--markdown")
        self.assertTrue(md.startswith(C.COMMENT_MARK + "\n"))
        self.assertIn(f"version={R.REVIEW_VERSION}", md)
        self.assertIn("`risk:medium`", md)
        self.assertIn("| +65 |", md)
        plain = self.run_copy()
        self.assertIn("risk:medium 65점", plain)

    def test_non_utf8_console_still_prints_korean(self):
        """Windows Actions(cp1252 콘솔) 재현: 자식의 기본 출력 인코딩이 UTF-8이 아니어도 한국어 출력이 깨지지 않는다.
        -I는 PYTHON* 환경 변수를 무시하므로 이 사례만 -I 없이 PYTHONIOENCODING=cp1252·PYTHONUTF8=0으로 띄운다."""
        import os
        self.branch("feat/t", {"src/auth/login.py": "changed\n" + TR.lines(20)})
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env.update(PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        for args in ((), ("--json",), ("--markdown",), ("--base=-bad",)):
            with self.subTest(args):
                cmd = [sys.executable, str(self.copy), "--base", "origin/main", "--head", "origin/feat/t",
                       "--repo", "me/app", *args]
                r = subprocess.run(cmd, cwd=self.work, env=env, capture_output=True, text=True, encoding="utf-8")
                self.assertNotIn("UnicodeEncodeError", r.stderr)
                if args == ("--base=-bad",):
                    self.assertEqual(r.returncode, 2, r.stderr)
                    self.assertIn("커밋 이름을 쓸 수 없습니다", r.stderr)
                else:
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertIn("risk:medium", r.stdout)
                    if not args:
                        self.assertIn("65점", r.stdout)

    def test_rejects_option_like_refs_and_missing_config(self):
        r = subprocess.run([sys.executable, "-I", str(self.copy), "--base", "--output=/tmp/x", "--head", "HEAD"],
                           cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(r.returncode, 0)
        r = subprocess.run([sys.executable, "-I", str(Path(C.__file__)), "--base", "HEAD", "--head", "HEAD"],
                           cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.stdout, "")  # review_core.py 자체는 실행부가 없다(복사본만 실행)

    def test_missing_default_config_exits_2(self):
        """export를 거치지 않은 파일(DEFAULT_CONFIG = None)에 실행 줄만 붙이면 traceback이 아니라 안내와 종료 2."""
        raw = Path(self.tmp.name) / "raw.py"
        raw.write_text(Path(C.__file__).read_text(encoding="utf-8")
                       + '\n\nif __name__ == "__main__":\n    import sys\n    sys.exit(standalone())\n', encoding="utf-8")
        r = subprocess.run([sys.executable, "-I", str(raw), "--base", "HEAD", "--head", "HEAD"],
                           cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("기본 설정이 없습니다", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_git_diff_failure_exits_2(self):
        """base·head 기록이 없으면(fetch-depth 부족 등) 변경 없음(risk:low)으로 보이지 않고 종료 2."""
        r = subprocess.run([sys.executable, "-I", str(self.copy), "--base", "0" * 40, "--head", "origin/main", "--json"],
                           cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("git diff 실패", r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertNotIn("Traceback", r.stderr)

    def test_runs_outside_checkout_with_git_dir(self):
        """Actions처럼: 작업 폴더 밖(임시 폴더)에서 -I로, git은 GIT_DIR로 — 결과가 레포 안에서 돌린 것과 같다."""
        import os
        self.branch("feat/t", {"src/auth/login.py": "changed\n" + TR.lines(20)})
        inside = self.run_copy("--json")
        outside_dir = Path(self.tmp.name) / "runner-temp"
        outside_dir.mkdir()
        env = dict(os.environ, GIT_DIR=str(Path(self.work) / ".git"))
        r = subprocess.run([sys.executable, "-I", str(self.copy), "--base", "origin/main", "--head", "origin/feat/t",
                            "--repo", "me/app", "--json"], cwd=outside_dir, env=env, capture_output=True, text=True,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), json.loads(inside))


class MarkdownEscapeTest(unittest.TestCase):
    def test_reason_paths_cannot_mention_or_format(self):
        """판정 표 댓글의 이유 칸(PR이 정한 파일 경로가 들어감)은 코드 글자로 — @멘션·링크·마크다운이 되지 않는다."""
        res = {"grade": "red", "score": 100, "kind": "pinned", "files": 2, "lines": 3, "version": "6",
               "reasons": [[100, "고정 🔴: packages/@org/team/CODEOWNERS"], [0, "민감: src/**x**/`y`|z [a](http://e)"]]}
        md = C.markdown(res, "a" * 40, "b" * 40)
        rows = [line for line in md.splitlines() if line.startswith("| +100 |") or line.startswith("|  |")]
        self.assertEqual(len(rows), 2, md)
        for row in rows:
            cell = row.split(" | ", 1)[1].rsplit(" |", 1)[0]
            self.assertTrue(cell.startswith("`") and cell.endswith("`"), cell)
            self.assertNotIn("`", cell[1:-1])  # 안쪽 백틱은 바꿔 코드 글자가 끊기지 않게
            self.assertNotIn("|", cell)  # 표 칸이 갈리지 않게
        self.assertIn("`고정 🔴: packages/@org/team/CODEOWNERS`", md)


class ApplyLabelTest(unittest.TestCase):
    def test_lower_label_keeps_manager_grade(self):
        """라벨이 매니저 위험 등급보다 낮으면 매니저 값 유지 — 등급·이유·점수 그대로, 둘 다 기록."""
        for mgr, label in (("red", "green"), ("red", "orange"), ("orange", "green")):
            with self.subTest(mgr=mgr, label=label):
                res = {"grade": mgr, "score": 42, "reasons": [[42, "원래 이유"]]}
                R.apply_label(res, label)
                self.assertEqual((res["grade"], res["manager_grade"], res["actions_grade"]), (mgr, mgr, label))
                self.assertEqual(res["reasons"], [[42, "원래 이유"]])
                self.assertEqual(res["score"], 42)
                self.assertNotIn("warnings", res)


class CopyStatusTest(TR.RepoCase):
    def put_copy(self, text):
        TR.write(self.work, R.COPY_PATH, text)
        self.commit("copy")
        TR.git(self.work, "push", "-q", "origin", "main")

    def test_missing_same_different(self):
        self.assertEqual(R.copy_status(str(self.work))["status"], "missing")
        text = R.export_text()
        self.put_copy(text)
        self.assertEqual(R.copy_status(str(self.work))["status"], "same")
        # 예전 버전(첫 줄·본문이 다른 정상 복사본)
        old_body = text.partition("\n")[2].replace(f'REVIEW_VERSION = "{R.REVIEW_VERSION}"', 'REVIEW_VERSION = "6"', 1)
        self.put_copy(f"# review_risk version=6 sha256={hashlib.sha256(old_body.encode()).hexdigest()}\n" + old_body)
        st = R.copy_status(str(self.work))
        self.assertEqual(st["status"], "different")
        self.assertIn("version=6", st["reason"])
        # 손으로 고친 복사본(첫 줄은 그대로, 본문만 바뀜)
        self.put_copy(text.replace('"code": 25', '"code": 1'))
        st = R.copy_status(str(self.work))
        self.assertEqual(st["status"], "different")
        self.assertIn("손으로", st["reason"])
        self.put_copy("print('x')\n")
        self.assertIn("형식", R.copy_status(str(self.work))["reason"])
        self.put_copy("")  # 빈 파일도 '없음'이 아니라 형식 다름
        self.assertEqual(R.copy_status(str(self.work))["status"], "different")

    def test_read_failures_are_unknown_not_pass(self):
        """T23 수정 2: 읽기 실패를 '없음'(지금처럼 통과)으로 보지 않는다 — 'unknown'이면 merge_auto_ok가 거절한다."""
        self.put_copy(R.export_text())
        self.assertEqual(R.copy_status(str(self.work))["status"], "same")
        cases = {
            "레포 경로 없음": (None, "origin/main"),
            "없는 폴더": (str(Path(self.tmp.name) / "nope"), "origin/main"),
            "git 레포 아님": (self.tmp.name, "origin/main"),
            "가져오지 않은 ref": (str(self.work), "origin/never-fetched"),
        }
        for name, (repo, ref) in cases.items():
            with self.subTest(name):
                st = R.copy_status(repo, ref=ref)
                self.assertEqual(st["status"], "unknown", st)
                self.assertTrue(st["reason"])
        with patch.object(R, "_git", return_value=None):  # git 명령 자체가 실패
            self.assertEqual(R.copy_status(str(self.work))["status"], "unknown")
        with patch.object(R, "export_text", side_effect=R.ReviewError("설정 없음")):
            self.assertEqual(R.copy_status(str(self.work))["status"], "unknown")

    def fail_only(self, command):
        """_git 중 command(ls-tree·show)만 실패시킨다 — 앞 단계(rev-parse)는 진짜로 통과."""
        real = R._git

        def fake(repo, *args, **kw):
            return None if args and args[0] == command else real(repo, *args, **kw)
        return patch.object(R, "_git", side_effect=fake)

    def test_ls_tree_and_show_failures_are_unknown(self):
        """T24(T23 낮음 지적): ls-tree 실패·git show 실패도 'missing'(통과)이 아니라 'unknown'."""
        for copy in (False, True):  # 복사본이 없는 레포에서도 ls-tree 실패는 '없음'이 아니다
            if copy:
                self.put_copy(R.export_text())
            with self.subTest(copy=copy), self.fail_only("ls-tree"):
                st = R.copy_status(str(self.work))
                self.assertEqual(st["status"], "unknown", st)
                self.assertIn("파일 목록", st["reason"])
        with self.fail_only("show"):
            st = R.copy_status(str(self.work))
            self.assertEqual(st["status"], "unknown", st)
            self.assertIn(R.COPY_PATH, st["reason"])
        self.assertEqual(R.copy_status(str(self.work))["status"], "same")  # 패치를 풀면 그대로


class KitTest(unittest.TestCase):
    def test_files_exist(self):
        for name in ("pull_request_template.md", "REVIEW.md", "review-risk.yml", "CODEOWNERS", "README.md"):
            self.assertTrue((KIT / name).is_file(), name)

    def test_workflow_is_display_only(self):
        text = (KIT / "review-risk.yml").read_text(encoding="utf-8")
        low = text.lower()
        for bad in ("merge", "approve", "curl", "wget", "http://", "https://", "github-script", "secrets."):
            self.assertNotIn(bad, low, bad)
        perms = re.search(r"^permissions:\n((?:  .+\n)+)", text, re.M).group(1)
        self.assertEqual(sorted(line.strip() for line in perms.splitlines()),
                         ["contents: read", "issues: write", "pull-requests: write"])
        self.assertEqual(text.count("permissions:"), 1)  # 작업 단위로 권한을 넓히지 않는다
        uses = re.findall(r"uses:\s*(\S+)", text)
        self.assertEqual(sorted(u.split("@")[0] for u in uses), ["actions/checkout", "actions/setup-python"])
        for u in uses:
            self.assertRegex(u, r"@[0-9a-f]{40}$")  # 커밋 SHA로 고정
        self.assertIn("types: [opened, synchronize, reopened, ready_for_review]", text)
        self.assertIn("fetch-depth: 0", text)
        self.assertIn("head.repo.full_name == github.repository", text)  # 포크 PR은 라벨·댓글 건너뜀
        self.assertIn('git show "$BASE:.github/review/review_risk.py"', text)  # base의 복사본으로 계산
        self.assertIn(C.COMMENT_MARK, text)
        self.assertNotIn("| head", text)  # pipefail에서 SIGPIPE로 단계가 실패하지 않게
        for label in C.LABELS.values():
            self.assertIn(label, text)

    @staticmethod
    def run_lines():
        """워크플로 run: 블록의 셸 줄(주석 제외)."""
        text = (KIT / "review-risk.yml").read_text(encoding="utf-8")
        out, inside, indent = [], False, 0
        for line in text.splitlines():
            m = re.match(r"^(\s*)run: \|\s*$", line)
            if m:
                inside, indent = True, len(m.group(1))
                continue
            if inside and line.strip() and len(line) - len(line.lstrip()) <= indent:
                inside = False
            if inside and line.strip() and not line.strip().startswith("#"):
                out.append(line.strip())
        return out

    def test_every_python_call_is_isolated(self):
        """PR이 루트에 넣은 json.py 등이 끼어들지 않게: 모든 python/python3 호출은 -I, 인라인 코드(-c) 없음."""
        lines = self.run_lines()
        calls = [ln for ln in lines if re.search(r"(^|[\s;&|(])python3?(\s|$)", ln)]
        self.assertGreaterEqual(len(calls), 2, lines)
        for ln in calls:
            for m in re.finditer(r"(?:^|[\s;&|(])python3?((?:\s+\S+)*)", ln):
                args = m.group(1).split()
                self.assertTrue(args and args[0] == "-I", ln)
                self.assertNotIn("-c", args, ln)
                self.assertEqual(args[1], '"$copy"', ln)  # base에서 꺼낸 복사본만 실행
        self.assertIn('copy="$RUNNER_TEMP/review_risk.py"', lines)
        self.assertIn('cd "$RUNNER_TEMP"', lines)  # 작업 폴더 밖에서
        self.assertIn('export GIT_DIR="$GITHUB_WORKSPACE/.git"', lines)
        self.assertTrue(any(ln.startswith("jq -r '.label'") for ln in lines))  # 라벨은 파이썬 대신 jq

    def test_no_pr_checkout_code_is_executed(self):
        """체크아웃(PR 코드)의 파일을 복사·실행하는 줄이 없다 — 점수 코드는 git show $BASE로만 꺼낸다."""
        lines = self.run_lines()
        for ln in lines:
            with self.subTest(ln):
                self.assertNotRegex(ln, r"(^|\s)(cp|mv|ln|install)\s")  # PR 파일을 복사해 실행하는 길(예전 cp 대안)
                self.assertNotRegex(ln, r"(^|[\s;&|])(bash|sh|source|\.)\s+[^-]")  # 스크립트 파일 실행
                self.assertNotRegex(ln, r"(^|[\s;&|])\./")  # ./script
                self.assertNotRegex(ln, r"\b(node|npm|npx|pip|make|ruby|perl)\b")
        shows = [ln for ln in lines if ln.startswith("git show")]
        self.assertEqual(shows, ['git show "$BASE:.github/review/review_risk.py" > "$copy"'])

    def test_no_copy_on_base_is_high_without_running_pr_code(self):
        """T24(T23 낮음 지적): base에 복사본이 없으면(else 분기) PR 파일로 계산하지 않고 risk:high로 둔다."""
        text = (KIT / "review-risk.yml").read_text(encoding="utf-8")
        m = re.search(r'^(\s*)if git cat-file -e "\$BASE:\.github/review/review_risk\.py" 2>/dev/null; then\n(.*?)^\1else\n(.*?)^\1fi\n',
                      text, re.M | re.S)
        self.assertTrue(m, "복사본 있음/없음 분기를 찾지 못함")
        then, other = m.group(2), m.group(3)
        self.assertIn("python3 -I", then)
        code = [ln.strip() for ln in other.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertIn('echo "risk:high" > "$RUNNER_TEMP/label"', code)
        self.assertNotRegex(other, r"risk:(low|medium)")
        self.assertNotRegex(other, r"\b(python3?|git|bash|sh|jq)\b")  # PR 쪽 코드·파일을 실행하거나 꺼내지 않는다
        self.assertNotIn("$HEAD", other)
        self.assertIn("계산 안 함", other)
        self.assertIn('> "$RUNNER_TEMP/risk.md"', other)

    def test_actions_use_node24_releases(self):
        """T24: Node.js 20 지원 종료 경고를 없앤 버전(공식 릴리스 태그의 커밋 SHA)."""
        text = (KIT / "review-risk.yml").read_text(encoding="utf-8")
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", text)
        self.assertIn("actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0", text)

    def test_local_run_goes_through_manager(self):
        """서비스 레포 작업자가 복사본을 직접 돌리면 가드가 막는다 — 안내서는 매니저의 am review score로 대신하게 한다."""
        readme = (KIT / "README.md").read_text(encoding="utf-8")
        self.assertIn("am review score", readme)
        self.assertIn("로컬 실행은 매니저의 `am review score`로 대신한다", readme)
        guide = (TESTS.parent / "docs" / "review-guide.md").read_text(encoding="utf-8")
        self.assertIn("로컬 실행은 매니저의 `am review score`로 대신한다", guide)

    def test_first_comment_id_selection(self):
        """`| head` 대신 쓰는 첫 줄 고르기 줄을 실제 bash로 돌린다 — 빈 값은 새 댓글, 여러 줄이면 첫 id만."""
        import os
        import shutil
        if os.name == "nt" or not shutil.which("bash"):
            self.skipTest("bash 없음(Windows는 WSL 대리 실행 파일일 수 있어 건너뜀)")
        line = next(ln for ln in self.run_lines() if ln.startswith('id="${ids'))
        for ids, want in (("", ""), ("111", "111"), ("111\n222", "111"), ("111\n222\n333\n", "111")):
            with self.subTest(ids=ids):
                r = subprocess.run(["bash", "-c", f'set -euo pipefail\nids="$1"\n{line}\nprintf "%s" "$id"', "x", ids],
                                   capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout, want)

    def test_codeowners_and_templates(self):
        owners = (KIT / "CODEOWNERS").read_text(encoding="utf-8")
        self.assertTrue(owners.startswith("# 표시용 — 보호 규칙은 켜지 않음"))
        for path in ("/REVIEW.md", "/.github/workflows/", "/.github/review/", "/.github/review-risk.json", "CODEOWNERS"):
            self.assertIn(path, owners)
        self.assertTrue(all(line.endswith("@taehyeooo") for line in owners.splitlines() if line and not line.startswith("#")))
        pr = (KIT / "pull_request_template.md").read_text(encoding="utf-8")
        for part in ("## Summary", "## 변경 사항", "## Test Plan", "<테스트 명령>"):
            self.assertIn(part, pr)
        review = (KIT / "REVIEW.md").read_text(encoding="utf-8")
        for part in ("## 목적", "R-01", "R-02", "## 검사 명령", "## 위험 경로", ".github/review-risk.json", "## 있었던 일",
                     "| 날짜 | PR | 무슨 일 | 배운 것 |", "## 판정 기준 요약", "🟢", "🟠", "🔴", "고정 🔴"):
            self.assertIn(part, review)
        readme = (KIT / "README.md").read_text(encoding="utf-8")
        for part in ("am review export", "am review copy-check", "## 설치 순서", "## 확인 방법"):
            self.assertIn(part, readme)


if __name__ == "__main__":
    unittest.main()
