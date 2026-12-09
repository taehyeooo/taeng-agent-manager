REVIEW_VERSION = "4"  # 서비스 레포 복사본과 맞추는 기준 — 점수 규칙을 바꾸면 올린다
"""리뷰 위험 점수(T19 1단계). 점수는 이 모듈의 score()만 계산한다 — 바깥에서 점수를 넣는 길은 없다.

- 비교 기준은 최신 origin/main과 GitHub에 올라간 작업 브랜치: score()는 먼저 `git fetch origin main <브랜치>`를 부른 뒤
  origin/main...origin/<브랜치>(merge-base 기준)를 읽는다. PR 번호가 있으면 그 PR의 head 브랜치·head 커밋·base(main)가
  계산한 것과 같은지 gh로 확인하고, 다르면 판정을 남기지 않는다(--pr 오타, 아직 올리지 않은 커밋).
- 판정 순서: 고정 🔴 → 민감 → 설정 → 일반 코드 → 문서·테스트. 문서는 실행되지 않는 확장자만.
- (T20) 실행되지 않는 문서는 민감 단어가 있어도 민감이 아니다(sensitive_docs만 민감). AGENTS.md·CLAUDE.md를 바꾼 PR은 🔴 기준 이상.
  파일 이름 형태의 테스트(*Test.java, test_*.py …)는 운영 소스 루트에서는 코드. 대안 기준은 small_tested_green으로 켠다.
- 공통 기본값(config/review.json)은 작업 트리가 아니라 가드 위치 레포의 origin/main(없으면 HEAD)에서 읽는다.
- 레포별 설정(.github/review-risk.json)은 작업 브랜치가 아니라 origin/main에서 읽는다 — 작업자가 자기 PR에서 약하게 고쳐도 효과가 없다.
  레포 설정은 고정 🔴·민감·설정 경로·민감 문서를 더할 수만 있고(내리는 길 없음), 배점은 공통 기본값(과 그 안의 repos.<이름>.points)만 쓴다.
- 서비스 레포에 둘 점수 코드 복사본의 이름은 review_risk.py(위치는 4단계에서 .github/review/) — 어디에 있든 고정 🔴.
"""
import json
import re
import subprocess
from pathlib import Path

from . import state as S

REPO_SETTINGS = ".github/review-risk.json"
GRADES = ("green", "orange", "red")
MARK = {"green": "🟢", "orange": "🟠", "red": "🔴"}
KINDS = ("pinned", "sensitive", "config", "code", "code-small-tested", "docs")
EXTRA_KEYS = ("pinned_paths", "sensitive_paths", "config_paths", "sensitive_docs")  # 레포 설정이 더할 수 있는 것 (더하기만)
HOME_POINTER = Path.home() / ".config" / "agent-manager" / "home"  # 가드 위치 기록(읽기만). 테스트는 이 값을 바꾼다
CONFIG_REL = "config/review.json"
BRANCH_RE = re.compile(r"[A-Za-z0-9._/-]+")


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
        if not BRANCH_RE.fullmatch(branch) or branch.startswith("-") or ".." in branch:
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


def rev(repo, name):
    out = _git(repo, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}", check=False)
    return out.strip() if out else None


def branch_heads(repo, branch):
    """작업 브랜치가 지금 가리키는 커밋들(로컬·원격 추적 중 있는 것). 없으면 빈 집합."""
    if not repo or not branch or not Path(repo).is_dir():
        return set()
    return {h for h in (rev(repo, f"refs/heads/{branch}"), rev(repo, f"refs/remotes/origin/{branch}")) if h}


def repo_settings(repo, ref="origin/main"):
    """대상 레포의 .github/review-risk.json — 기준 ref(origin/main)에서만. 없거나 읽지 못하면 {}(공통 기본값만)."""
    out = _git(repo, "show", f"{ref}:{REPO_SETTINGS}", check=False)
    if not out:
        return {}
    try:
        cfg = json.loads(out)
    except ValueError:
        return {}
    if not isinstance(cfg, dict):
        return {}
    return {k: [x for x in cfg.get(k, []) if isinstance(x, str)] for k in EXTRA_KEYS if isinstance(cfg.get(k), list)}


def diff_files(repo, base, head):
    """base...head(merge-base 기준) 변경 → [{path, added, deleted, new}]. 바이너리는 0줄."""
    common = ["--no-renames", "--no-ext-diff", "--no-textconv", "-z", f"{base}...{head}"]
    numstat = _git(repo, "diff", "--numstat", *common) or ""
    added_files = set(filter(None, (_git(repo, "diff", "--name-only", "--diff-filter=A", *common) or "").split("\0")))
    files = []
    for entry in numstat.split("\0"):
        parts = entry.split("\t", 2)
        if len(parts) != 3:
            continue
        a, d, path = parts
        files.append({"path": path, "added": int(a) if a.isdigit() else 0, "deleted": int(d) if d.isdigit() else 0,
                      "new": path in added_files})
    return files


