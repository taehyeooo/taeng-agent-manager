"""리뷰 위험 점수(T19 1단계)와 review.json 판정(T21 2단계). 점수는 이 모듈의 score()만 계산한다 — 바깥에서 점수를 넣는 길은 없다.

- (T23) 순수 계산(분류·점수·등급·규칙 파일 판정·레포 설정 병합)은 am/review_core.py에 있다 — 이 모듈은 git·gh·가드 위치로
  입력을 모아 그 함수들을 부르고, 상태 기록·review.json·보정·복사본 내보내기(export)·버전 확인(copy-check)을 맡는다.
- 비교 기준은 최신 origin/main과 GitHub에 올라간 작업 브랜치: score()는 먼저 `git fetch origin main <브랜치>`를 부른 뒤
  origin/main...origin/<브랜치>(merge-base 기준)를 읽는다. PR 번호가 있으면 그 PR의 head 브랜치·head 커밋·base(main)가
  계산한 것과 같은지 gh로 확인하고, 다르면 판정을 남기지 않는다(--pr 오타, 아직 올리지 않은 커밋).
- 판정 순서·규칙 파일·레포 설정의 규칙은 am/review_core.py의 설명을 본다.
- 공통 기본값(config/review.json)은 작업 트리가 아니라 가드 위치 레포의 origin/main(없으면 HEAD)에서 읽는다.
- 레포별 설정(.github/review-risk.json)은 작업 브랜치가 아니라 origin/main에서 읽는다 — 작업자가 자기 PR에서 약하게 고쳐도 효과가 없다.
- 서비스 레포에 둘 점수 코드 복사본은 .github/review/review_risk.py(`am review export`로 만든다) — 어디에 있든 고정 🔴.
  (T23) PR에 Actions가 붙인 risk:* 라벨이 있으면 매니저 위험 등급과 비교해 높은 쪽을 쓴다.
"""
import hashlib
import json
import re
import subprocess
from pathlib import Path

from . import review_core as C
from . import state as S
from .review_core import (  # noqa: F401 — 예전처럼 review.<이름>으로 쓰는 곳(테스트·state)을 위해 다시 내보낸다
    COMMENT_MARK, COPY_PATH, EXTRA_KEYS, GRADES, IMPORT_DEPTH, IMPORT_RE, KINDS, LABELS, LINK_DEPTH, MARK, REPO_SETTINGS,
    REVIEW_VERSION, TEXT_DOC_RE, _imports, _match, _merge_extra, _rank, _tree_paths, classify, extra_for, grade_of,
    is_docs, is_rule_file, is_sensitive, is_test, points_for, score_changes, worst)

HOME_POINTER = Path.home() / ".config" / "agent-manager" / "home"  # 가드 위치 기록(읽기만). 테스트는 이 값을 바꾼다
CONFIG_REL = "config/review.json"
# 브랜치 이름(T24): 글자는 이것만 — `#`(trova-backend의 `타입/#이슈-설명`)·`+`·`@`는 허용.
# refspec을 깨는 `:`·`*`, git이 거부하는 `~ ^ ? [ \`·공백·제어 문자, 셸 문자는 글자 목록 밖이라 거부된다.
BRANCH_RE = re.compile(r"[A-Za-z0-9._/#+@-]+")


def valid_branch(name):
    """git check-ref-format --branch와 같은 판단(글자 목록 밖은 거부) + fetch refspec·셸에 안전한 이름만 True.
    거부: 빈 이름·`-`로 시작·`..`·`@{`·이름 `@`·`/`로 시작·끝·`//`·`.`으로 시작하는 마디·`.`으로 끝·`.lock`으로 끝나는 마디."""
    if not isinstance(name, str) or not BRANCH_RE.fullmatch(name):
        return False
    if name.startswith(("-", "/")) or name.endswith(("/", ".")) or name == "@":
        return False
    if ".." in name or "@{" in name or "//" in name:
        return False
    return not any(part.startswith(".") or part.endswith(".lock") for part in name.split("/"))


class ReviewError(S.StateError):
    pass


def config_file(root=None):
    return Path(root or S.ROOT) / CONFIG_REL


def guard_home():
    """가드 위치(~/.config/agent-manager/home에 적힌 매니저 레포). 기록이 없으면 이 am 패키지의 레포."""
    try:
        text = Path(HOME_POINTER).read_text(encoding="utf-8").strip()
    except OSError:
        text = ""
    return Path(text) if text and Path(text).is_dir() else S.ROOT


def load_config(root=None):
    """공통 기본값 — 가드 위치 레포의 origin/main, 없으면 HEAD에 커밋된 config/review.json.
    작업 트리 파일은 쓰지 않는다(작업 중인 브랜치에서 배점을 약하게 고쳐도 판정에 효과가 없게).
    git에 아직 한 번도 커밋되지 않은 경우(새 기기·임시 폴더)에만 파일을 읽는다. root는 쓰지 않는다(하위 호환)."""
    home = guard_home()
    for ref in ("origin/main", "HEAD"):
        out = _git(home, "show", f"{ref}:{CONFIG_REL}", check=False)
        if out:
            return json.loads(out)
    for f in (config_file(home), config_file()):
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    raise ReviewError(f"점수 기본값 파일이 없습니다: {config_file(home)}")


def _git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise ReviewError(f"git {' '.join(args[:2])} 실패: {r.stderr.strip()[:200]}")
    return r.stdout if not r.returncode else None