def _merge_extra(*extras):
    out = {k: [] for k in EXTRA_KEYS}
    for e in extras:
        for k in EXTRA_KEYS:
            out[k] += list((e or {}).get(k, []))
    return out


def points_for(cfg, extra=None):
    """배점: 공통 기본값 + 공통 파일의 repos.<이름>.points(레포별 배점 — 대상 레포 설정에서는 오지 않는다)."""
    return {**cfg["points"], **((extra or {}).get("points") or {})}


def _match(path, patterns, lower=True):
    norm = path.replace("\\", "/")
    norm = norm.lower() if lower else norm
    return any(re.search(p, norm) for p in patterns)


def is_test(path, cfg):
    """테스트 경로 — 대소문자를 그대로 본다(LatestTest.kt는 테스트, Latest.kt·Contest.java는 아님).
    테스트 소스 루트(src/test/ 등)·*.test.*·*.spec.*는 어디서나 테스트. 파일 이름 형태(*Test.java, test_*.py …)는
    운영 소스 루트(src/main/, app/, src/ 아래 테스트 루트가 아닌 곳)에서는 코드다(src/main/…/ABTest.java, app/test_mode.py)."""
    if _match(path, cfg["test_paths"], lower=False):
        return True
    return _match(path, cfg.get("test_name_paths", []), lower=False) and not _match(path, cfg.get("prod_source_paths", []))


def is_docs(path, cfg):
    """문서는 실행되지 않는 확장자만 — docs/ 아래라도 .js·.py 같은 실행 파일은 일반 코드."""
    return _match(path, cfg["docs_paths"])


def is_sensitive(path, cfg, extra=None):
    """민감 경로. 실행되지 않는 문서(.md·.txt·이미지 등)는 경로에 민감 단어가 있어도 민감이 아니다 — 예외는
    sensitive_docs(AGENTS.md·CLAUDE.md·.claude/·.codex/, 레포 설정이 명시적으로 나열한 문서)."""
    extra = extra or {}
    if is_docs(path, cfg):
        return _match(path, cfg.get("sensitive_docs", []) + extra.get("sensitive_docs", []))
    return _match(path, cfg["sensitive_paths"] + extra.get("sensitive_paths", []))


def classify(path, cfg, extra=None):
    """고정 🔴 → 민감 → 설정 → 일반 코드 → 문서·테스트. 레포 설정(extra)은 각 단계에 더하기만 한다."""
    extra = extra or {}
    if _match(path, cfg["pinned_paths"] + extra.get("pinned_paths", [])):
        return "pinned"
    if is_sensitive(path, cfg, extra):
        return "sensitive"
    if _match(path, cfg["config_paths"] + extra.get("config_paths", [])):
        return "config"
    if is_test(path, cfg) or is_docs(path, cfg):
        return "docs"
    return "code"


def grade_of(score, cfg):
    g = cfg["grades"]
    return "red" if score >= g["red"] else "orange" if score >= g["orange"] else "green"


def score_changes(files, cfg, extra=None):
    """순수 계산: 같은 입력 → 같은 결과. → {score, grade, alt_grade, reasons, pinned, kind, files, lines}"""
    pts = points_for(cfg, extra)
    cats = {}
    for f in files:
        cats.setdefault(classify(f["path"], cfg, extra), []).append(f)
    lines = sum(f["added"] + f["deleted"] for f in files)
    tests = [f for f in files if is_test(f["path"], cfg)]
    reasons = []
    if cats.get("pinned"):
        names = ", ".join(sorted(f["path"] for f in cats["pinned"]))
        reasons.append([pts["pinned"], f"고정 🔴 경로: {names}"])
        score = pts["pinned"]
        kind = "pinned"
    else:
        candidates = []
        if cats.get("sensitive"):
            modified = any(not f["new"] for f in cats["sensitive"])
            rules = [f["path"] for f in cats["sensitive"] if _match(f["path"], cfg.get("agent_rule_paths", []))]
            # 기존 파일 수정 가산은 실행되는 파일(또는 에이전트 규칙 파일)을 고쳤을 때만 — 명시적 민감 문서만 고치면 60(🟠)
            s_pts = pts["sensitive"] + (pts["sensitive_modified"] if any(
                not f["new"] and (not is_docs(f["path"], cfg) or f["path"] in rules) for f in cats["sensitive"]) else 0)
            if rules:  # AGENTS.md·CLAUDE.md를 바꾼 PR은 새 파일이어도 🔴 기준 이상
                s_pts = max(s_pts, pts.get("agent_rules", 0))
            candidates.append(("sensitive", s_pts,
                               ("에이전트 규칙 파일" if rules else "민감 경로") + (" (기존 파일 수정)" if modified else "") + ": " +
                               ", ".join(sorted(f["path"] for f in cats["sensitive"]))))
        if cats.get("config"):
            candidates.append(("config", pts["config"], "설정 파일: " + ", ".join(sorted(f["path"] for f in cats["config"]))))
        if cats.get("code"):
            modified = any(not f["new"] for f in cats["code"])
            candidates.append(("code", pts["code"] + (pts["code_modified"] if modified else 0),
                               "일반 코드" + (" (기존 파일 수정)" if modified else "")))
        if cats.get("docs") or not files:
            candidates.append(("docs", pts["docs"], "문서·테스트·이미지만" if files else "변경 없음"))
        kind, score, why = max(candidates, key=lambda c: c[1])
        reasons.append([score, why])
        reasons += [[0, f"(참고) {w}"] for k, _s, w in candidates if k != kind and k != "docs"]
        if lines > pts["big_lines_over"]:
            score += pts["big_lines"]
            reasons.append([pts["big_lines"], f"큰 변경: {lines}줄 > {pts['big_lines_over']}줄"])
        if len(files) > pts["many_files_over"]:
            score += pts["many_files"]
            reasons.append([pts["many_files"], f"파일 많음: {len(files)}개 > {pts['many_files_over']}개"])
        t_add, t_del = sum(f["added"] for f in tests), sum(f["deleted"] for f in tests)
        net = pts.get("test_net_deleted", 0)
        if net and t_del - t_add > pts.get("test_net_deleted_over", 50):
            # 레포별(매니저 레포): 지운 테스트 줄이 더한 줄보다 크게 많으면 +20, 최소 🟠 (+15 규칙 대신)
            score = max(score + net, cfg["grades"]["orange"])
            reasons.append([net, f"테스트 줄 크게 감소: -{t_del} +{t_add} (최소 🟠)"])
        elif t_del > t_add and t_del > pts["test_deleted_over"]:
            score += pts["test_deleted"]
            reasons.append([pts["test_deleted"], f"테스트 줄 감소: -{t_del} +{t_add}"])
    grade = grade_of(score, cfg)
    alt_grade = grade
    # 대안 기준: 민감·설정이 아니고, 변경이 작고, 테스트가 함께 바뀐 일반 코드는 🟢.
    # 표에는 늘 함께 보이고, 판정에 쓰는 것은 config의 small_tested_green이 true일 때만
    if kind == "code" and tests and lines <= cfg["alternative"]["max_lines"] and not any(
            r[1].startswith("테스트 줄") for r in reasons):
        kind, alt_grade = "code-small-tested", "green"
        if cfg.get("small_tested_green"):
            grade = "green"
            reasons.append([0, "대안 기준 적용(small_tested_green): 작은 일반 코드 + 테스트 → 🟢"])
    rule_files = any(_match(f["path"], cfg.get("agent_rule_paths", [])) for f in files)
    return {"version": REVIEW_VERSION, "score": score, "grade": grade, "alt_grade": alt_grade,
            "reasons": reasons, "pinned": kind == "pinned", "kind": kind, "files": len(files), "lines": lines,
            "agent_rules": rule_files}


def extra_for(cfg, repo_name=None, repo_cfg=None, settings=None):
    """공통 기본값의 레포 이름별 추가(매니저 레포 자신) + 대상 레포 origin/main의 설정 + 보정용 인수."""
    named = cfg.get("repos", {}).get((repo_name or "").split("/")[-1].lower(), {})
    out = _merge_extra(named, repo_cfg, settings)
    if isinstance(named.get("points"), dict):  # 레포별 배점은 공통 파일(가드 위치 origin/main)에서만
        out["points"] = dict(named["points"])
    return out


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
    res = score_changes(diff_files(repo, "origin/main", head), cfg, extra_for(cfg, repo_name, repo_settings(repo)))
    res.update(base_sha=base, head_sha=head, pr=S.pr_ref(pr) if pr else None)
    return res


def verdict_record(res):
    """작업에 남길 판정(review_verdict). source: risk-only — 2단계(review.json) 전까지는 위험 점수만."""
    keep = ("version", "score", "grade", "alt_grade", "reasons", "pinned", "kind", "base_sha", "head_sha", "pr", "files", "lines")
    return {**{k: res[k] for k in keep if k in res}, "at": S.now(), "source": "risk-only"}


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
    extra = extra_for(cfg, repo_name, repo_settings(repo, ref), settings)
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
         "표 1 — 지금 기준", "| 레포 | 표본 | 🟢 | 🟠 | 🔴 | 🔴 비율(고정 🔴 제외) | 고정 🔴 | AGENTS.md·CLAUDE.md 🔴 | 🔴 비율(둘 다 제외) |",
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