def fetch_main(repo, branch=None):
    """비교 전에 origin/main과 (주면) 작업 브랜치를 GitHub에서 새로 가져온다. 브랜치가 올라가 있지 않으면 실패."""
    specs = ["+refs/heads/main:refs/remotes/origin/main"]
    if branch:
        if not valid_branch(branch):
            raise ReviewError(f"브랜치 이름을 쓸 수 없습니다: {branch}")
        specs.append(f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
    _git(repo, "fetch", "--quiet", "--no-tags", "origin", *specs)


def gh_json(args, cwd=None):
    """gh … --json 결과(dict). 실패하면 None. 테스트는 이 함수를 바꾼다."""
    try:
        r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=str(cwd) if cwd and Path(cwd).is_dir() else None, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode:
        return None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def _repo_args(repo_name):
    return ["-R", repo_name] if repo_name and re.fullmatch(r"[\w.-]+/[\w.-]+", repo_name) else []


def pr_view(repo, repo_name, pr):
    """그 PR의 head 브랜치·head 커밋·base 브랜치(dict). 읽지 못하면 None."""
    num = S._pr_number(pr)
    if not num:
        return None
    return gh_json(["pr", "view", num, *_repo_args(repo_name), "--json", "headRefName,headRefOid,baseRefName"], cwd=repo)


def pr_merged_at(repo, repo_name, pr):
    """PR이 실제로 병합된 시각(GitHub mergedAt). 읽지 못하면 None."""
    num = S._pr_number(pr)
    if not num:
        return None
    out = gh_json(["pr", "view", num, *_repo_args(repo_name), "--json", "mergedAt"], cwd=repo)
    return (out or {}).get("mergedAt") or None


def pr_risk_label(repo, repo_name, pr):
    """(T23) PR에 Actions가 붙인 risk:low|medium|high 라벨 → 등급(green|orange|red). 읽지 못했거나 없으면 None.
    여러 개면 가장 높은 것."""
    num = S._pr_number(pr)
    if not num:
        return None
    out = gh_json(["pr", "view", num, *_repo_args(repo_name), "--json", "labels"], cwd=repo)
    labels = (out or {}).get("labels")
    names = {x.get("name") for x in labels if isinstance(x, dict)} if isinstance(labels, list) else set()
    found = [g for g, label in LABELS.items() if label in names]
    return worst(*found) if found else None


def apply_label(res, label_grade):
    """(T23) 매니저 위험 등급과 Actions 라벨 등급 중 높은 쪽을 위험 등급으로. 둘 다 결과에 남긴다(점수 숫자는 매니저 계산 그대로)."""
    res["manager_grade"] = res["grade"]
    res["actions_grade"] = label_grade
    if label_grade is None:
        res["warnings"] = res.get("warnings", []) + ["PR에 risk:* 라벨이 없어(또는 읽지 못해) 매니저 위험 점수만 씁니다"]
        return res
    if _rank(label_grade) > _rank(res["grade"]):
        res["grade"] = label_grade
        res["reasons"] = res["reasons"] + [[0, f"Actions 라벨 {LABELS[label_grade]}가 매니저 판정({res['manager_grade']})보다 "
                                               "높아 높은 쪽을 씀"]]
    return res


def rev(repo, name):
    out = _git(repo, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", check=False)
    return out.strip() if out else None


def branch_heads(repo, branch):
    """작업 브랜치가 지금 가리키는 커밋들(로컬·원격 추적 중 있는 것). 없으면 빈 집합."""
    if not repo or not valid_branch(branch) or not Path(repo).is_dir():
        return set()
    return {h for h in (rev(repo, f"refs/heads/{branch}"), rev(repo, f"refs/remotes/origin/{branch}")) if h}


def _reader(repo, ref):
    """기준 ref의 파일 하나를 읽는 함수(review_core에 넘김) — 링크면 대상 글자. 없으면 None."""
    return lambda path: _git(repo, "show", f"{ref}:{path}", check=False)


def repo_settings(repo, ref="origin/main"):
    """대상 레포의 .github/review-risk.json — 기준 ref(origin/main)에서만. 없거나 읽지 못하면 {}(공통 기본값만)."""
    return C.parse_settings(_reader(repo, ref)(REPO_SETTINGS))


def _tree(repo, ref):
    """ref의 파일 목록 → {경로: git 모드}. 읽지 못하면 {}."""
    return C.parse_tree(_git(repo, "ls-tree", "-r", "-z", ref, check=False))


def rule_sets(repo, cfg, ref="origin/main"):
    """Claude가 실제로 읽는 규칙 파일 중 불러오기·링크로 들어오는 것 → {"files", "dirs", "missing"} — review_core.rule_sets_from.
    작업 브랜치가 아니라 main 기준 — PR에서 CLAUDE.md의 불러오기를 지워도 그 PR의 판정은 바뀌지 않는다."""
    return C.rule_sets_from(_tree(repo, ref), _reader(repo, ref), cfg)


def rule_files(repo, cfg, ref="origin/main"):
    """rule_sets의 파일 목록(있는 파일 + main에 아직 없는 불러오기 대상) — 폴더 링크는 rule_sets의 dirs."""
    sets = rule_sets(repo, cfg, ref)
    return sorted(sets["files"] + sets["missing"])


def diff_files(repo, base, head):
    """base...head(merge-base 기준) 변경 → [{path, added, deleted, new}]. 바이너리는 0줄."""
    common = ["--no-renames", "--no-ext-diff", "--no-textconv", "-z", f"{base}...{head}"]
    return C.parse_numstat(_git(repo, "diff", "--numstat", *common) or "",
                           _git(repo, "diff", "--name-only", "--diff-filter=A", *common) or "")


def check_pr(repo, repo_name, pr, branch, head):
    """PR의 head 브랜치 = 작업 브랜치, head 커밋 = 계산한 head, base = main. 아니면 ReviewError(판정을 남기지 않음)."""
    ref = S.pr_ref(pr)
    info = pr_view(repo, repo_name, pr)
    if not info:
        raise ReviewError(f"{ref} 정보를 GitHub에서 읽지 못했습니다(gh pr view) — 판정을 남기지 않습니다")
    if info.get("headRefName") != branch:
        raise ReviewError(f"{ref}의 브랜치({info.get('headRefName')})가 작업 브랜치({branch})와 다릅니다 — PR 번호를 확인하세요")
    if info.get("baseRefName") != "main":
        raise ReviewError(f"{ref}는 main이 아니라 {info.get('baseRefName')}에 합치는 PR입니다")
    if info.get("headRefOid") != head:
        raise ReviewError(f"{ref}의 head 커밋({str(info.get('headRefOid'))[:8]})이 GitHub 작업 브랜치({head[:8]})와 다릅니다 — "
                          "올리지 않은 커밋이 있거나 다른 PR입니다")


def score(repo, branch, root=None, repo_name=None, pr=None):
    """origin/main과 작업 브랜치를 새로 가져온 뒤 origin/main...origin/<branch>를 점수로.
    PR 번호를 주면 그 PR이 이 브랜치·이 head·main 대상인지 확인한다. 바깥에서 점수를 넣는 인수는 없다."""
    if not repo or not Path(repo).is_dir():
        raise ReviewError(f"로컬 레포가 없습니다: {repo}")
    if not branch:
        raise ReviewError("작업 브랜치가 기록되지 않았습니다 — am task set --branch")
    cfg = load_config()
    fetch_main(repo, branch)
    head = rev(repo, f"refs/remotes/origin/{branch}")
    if not head:
        raise ReviewError(f"GitHub에서 브랜치를 찾지 못했습니다: {branch}")
    local = rev(repo, f"refs/heads/{branch}")
    if local and local != head:
        raise ReviewError(f"로컬 {branch}({local[:8]})가 GitHub({head[:8]})와 다릅니다 — 올리지 않은 커밋이 있으면 먼저 올리세요")
    if pr:
        check_pr(repo, repo_name, pr, branch, head)
    base = (_git(repo, "merge-base", "origin/main", head) or "").strip()
    res = C.score_tree(diff_files(repo, "origin/main", head), cfg, _tree(repo, "origin/main"), _reader(repo, "origin/main"),
                       repo_name)
    res.update(base_sha=base, head_sha=head, pr=S.pr_ref(pr) if pr else None)
    if pr:  # T23: Actions 라벨(risk:*)이 더 높으면 높은 쪽 — 둘 다 기록
        apply_label(res, pr_risk_label(repo, repo_name, pr))
    return res


def verdict_record(res):
    """작업에 남길 판정(review_verdict). source: risk-only — 위험 점수만(am review score). 자동 병합 대상이 아니다."""
    return {**{k: res[k] for k in VERDICT_KEEP if k in res}, "at": S.now(), "source": "risk-only"}


VERDICT_KEEP = ("version", "score", "grade", "alt_grade", "reasons", "pinned", "kind", "base_sha", "head_sha", "pr", "files", "lines",
                "manager_grade", "actions_grade")


# ---- 2단계: 검증 워커의 review.json (T21) ----
# 검증 워커가 자기 작업 폴더의 .am-review/review.json에 쓴다(커밋 안 함). 매니저가 am review record로 검사·판정·기록한다.
SEVERITIES = ("높음", "중간", "낮음")
LENSES = ("정확성", "테스트", "보안", "규칙")
ASSESS_KEYS = ("intent", "architecture", "tests")
ASSESS_NAMES = {"intent": "의도", "architecture": "아키텍처", "tests": "테스트"}
TOP_KEYS = {"version", "pr", "head_sha", "reviewer", "intent", "architecture", "assessments", "findings", "dropped"}
FINDING_KEYS = {"severity", "lens", "location", "summary", "scenario"}
FINDING_OPTIONAL = {"scenario", "verdict"}  # reviewflow가 PLAUSIBLE 표시를 남길 수 있다
LIMITS = {"intent": 2000, "architecture": 2000, "reason": 1000, "location": 300, "summary": 1000, "scenario": 2000,
          "findings": 200, "file_bytes": 512 * 1024}
SEVERITY_GRADE = {"높음": "red", "중간": "orange", "낮음": "green"}
SHA_RE = re.compile(r"[0-9a-f]{40}")
REVIEWER_RE = re.compile(r"(claude|codex):ctx_[0-9a-f]+")


def _text(errors, where, value, limit, empty_ok=False):
    if not isinstance(value, str) or (not empty_ok and not value.strip()):
        errors.append(f"{where}: 글자여야 합니다" + ("" if empty_ok else "(비어 있으면 안 됨)"))
    elif len(value) > limit:
        errors.append(f"{where}: {limit}자를 넘습니다({len(value)}자)")


def validate_review(doc):
    """review.json 형식 검사 — 하나라도 어기면 ReviewError(모든 문제를 한 번에)."""
    if not isinstance(doc, dict):
        raise ReviewError("review.json은 JSON 객체여야 합니다")
    errors = []
    missing = sorted(TOP_KEYS - set(doc))
    if missing:
        errors.append("빠진 키: " + ", ".join(missing))
    unknown = sorted(set(doc) - TOP_KEYS)
    if unknown:
        errors.append("알 수 없는 키: " + ", ".join(unknown))
    if "version" in doc and doc["version"] != 1:
        errors.append("version은 1이어야 합니다")
    if "pr" in doc and (isinstance(doc["pr"], bool) or not isinstance(doc["pr"], int) or doc["pr"] <= 0):
        errors.append("pr은 PR 번호(양의 정수)여야 합니다")
    if "head_sha" in doc and not (isinstance(doc["head_sha"], str) and SHA_RE.fullmatch(doc["head_sha"])):
        errors.append("head_sha는 소문자 40자리 커밋 해시여야 합니다")
    if "reviewer" in doc and not (isinstance(doc["reviewer"], str) and REVIEWER_RE.fullmatch(doc["reviewer"])):
        errors.append("reviewer는 '<모델>:ctx_<검증 워커 dispatch id>' 형식이어야 합니다 (예: claude:ctx_1a2b)")
    for k in ("intent", "architecture"):
        if k in doc:
            _text(errors, k, doc[k], LIMITS[k])
    a = doc.get("assessments")
    if "assessments" in doc:
        if not isinstance(a, dict) or set(a) != set(ASSESS_KEYS):
            errors.append("assessments는 intent·architecture·tests 세 칸만 있는 객체여야 합니다")
        else:
            for k in ASSESS_KEYS:
                v = a[k]
                if not isinstance(v, dict) or set(v) != {"grade", "reason"}:
                    errors.append(f"assessments.{k}: grade·reason 두 칸이어야 합니다")
                    continue
                if v["grade"] not in GRADES:
                    errors.append(f"assessments.{k}.grade: green|orange|red 중 하나")
                _text(errors, f"assessments.{k}.reason", v["reason"], LIMITS["reason"])
    fs = doc.get("findings")
    if "findings" in doc:
        if not isinstance(fs, list):
            errors.append("findings는 목록이어야 합니다")
        elif len(fs) > LIMITS["findings"]:
            errors.append(f"findings가 {LIMITS['findings']}개를 넘습니다")
        else:
            for i, f in enumerate(fs):
                where = f"findings[{i}]"
                if not isinstance(f, dict):
                    errors.append(f"{where}: 객체여야 합니다")
                    continue
                miss = sorted(FINDING_KEYS - FINDING_OPTIONAL - set(f))
                if miss:
                    errors.append(f"{where}: 빠진 키 " + ", ".join(miss))
                # 그 밖의 키(reviewflow의 evidence·id·검증 결과 등)는 받되 판정·보고에 쓰지 않는다(T22). 크기는 파일 한도가 막는다
                if f.get("severity") not in SEVERITIES:
                    errors.append(f"{where}.severity: {'|'.join(SEVERITIES)} 중 하나")
                if f.get("lens") not in LENSES:
                    errors.append(f"{where}.lens: {'|'.join(LENSES)} 중 하나")
                for k in ("location", "summary"):
                    if k in f:
                        _text(errors, f"{where}.{k}", f[k], LIMITS[k])
                if "scenario" in f:
                    _text(errors, f"{where}.scenario", f["scenario"], LIMITS["scenario"], empty_ok=True)
                if "verdict" in f and f["verdict"] not in ("CONFIRMED", "PLAUSIBLE"):
                    errors.append(f"{where}.verdict: CONFIRMED|PLAUSIBLE 중 하나")
    if "dropped" in doc and (isinstance(doc["dropped"], bool) or not isinstance(doc["dropped"], int) or doc["dropped"] < 0):
        errors.append("dropped는 0 이상의 정수여야 합니다")
    if errors:
        raise ReviewError("review.json 형식 오류 — 기록하지 않습니다:\n  - " + "\n  - ".join(errors))
    return doc


REVIEW_DIR = ".am-review"


def check_review_path(path, repo):
    """--review-json은 그 프로젝트 레포(또는 그 레포의 git worktree — 검증 워커 작업 폴더)의 .am-review/ 아래 파일만(T22 7).
    링크·`..`를 모두 풀어(resolve) 비교한다 — .am-review 안의 링크가 밖을 가리키면 거절. → 풀린 경로."""
    try:
        f = Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        raise ReviewError(f"review.json을 찾지 못했습니다: {path}")
    if not f.is_file():
        raise ReviewError(f"review.json이 파일이 아닙니다: {path}")
    out = _git(repo, "worktree", "list", "--porcelain", check=False) or ""
    trees = [line[len("worktree "):] for line in out.splitlines() if line.startswith("worktree ")]
    for w in trees or [str(repo)]:
        try:
            f.relative_to(Path(w).resolve() / REVIEW_DIR)
            return f
        except (ValueError, OSError):
            continue
    raise ReviewError(f"review.json은 프로젝트 레포({repo})나 그 작업 폴더(git worktree)의 {REVIEW_DIR}/ 아래에 있어야 합니다: {path}")


def load_review(path):
    """→ (doc, 원본 바이트). 읽지 못하거나 너무 크거나 JSON이 아니면 ReviewError."""
    f = Path(path)
    try:
        data = f.read_bytes()
    except OSError as e:
        raise ReviewError(f"review.json을 읽지 못했습니다: {path} ({type(e).__name__})")
    if len(data) > LIMITS["file_bytes"]:
        raise ReviewError(f"review.json이 너무 큽니다({len(data)}바이트 > {LIMITS['file_bytes']})")
    try:
        doc = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise ReviewError(f"review.json이 JSON이 아닙니다: {type(e).__name__}")
    return validate_review(doc), data


def check_binding(doc, head, pr, by):
    """review.json이 이 기록과 같은 대상을 말하는가 — head_sha == --head, pr == 작업 PR, reviewer == --by."""
    if doc["head_sha"] != head:
        raise ReviewError(f"review.json의 head_sha({doc['head_sha'][:8]})가 --head({head[:8]})와 다릅니다 — 검증한 커밋을 확인하세요")
    if str(doc["pr"]) != str(S._pr_number(pr)):
        raise ReviewError(f"review.json의 pr({doc['pr']})이 작업의 PR({S.pr_ref(pr) if pr else '없음'})과 다릅니다")
    if doc["reviewer"] != by:
        raise ReviewError(f"review.json의 reviewer({doc['reviewer']})가 --by({by})와 다릅니다")


def finding_counts(doc):
    return {s: sum(f["severity"] == s for f in doc["findings"]) for s in SEVERITIES}


def combine(risk, doc):
    """전체 판정 = 가장 나쁜 신호: 위험 점수 등급, 평가 3개, 지적(높음 → 🔴, 중간 → 🟠, 낮음 → 영향 없음).
    지적의 위치가 바뀐 파일 밖이어도 그대로 센다. 검증자는 위험 점수보다 낮출 수 없다(가장 나쁜 것을 고르므로).
    → {grade, risk_grade, review_grade, red_cause, reasons}
    red_cause: 🔴일 때 그 원인 — "review"(지적 높음·평가 red, 검증 내용) 또는 "risk"(위험 점수만). review=fail은 "review"일 때만."""
    counts = finding_counts(doc)
    assess = {k: doc["assessments"][k]["grade"] for k in ASSESS_KEYS}
    review_grade = worst(*assess.values(), *(SEVERITY_GRADE[f["severity"]] for f in doc["findings"]))
    grade = worst(risk["grade"], review_grade)
    reasons = [f"위험 점수 {MARK[risk['grade']]} {risk['score']}점 ({risk['kind']})"]
    reasons += [f"{ASSESS_NAMES[k]} 평가 {MARK[g]}: {doc['assessments'][k]['reason']}" for k, g in assess.items()]
    reasons.append("지적 " + " · ".join(f"{s} {n}" for s, n in counts.items()))
    cause = None
    if grade == "red":
        cause = "review" if review_grade == "red" else "risk"
    return {"grade": grade, "risk_grade": risk["grade"], "review_grade": review_grade, "red_cause": cause,
            "reasons": reasons, "assessments": assess, "counts": counts}


def security_high(doc):
    """보안 관점 높음 지적이 있는가 — 있으면 security는 fail로 강제."""
    return any(f["lens"] == "보안" and f["severity"] == "높음" for f in doc["findings"])


def review_verdict_record(risk, doc, combined, source_path, copy_rel, data):
    """am review record가 남길 판정: 위험 점수 기록 + 검증 내용. source: review — 자동 병합은 이 판정만."""
    rec = {k: risk[k] for k in VERDICT_KEEP if k in risk}
    rec.update(grade=combined["grade"], risk_grade=combined["risk_grade"], review_grade=combined["review_grade"],
               red_cause=combined["red_cause"], assessments=combined["assessments"], finding_counts=combined["counts"],
               dropped=doc["dropped"], reviewer=doc["reviewer"], verdict_reasons=combined["reasons"],
               review_json={"source": str(source_path), "copy": copy_rel, "sha256": hashlib.sha256(data).hexdigest()},
               at=S.now(), source="review")
    return rec


def red_cause_text(v):
    """🔴 이유를 사람 말로 — 위험 점수 때문인지 검증 내용 때문인지."""
    if (v or {}).get("grade") != "red":
        return ""
    if v.get("source") != "review":
        return "위험 점수(검증 기록 전)"
    return "검증 내용(지적 높음·평가 🔴)" if v.get("red_cause") == "review" else "위험 점수만(검증 내용은 🔴 아님 — 사람 병합)"


def _line(text):
    """내용 한 줄로 — 줄바꿈(\\r·\\n 등)을 빈칸으로 바꿔 제목·목록·표를 끼워 넣지 못하게, 맨 앞 '#'은 글자로."""
    one = " ".join(str(text).split())
    return "\\" + one if one.startswith("#") else one


def _cell(text):
    return _line(str(text).replace("|", "/"))


def review_doc(v, root=None):
    """검증 판정이 가리키는 review.json 복사본(projects/<slug>/reviews/…). 읽지 못하거나 모양이 다르면 None."""
    copy = ((v or {}).get("review_json") or {}).get("copy")
    if not copy:
        return None
    try:
        doc = json.loads((Path(root or S.ROOT) / copy).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(doc, dict) and isinstance(doc.get("intent"), str) and isinstance(doc.get("architecture"), str)
            and isinstance(doc.get("findings", []), list)):
        return None
    return doc


def show_markdown(p, t, root=None):
    """🔴 보고용 마크다운: 의도, 아키텍처, 전체 판정과 이유, 지적 표. root: 복사본이 있는 매니저 레포."""
    v = t.get("review_verdict") or {}
    if v.get("source") != "review":
        raise ReviewError(f"{t['id']}: 검증 판정(am review record)이 없습니다 — 위험 점수만 있거나 판정 전입니다")
    doc = review_doc(v, root)
    L = [f"## {p['slug']} {t['id']} 리뷰 판정 — {MARK.get(v['grade'], '?')} {v['grade']}"
         + (f" ({S.pr_ref(t['pr'])})" if t.get("pr") else ""), ""]
    if doc:
        L += ["### 의도", _line(doc["intent"]), "", "### 아키텍처", _line(doc["architecture"]), ""]
    else:
        L += ["(review.json 복사본을 읽지 못해 의도·아키텍처를 보여 줄 수 없습니다)", ""]
    L += ["### 전체 판정과 이유", f"- 전체: {MARK.get(v['grade'], '?')} {v['grade']}"]
    if v["grade"] == "red":
        L.append(f"- 🔴 이유: {red_cause_text(v)}")
    L += [f"- {_line(r)}" for r in v.get("verdict_reasons", [])]
    L += [f"  - 위험 점수 이유: {_line(why)}" for pts, why in v.get("reasons", []) if pts]
    L += [f"- 수정 루프: {t.get('fix_rounds', 0)}/{S.MAX_FIX_ROUNDS}", ""]
    L += ["### 지적", "| 심각도 | 관점 | 위치 | 내용 | 실패 상황 |", "|---|---|---|---|---|"]
    rows = [f"| {f['severity']} | {f['lens']} | {_cell(f['location'])} | {_cell(f['summary'])} | {_cell(f.get('scenario', ''))} |"
            for f in sorted((doc or {}).get("findings", []), key=lambda f: SEVERITIES.index(f["severity"]))]
    L += rows or ["| (지적 없음) | | | | |"]
    return "\n".join(L)


# ---- 5단계 LEARN (T25): 판정에서 배울 것 제안 — 반영은 서비스 레포 작업 워커의 REVIEW.md PR(고정 🔴 → 사용자 병합) ----
# 계기(하나라도 맞으면): red(검증 내용으로 🔴) · rejected(사용자 병합 반려) · flag(사용자 문제 제기) · fixed(수정 루프 뒤 병합).
# fixed는 다른 계기가 없을 때만 — 그 밖(🟢/🟠·수정 없이 병합)은 '배울 것 없음'(기록하지 않음, 매 PR마다 늘지 않게).
LEARN_TRIGGERS = ("red", "rejected", "flag", "fixed")
RULE_TRIGGERS = ("red", "rejected", "flag")  # 규칙 제안까지 만드는 계기 — fixed는 '있었던 일' 한 줄만
RULE_ROW_RE = re.compile(r"^\|\s*R-(\d+)\s*\|", re.M)
RULE_ID_RE = re.compile(r"R-(\d+)")
NO_LEARN = "배울 것 없음 — 🟢/🟠이고 수정 없이 병합됐거나, 🔴·반려·문제 제기·수정 루프가 없습니다(기록하지 않음)"


def learn_triggers(t):
    """이 작업에 맞는 계기들(우선순위 순). 없으면 []."""
    v = t.get("review_verdict") or {}
    found = []
    if v.get("source") == "review" and v.get("grade") == "red" and v.get("red_cause") == "review":
        found.append("red")
    if t.get("review_rejections"):
        found.append("rejected")
    if t.get("review_flags"):
        found.append("flag")
    if not found and t.get("fix_rounds", 0) >= 1 and t.get("status") == "done":
        found.append("fixed")
    return found


def pick_trigger(t, forced=None):
    """→ (계기, 이미 있는 제안). 아직 이 head로 기록하지 않은 첫 계기를 고르고, 모두 기록돼 있으면 첫 계기의 기존 제안(멱등).
    계기가 없으면 (None, None)."""
    head = (t.get("review_verdict") or {}).get("head_sha")
    cands = [forced] if forced else learn_triggers(t)
    for c in cands:
        if not S.find_learn(t, head, c):
            return c, None
    return (cands[0], S.find_learn(t, head, cands[0])) if cands else (None, None)


def trigger_text(trigger, t):
    return {"red": "🔴 검증 내용(지적 높음·평가 🔴)", "rejected": "사용자가 병합을 반려함", "flag": "사용자가 문제를 제기함",
            "fixed": f"수정 루프 {t.get('fix_rounds', 0)}회 뒤 병합"}.get(trigger, trigger)


def next_rule_id(repo, taken=()):
    """다음 규칙 번호 — 프로젝트 레포 origin/main:REVIEW.md 규칙 표의 가장 큰 R 번호 + 1(읽기만, fetch 안 함).
    taken: 아직 반영 전(proposed·approved)인 다른 제안의 번호 — 겹치지 않게 함께 센다. → (id, 경고 or None)
    로컬 레포가 없거나 파일을 읽지 못하면 ('R-??', 경고). 파일은 있는데 R 줄이 없으면 R-01."""
    if not repo or not Path(repo).is_dir():
        return "R-??", "이 기기에 로컬 레포가 없어 REVIEW.md 규칙 번호를 읽지 못했습니다 — 번호는 반영 PR에서 정합니다"
    text = _git(repo, "show", "origin/main:REVIEW.md", check=False)
    if text is None:
        return "R-??", "origin/main:REVIEW.md를 읽지 못했습니다(파일이 없거나 fetch 전) — 번호는 반영 PR에서 정합니다"
    nums = [int(x) for x in RULE_ROW_RE.findall(text)]
    nums += [int(m.group(1)) for x in taken for m in [RULE_ID_RE.fullmatch(str(x))] if m]
    return f"R-{max(nums, default=0) + 1:02d}", None


def _short(text, limit=80):
    one = " ".join(str(text or "").split())
    return one if len(one) <= limit else one[:limit - 1] + "…"


def _key_findings(doc):
    """높음 → 중간 순 지적(낮음 제외)."""
    fs = [f for f in (doc or {}).get("findings", []) if isinstance(f, dict) and f.get("severity") in ("높음", "중간")]
    return sorted(fs, key=lambda f: SEVERITIES.index(f["severity"]))


def _pending_rule_ids(p):
    return [(e.get("rule") or {}).get("id") for t in p.get("tasks", []) for e in t.get("learn", [])
            if e.get("status") in ("proposed", "approved") and (e.get("rule") or {}).get("id")]


def learn_proposal(p, t, trigger, root=None, rule=None, why=None, today=None):
    """제안 하나(기록 전) → (entry, warnings). entry = {trigger, head_sha, pr, incident, rule|None}."""
    if (rule or why) and trigger not in RULE_TRIGGERS:
        raise ReviewError(f"--rule·--why는 규칙 제안이 있는 계기({', '.join(RULE_TRIGGERS)})에서만 씁니다 — 지금 계기: {trigger}")
    v = t.get("review_verdict") or {}
    doc = review_doc(v, root) if v.get("source") == "review" else None
    key = _key_findings(doc)
    notes = {"flag": [f.get("note") for f in t.get("review_flags", [])],
             "rejected": [r.get("note") for r in t.get("review_rejections", [])]}.get(trigger, [])
    note = next((n for n in reversed(notes) if n), "")
    merged = (t.get("merged_at") or "")[:10] if t.get("status") == "done" else ""
    date = merged or today or S.now()[:10]
    pr = S.pr_ref(t["pr"]) if t.get("pr") else "-"
    what = trigger_text(trigger, t)
    detail = [_short(f["summary"], 60) for f in key[:2]] or ([_short(note, 60)] if note else [])
    if detail:
        what += ": " + "; ".join(detail)
    warnings = []
    rule_rec = None
    if trigger in RULE_TRIGGERS:
        rid, w = next_rule_id(S.local_path(p, root), _pending_rule_ids(p))
        if w:
            warnings.append(w)
        if not rule:
            if key:
                rule = f"{key[0]['lens']} — {_short(key[0]['summary'], 80)} 같은 문제가 없는지 PR 전에 확인한다"
            elif note:
                rule = f"{_short(note, 80)} — 같은 일이 다시 없도록 PR 전에 확인한다"
            else:
                reasons = (doc or {}).get("assessments") or {}
                reds = [f"{ASSESS_NAMES.get(k, k)} 평가 🔴: " + _short((reasons.get(k) or {}).get("reason"), 60)
                        for k, g in (v.get("assessments") or {}).items() if g == "red"]
                rule = (reds[0] + " — 같은 판단이 나오지 않게 PR 전에 확인한다") if reds else \
                    "검증에서 🔴가 나온 원인을 PR 전에 확인한다(매니저가 문장을 다듬으세요)"
        evidence = [{"severity": f["severity"], "lens": f.get("lens"), "location": f.get("location"),
                     "summary": _short(f.get("summary"), 200)} for f in key[:5]]
        rule_rec = {"id": rid, "text": rule.strip(), "why": (why or f"{pr} {trigger_text(trigger, t)} ({date})").strip(),
                    "evidence": evidence}
        learned = f"{rid}: {_short(rule_rec['text'], 100)}"
    elif key:
        learned = f"PR 전에 확인할 것: {_short(key[0]['summary'], 80)}"
    else:
        learned = f"수정 루프 {t.get('fix_rounds', 0)}회 — 같은 실패가 반복되지 않게 작업 지시문에 확인 항목을 더한다"
    entry = {"trigger": trigger, "head_sha": v.get("head_sha"), "pr": pr if t.get("pr") else None,
             "incident": {"date": date, "pr": pr, "what": what, "learned": learned}, "rule": rule_rec}
    return entry, warnings


def learn_markdown(p, t, e, warnings=(), state_note=""):
    """사용자에게 그대로 보여 줄 제안(승인 요청 형식 규칙 — 인용 블록·기울임 없음)."""
    inc = e["incident"]
    L = [f"## 배울 것 제안 — {p['slug']} {t['id']} ({inc['pr']})", ""]
    L += [f"경고: {w}" for w in warnings]
    if warnings:
        L.append("")
    extra = " — " + state_note if state_note else ""
    L += ["| 항목 | 내용 |", "|---|---|", f"| 계기 | {_cell(trigger_text(e['trigger'], t))} |",
          f"| 상태 | {e.get('status', 'proposed')} (제안 {e.get('n', '?')}번){extra} |", "",
          "### '있었던 일' 한 줄 초안", "| 날짜 | PR | 무슨 일 | 배운 것 |", "|---|---|---|---|",
          f"| {_cell(inc['date'])} | {_cell(inc['pr'])} | {_cell(inc['what'])} | {_cell(inc['learned'])} |", ""]
    r = e.get("rule")
    if r:
        L += [f"### 규칙 제안 초안 — {r['id']}", "| ID | 규칙 | 왜 |", "|---|---|---|",
              f"| {_cell(r['id'])} | {_cell(r['text'])} | {_cell(r['why'])} |", ""]
        if r.get("evidence"):
            L += ["근거 지적", "| 심각도 | 관점 | 위치 | 내용 |", "|---|---|---|---|"]
            L += [f"| {_cell(x['severity'])} | {_cell(x.get('lens'))} | {_cell(x.get('location'))} | {_cell(x.get('summary'))} |"
                  for x in r["evidence"]]
        else:
            L.append("근거 지적: 없음(사용자 답·판정 이유에서 만든 초안)")
        L.append("")
    L.append(f"반영하려면: 사용자 승인 후 그 레포 작업 워커에게 REVIEW.md PR을 맡깁니다(규칙 표·'있었던 일' 표에 한 줄씩 추가, "
             f"고정 🔴라 병합도 사용자 승인). 기록: am review learn-set {p['slug']} {t['id']} {e.get('n', '<n>')} "
             "--status approved --note \"<사용자 답>\"")
    return "\n".join(L)


# ---- 보정: main의 최근 병합에 점수를 다시 매긴다 (읽기만, fetch하지 않음) ----

def _main_ref(repo):
    return "origin/main" if rev(repo, "origin/main") else "main"


def recent_merges(repo, last=40, ref=None):
    """first-parent 기준 최근 병합 N건: 병합 커밋(M^1...M^2)과 스쿼시 병합 커밋(제목에 (#n), C^...C). → [(sha, 제목, base, head)]"""
    ref = ref or _main_ref(repo)
    out = _git(repo, "log", "--first-parent", "--format=%H%x00%P%x00%s", ref) or ""
    rows = []
    for line in out.splitlines():
        sha, parents, subject = (line.split("\0") + ["", ""])[:3]
        ps = parents.split()
        if len(ps) == 2:
            rows.append((sha, subject, ps[0], ps[1]))
        elif len(ps) == 1 and re.search(r"\(#\d+\)\s*$", subject):
            rows.append((sha, subject, ps[0], sha))
        if len(rows) >= last:
            break
    return rows


def _sensitive_dirs(repo, ref, cfg, extra):
    """기준 ref에서 민감 경로 파일이 있는 폴더들 — '민감 경로 근처'(같은 폴더) 판정용."""
    names = (_git(repo, "ls-tree", "-r", "--name-only", "-z", ref, check=False) or "").split("\0")
    return {str(Path(n).parent) for n in names if n and classify(n, cfg, extra) == "sensitive"}


def orange_type(res, files, near_dirs):
    if res["kind"] == "config":
        return "설정"
    if res["kind"] == "sensitive":
        return "민감 경로(기존 파일 수정)" if "(기존 파일 수정)" in res["reasons"][0][1] else "민감 경로(새 파일·문서)"
    if res["kind"] == "docs":
        return "큰 변경 가산(문서·테스트)"
    if any(str(Path(f["path"]).parent) in near_dirs for f in files):
        return "민감 경로 근처(일반 코드)"
    if any(r[1].startswith(("큰 변경", "파일 많음", "테스트 줄")) for r in res["reasons"]):
        return "일반 코드(큰 변경 가산)"
    return "일반 코드"


def calibrate(repo, last=40, root=None, repo_name=None, settings=None, cfg=None):
    """→ {name, ref, rows:[{sha, subject, result, orange_type}]}
    cfg: 보정 표만을 위한 기본값(병합 전 작업 폴더의 config/review.json을 미리 보는 테스트용). 판정(score)에는 이 길이 없다."""
    if not repo or not Path(repo).is_dir():
        raise ReviewError(f"로컬 레포가 없습니다: {repo}")
    cfg = cfg or load_config()
    ref = _main_ref(repo)
    extra = extra_for(cfg, repo_name, repo_settings(repo, ref), settings, rules=rule_sets(repo, cfg, ref))
    near = _sensitive_dirs(repo, ref, cfg, extra)
    rows = []
    for sha, subject, base, head in recent_merges(repo, last, ref):
        files = diff_files(repo, base, head)
        res = score_changes(files, cfg, extra)
        rows.append({"sha": sha, "subject": subject, "result": res,
                     "orange_type": orange_type(res, files, near) if res["grade"] == "orange" else None})
    return {"name": repo_name or Path(repo).name, "ref": ref, "rows": rows,
            "small_tested_green": bool(cfg.get("small_tested_green"))}


def summary(cal):
    rows = cal["rows"]
    count = lambda key, g: sum(r["result"][key] == g for r in rows)  # noqa: E731
    pinned = sum(r["result"]["pinned"] for r in rows)
    red_np = sum(r["result"]["grade"] == "red" and not r["result"]["pinned"] for r in rows)
    base_n = len(rows) - pinned
    # AGENTS.md·CLAUDE.md를 바꿔 🔴인 것(정책상 늘 🔴)까지 뺀 비율 — 배점으로 조정할 수 있는 부분만 보려고
    rules = sum(r["result"]["grade"] == "red" and not r["result"]["pinned"] and r["result"].get("agent_rules") for r in rows)
    rule_n = base_n - rules
    return {"n": len(rows), "green": count("grade", "green"), "orange": count("grade", "orange"), "red": count("grade", "red"),
            "pinned": pinned, "red_ratio": (red_np / base_n) if base_n else 0.0, "rule_red": rules,
            "red_ratio_no_rules": ((red_np - rules) / rule_n) if rule_n else 0.0,
            "alt_green": count("alt_grade", "green"), "alt_orange": count("alt_grade", "orange"), "alt_red": count("alt_grade", "red"),
            "orange_types": _tally(r["orange_type"] for r in rows if r["orange_type"])}


def _tally(items):
    out = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def calibrate_tables(cal):
    s = summary(cal)
    pct = f"{s['red_ratio'] * 100:.0f}%"
    L = [f"### {cal['name']} — 최근 병합 {s['n']}건 ({cal['ref']})", "",
         "표 1 — 지금 기준", "| 레포 | 표본 | 🟢 | 🟠 | 🔴 | 🔴 비율(고정 🔴 제외) | 고정 🔴 | 규칙 파일 🔴 | 🔴 비율(둘 다 제외) |",
         "|---|---|---|---|---|---|---|---|---|",
         f"| {cal['name']} | {s['n']} | {s['green']} | {s['orange']} | {s['red']} | {pct} | {s['pinned']} | {s['rule_red']} | "
         f"{s['red_ratio_no_rules'] * 100:.0f}% |", "",
         "표 2 — 🟠 종류별", "| 종류 | 건수 |", "|---|---|"]
    L += [f"| {k} | {v} |" for k, v in s["orange_types"].items()] or ["| (🟠 없음) | 0 |"]
    on = "켜짐 — 판정에 씀" if cal.get("small_tested_green") else "꺼짐 — 비교만"
    L += ["", f"표 3 — 대안 기준(민감·설정 아님, 50줄 이하, 테스트 함께 → 🟢; small_tested_green {on})",
          "| 기준 | 🟢 | 🟠 | 🔴 |", "|---|---|---|---|",
          f"| 지금 | {s['green']} | {s['orange']} | {s['red']} |", f"| 대안 | {s['alt_green']} | {s['alt_orange']} | {s['alt_red']} |", "",
          "| 병합 | 제목 | 신호 | 점수 | 종류 | 대안 |", "|---|---|---|---|---|---|"]
    for r in cal["rows"]:
        res = r["result"]
        L.append(f"| {r['sha'][:8]} | {r['subject'][:60].replace('|', '/')} | {MARK[res['grade']]} | {res['score']} | "
                 f"{res['kind']} | {MARK[res['alt_grade']]} |")
    return "\n".join(L)


# ---- 4단계 준비: 서비스 레포 복사본 (T23) ----
# 복사본 = 첫 줄(버전·본문 해시) + 안내 + am/review_core.py(DEFAULT_CONFIG에 기본 설정을 넣음) + 실행 줄.
# 매니저는 병합 전에 레포 main의 복사본 첫 줄이 지금 export 결과와 같은지 본다(copy_status) — 다르면 자동 병합 안 함.
COPY_HEADER_RE = re.compile(r"# review_risk version=(\S+) sha256=([0-9a-f]{64})")
COPY_NOTICE = (
    "# 원본: taeng-agent-manager am/review.py(점수 계산은 am/review_core.py) — 직접 고치지 말고 매니저 레포에서 export\n"
    "#   python -m am review export .github/review/review_risk.py   (기본 설정 config/review.json은 아래 DEFAULT_CONFIG)\n"
    "#   레포별 설정: 이 레포의 .github/review-risk.json(PR의 base 커밋에서 읽음)\n"
    "#   실행: python3 .github/review/review_risk.py --base <base sha> --head <head sha> [--json] [--markdown]\n")
CONFIG_MARKER = "DEFAULT_CONFIG = None\n"
COPY_DIFFERENT = "점수 복사본 버전 다름 — 맞추는 PR 먼저"
COPY_UNKNOWN = "점수 복사본을 확인하지 못함 — 사람 병합"


def export_text(cfg=None):
    """단독 실행 복사본의 글자(결정론 — 같은 코드·설정이면 같은 바이트). cfg를 안 주면 load_config()(가드 위치 origin/main)."""
    cfg = load_config() if cfg is None else cfg
    src = Path(C.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
    if src.count(CONFIG_MARKER) != 1:
        raise ReviewError("review_core.py에서 DEFAULT_CONFIG 줄을 찾지 못했습니다")
    blob = json.dumps(cfg, ensure_ascii=False, sort_keys=True, indent=1)
    lit = f"r'''{blob}'''" if "'''" not in blob and not blob.endswith("\\") else repr(blob)
    body = (COPY_NOTICE + src.replace(CONFIG_MARKER, f"DEFAULT_CONFIG = json.loads({lit})\n")
            + '\n\nif __name__ == "__main__":\n    import sys\n    sys.exit(standalone())\n')
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return f"# review_risk version={REVIEW_VERSION} sha256={digest}\n" + body


def copy_info(text):
    """복사본 글자 → {version, sha256, body_ok}(body_ok: 본문 해시가 첫 줄과 같은가). 첫 줄 형식이 아니면 None."""
    first, _, body = (text or "").partition("\n")
    m = COPY_HEADER_RE.fullmatch(first.strip())
    if not m:
        return None
    return {"version": m.group(1), "sha256": m.group(2),
            "body_ok": hashlib.sha256(body.encode("utf-8")).hexdigest() == m.group(2)}


def copy_status(repo, ref="origin/main", cfg=None):
    """레포 ref(origin/main)의 .github/review/review_risk.py가 지금 export 결과와 같은가 → {status, reason, found, want}.
    status: "same" | "different" | "missing"(복사본이 아직 없음 — 지금처럼) | "unknown"(읽기 실패 — 자동 병합 안 함).
    fetch하지 않는다(부르는 쪽이 필요하면 먼저). 'missing'은 ref를 읽었고 그 경로가 트리에 없을 때만이다 —
    레포가 없거나 git이 실패하면 '같음'·'없음'으로 통과시키지 않고 'unknown'(T23 수정 2: fail-open 막기)."""
    def unknown(why):
        return {"status": "unknown", "reason": why, "found": None, "want": None}
    if not repo or not Path(repo).is_dir():
        return unknown("이 기기에 로컬 레포가 없어 점수 복사본을 확인할 수 없습니다")
    if _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False) is None:
        return unknown(f"{ref}를 읽지 못했습니다(fetch했는지 확인)")
    listed = _git(repo, "ls-tree", "--name-only", ref, "--", COPY_PATH, check=False)
    if listed is None:
        return unknown(f"{ref}의 파일 목록을 읽지 못했습니다")
    if not listed.strip():
        return {"status": "missing", "reason": f"{ref}에 {COPY_PATH}가 없습니다", "found": None, "want": None}
    text = _git(repo, "show", f"{ref}:{COPY_PATH}", check=False)
    if text is None:
        return unknown(f"{ref}:{COPY_PATH}를 읽지 못했습니다")
    try:
        want = copy_info(export_text(cfg))
    except ReviewError as e:
        return unknown(f"지금 export 결과를 만들지 못했습니다: {e}")
    found = copy_info(text)
    if not found:
        reason = "첫 줄이 '# review_risk version=… sha256=…' 형식이 아닙니다"
    elif not found["body_ok"]:
        reason = "본문이 첫 줄의 해시와 다릅니다(복사본을 손으로 고침)"
    elif (found["version"], found["sha256"]) != (want["version"], want["sha256"]):
        reason = (f"레포 version={found['version']} sha256={found['sha256'][:12]} ≠ 지금 export "
                  f"version={want['version']} sha256={want['sha256'][:12]}")
    else:
        return {"status": "same", "reason": "같음", "found": found, "want": want}
    return {"status": "different", "reason": reason, "found": found, "want": want}
