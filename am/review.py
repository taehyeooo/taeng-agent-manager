REVIEW_VERSION = "6"  #서비스 레포 복사본과 맞추는 기준 — 점수 규칙을 바꾸면 올린다
"""리뷰 위험 점수(T19 1단계)와 review.json 판정(T21 2단계). 점수는 이 모듈의 score()만 계산한다 — 바깥에서 점수를 넣는 길은 없다.

- 비교 기준은 최신 origin/main과 GitHub에 올라간 작업 브랜치: score()는 먼저 `git fetch origin main <브랜치>`를 부른 뒤
  origin/main...origin/<브랜치>(merge-base 기준)를 읽는다. PR 번호가 있으면 그 PR의 head 브랜치·head 커밋·base(main)가
  계산한 것과 같은지 gh로 확인하고, 다르면 판정을 남기지 않는다(--pr 오타, 아직 올리지 않은 커밋).
- 판정 순서: 고정 🔴 → 민감 → 설정 → 일반 코드 → 문서·테스트. 문서는 실행되지 않는 확장자만.
- (T20) 실행되지 않는 문서는 민감 단어가 있어도 민감이 아니다(sensitive_docs만 민감).
- (T21) 규칙 파일 = Claude가 실제로 읽는 파일: CLAUDE.md(어디든)·.claude/, 그리고 origin/main의 CLAUDE.md(T22: 하위 폴더 포함)·
  .claude/CLAUDE.md가 `@경로` 줄로 불러오는 파일(불러온 파일 안의 `@경로`도 5단계까지). 이름이 AGENTS.md라는 것만으로는 규칙 파일이 아니다.
  (T22) 규칙 파일이 심볼릭 링크(git 모드 120000)면 링크 대상도 규칙 파일(레포 밖·`..` 탈출은 거부), 경로는 git의 실제 경로로 맞춘다.
  규칙 파일을 바꾼 PR은 🔴 기준 이상. PR에서 CLAUDE.md를 바꿔도 불러오기 목록은 main 기준.
- (T21) 실행 중 읽는 리소스(src/main/resources/ 등) 아래의 .txt·.md는 문서가 아니라 코드.
  파일 이름 형태의 테스트(*Test.java, test_*.py …)는 운영 소스 루트에서는 코드. 대안 기준은 small_tested_green으로 켠다.
- 공통 기본값(config/review.json)은 작업 트리가 아니라 가드 위치 레포의 origin/main(없으면 HEAD)에서 읽는다.
- 레포별 설정(.github/review-risk.json)은 작업 브랜치가 아니라 origin/main에서 읽는다 — 작업자가 자기 PR에서 약하게 고쳐도 효과가 없다.
  레포 설정은 고정 🔴·민감·설정 경로·민감 문서를 더할 수만 있고(내리는 길 없음), 배점은 공통 기본값(과 그 안의 repos.<이름>.points)만 쓴다.
- 서비스 레포에 둘 점수 코드 복사본의 이름은 review_risk.py(위치는 4단계에서 .github/review/) — 어디에 있든 고정 🔴.
"""
import hashlib
import json
import posixpath
import re
import subprocess
from pathlib import Path

from . import state as S

REPO_SETTINGS = ".github/review-risk.json"
GRADES = ("green", "orange", "red")
MARK = {"green": "🟢", "orange": "🟠", "red": "🔴"}
KINDS = ("pinned", "sensitive", "config", "code", "code-small-tested", "docs")
EXTRA_KEYS = ("pinned_paths", "sensitive_paths", "config_paths", "sensitive_docs")  # 레포 설정이 더할 수 있는 것 (더하기만)
TEXT_DOC_RE = r"\.(md|txt|rst|adoc)$"
IMPORT_DEPTH = 5  # Claude Code의 @불러오기 최대 단계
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


IMPORT_RE = re.compile(r"(?<![\w`@])@([^\s`'\"<>()\[\]]+)")


def _imports(text, origin):
    """CLAUDE.md 본문의 `@경로` 불러오기 → 레포 루트 기준 경로들. 코드 블록·인라인 코드 안, 홈(~)·절대 경로, 레포 밖은 뺀다."""
    out, fenced = [], False
    base = posixpath.dirname(origin)
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        line = re.sub(r"`[^`]*`", "", line)
        for m in IMPORT_RE.finditer(line):
            ref = m.group(1).rstrip(".,;:")
            if ref.startswith(("~", "/")) or re.match(r"[A-Za-z]:", ref):
                continue
            path = posixpath.normpath(posixpath.join(base, ref))
            if path.startswith("..") or path == ".":
                continue
            out.append(path)
    return out


LINK_DEPTH = 5  # 심볼릭 링크를 따라가는 최대 단계


def _tree(repo, ref):
    """ref의 파일 목록 → {경로: git 모드}. 읽지 못하면 {}."""
    out = _git(repo, "ls-tree", "-r", "-z", ref, check=False) or ""
    tree = {}
    for entry in out.split("\0"):
        meta, _, path = entry.partition("\t")
        if path and meta:
            tree[path] = meta.split(" ", 1)[0]
    return tree


def _tree_paths(tree, path):
    """경로를 git의 실제 경로로 — 그대로 있으면 그것, 없으면 대소문자만 다른 경로들(맥·윈도우의 Claude는 읽는다).
    둘 다 없으면 받은 경로 그대로(아직 없는 파일·폴더도 규칙으로 남긴다). 비교는 이 git 경로로 대소문자를 구분한다."""
    if path in tree:
        return [path]
    low = path.lower()
    return sorted(p for p in tree if p.lower() == low) or [path]


def _link_target(repo, ref, link):
    """링크(git 모드 120000) 하나의 대상 → 레포 루트 기준 경로. 절대 경로·홈·드라이브·레포 밖(`..` 탈출)·루트 자신이면 None."""
    target = (_git(repo, "show", f"{ref}:{link}", check=False) or "").strip()
    if not target or target.startswith(("/", "~", "\\")) or re.match(r"[A-Za-z]:", target):
        return None
    nxt = posixpath.normpath(posixpath.join(posixpath.dirname(link), target))
    if nxt == ".." or nxt.startswith("../") or nxt == ".":
        return None
    return nxt


def _resolve_dirs(repo, ref, tree, path):
    """경로의 중간 폴더가 링크면(T22 수정 4: `.claude -> tools/agent`, `@shared/rules.md`의 shared) 따라가 실제 경로로.
    마지막 이름은 그대로 둔다(파일 링크는 _follow_link가 맡는다). 레포 밖·LINK_DEPTH 초과(순환 포함)면 None."""
    parts, i, hops = path.split("/"), 0, 0
    while i < len(parts) - 1:
        prefix = _tree_paths(tree, "/".join(parts[:i + 1]))[0]
        if tree.get(prefix) != "120000":
            i += 1
            continue
        hops += 1
        nxt = _link_target(repo, ref, prefix) if hops <= LINK_DEPTH else None
        if nxt is None:
            return None
        parts, i = nxt.split("/") + parts[i + 1:], 0  # 대상 안에도 링크가 있을 수 있어 처음부터 다시
    return "/".join(parts)


def _follow_link(repo, ref, tree, path):
    """git 모드 120000(심볼릭 링크)이면 링크 대상을 따라간다 → 거쳐 간 경로들(처음 것 포함, 마지막이 실제 파일).
    대상의 중간 폴더가 링크여도 따라간다. 레포 밖(`..` 탈출)·절대 경로·너무 깊은 링크·순환은 거기서 멈춘다(그 대상은 읽지 않는다)."""
    chain = [path]
    while tree.get(chain[-1]) == "120000":
        if len(chain) > LINK_DEPTH:
            return chain + [None]
        nxt = _link_target(repo, ref, chain[-1])
        nxt = nxt and _resolve_dirs(repo, ref, tree, nxt)
        if not nxt or nxt in chain:
            return chain + [None]
        chain.append(_tree_paths(tree, nxt)[0])
    return chain


def _rule_dir_links(repo, cfg, ref, tree):
    """agent_rule_paths의 폴더(.claude/)가 링크면 그 대상 폴더 — 그 아래 파일도 Claude가 읽는 규칙 파일(T22 수정 4)."""
    pats = cfg.get("agent_rule_paths", [])
    dirs = set()
    for link, mode in tree.items():
        if mode == "120000" and not _match(link, pats) and _match(link + "/", pats):
            real = _resolve_dirs(repo, ref, tree, link + "/_")  # 폴더 링크를 중간 폴더로 보고 풀기(연쇄·탈출 검사 포함)
            if real:
                dirs.add(posixpath.dirname(real) + "/")
    return dirs


def rule_sets(repo, cfg, ref="origin/main"):
    """Claude가 실제로 읽는 규칙 파일 중 불러오기·링크로 들어오는 것 → {"files", "dirs", "missing"}(각각 정렬된 목록).
    files: ref(main)의 CLAUDE.md(T22: 하위 폴더 포함 어디든)·.claude/CLAUDE.md가 `@경로`로 불러오는 파일(불러온 파일 안의
    불러오기도 IMPORT_DEPTH단계까지)과, 규칙 파일이 심볼릭 링크(git 모드 120000)면 그 링크 대상(T22, 레포 밖·`..` 탈출은 거부).
    중간 폴더가 링크면 실제 경로로 푼다(T22 수정 4). dirs: .claude/ 같은 규칙 폴더가 링크면 그 대상 폴더("경로/").
    missing: main에 아직 없는 불러오기 대상 — 대소문자 무시로 비교한다(T22 수정 5, 맥·윈도우의 Claude는 읽는다).
    CLAUDE.md 자신·.claude/는 agent_rule_paths가 맡는다. 작업 브랜치가 아니라 main 기준 — PR에서 CLAUDE.md의 불러오기를
    지워도 그 PR의 판정은 바뀌지 않는다. 있는 파일은 git의 실제 경로로 맞춘다(대소문자만 다른 불러오기 → 실제 경로)."""
    tree = _tree(repo, ref)
    entries = list(cfg.get("rule_entry_files", ["CLAUDE.md", ".claude/CLAUDE.md"]))
    entries += sorted(p for p in tree if posixpath.basename(p).lower() == "claude.md")
    found, seen = set(), set()
    todo = [(f, 0) for f in entries]
    while todo:
        name, depth = todo.pop(0)
        name = _resolve_dirs(repo, ref, tree, name)
        if name is None:
            continue
        for actual in _tree_paths(tree, name):
            if actual in seen:
                continue
            seen.add(actual)
            chain = _follow_link(repo, ref, tree, actual)
            real = chain[-1]
            found.update(p for p in chain[1:] if p)  # 링크 대상도 Claude가 읽는 규칙 파일
            if real is None:
                continue
            seen.add(real)
            text = _git(repo, "show", f"{ref}:{real}", check=False)
            if not text:
                continue
            # 링크를 거쳤으면 불러오기의 기준 폴더가 링크 위치인지 대상 위치인지 모호하다 — 둘 다 규칙으로(안전한 쪽)
            imports = set(_imports(text, actual)) | set(_imports(text, real))
            for path in sorted(imports):
                path = _resolve_dirs(repo, ref, tree, path)
                if path is None:
                    continue
                for hit in _tree_paths(tree, path):
                    found.add(hit)
                    if depth + 1 < IMPORT_DEPTH:
                        todo.append((hit, depth + 1))
    return {"files": sorted(p for p in found if p in tree), "dirs": sorted(_rule_dir_links(repo, cfg, ref, tree)),
            "missing": sorted(p for p in found if p not in tree)}


def rule_files(repo, cfg, ref="origin/main"):
    """rule_sets의 파일 목록(있는 파일 + main에 아직 없는 불러오기 대상) — 폴더 링크는 rule_sets의 dirs."""
    sets = rule_sets(repo, cfg, ref)
    return sorted(sets["files"] + sets["missing"])


def is_rule_file(path, cfg, extra=None):
    """규칙 파일인가: agent_rule_paths, main에 있는 불러오기·링크 대상(git 경로 그대로), 규칙 폴더 링크의 대상 폴더 아래,
    main에 아직 없는 불러오기 대상(대소문자 무시)."""
    norm = path.replace("\\", "/")
    extra = extra or {}
    if _match(norm, cfg.get("agent_rule_paths", [])) or norm in extra.get("rule_files", []):
        return True
    low = norm.lower()
    if any(low.startswith(d.lower()) for d in extra.get("rule_dirs", [])):
        return True
    return low in {m.lower() for m in extra.get("rule_missing", [])}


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
    """문서는 실행되지 않는 확장자만 — docs/ 아래라도 .js·.py 같은 실행 파일은 일반 코드.
    실행 중 읽는 리소스(runtime_text_paths, 예: src/main/resources/) 아래의 .txt·.md도 문서가 아니다(프롬프트·템플릿)."""
    if not _match(path, cfg["docs_paths"]):
        return False
    return not (_match(path, cfg.get("runtime_text_paths", [])) and _match(path, [TEXT_DOC_RE]))


def is_sensitive(path, cfg, extra=None):
    """민감 경로. 실행되지 않는 문서(.md·.txt·이미지 등)는 경로에 민감 단어가 있어도 민감이 아니다 — 예외는
    규칙 파일(CLAUDE.md·.claude/·main의 CLAUDE.md가 불러오는 파일)과 sensitive_docs(.codex/, 레포 설정이 나열한 문서)."""
    extra = extra or {}
    if is_rule_file(path, cfg, extra):
        return True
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
            rules = [f["path"] for f in cats["sensitive"] if is_rule_file(f["path"], cfg, extra)]
            # 기존 파일 수정 가산은 실행되는 파일(또는 규칙 파일)을 고쳤을 때만 — 명시적 민감 문서만 고치면 60(🟠).
            # 이유 문구의 '(기존 파일 수정)'도 가산이 붙었을 때만(T21: 민감 문서만 고친 PR이 '기존 파일 수정'으로 보이지 않게)
            modified = any(not f["new"] and (not is_docs(f["path"], cfg) or f["path"] in rules) for f in cats["sensitive"])
            s_pts = pts["sensitive"] + (pts["sensitive_modified"] if modified else 0)
            if rules:  # 규칙 파일을 바꾼 PR은 새 파일이어도 🔴 기준 이상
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
    touched_rules = any(is_rule_file(f["path"], cfg, extra) for f in files)
    return {"version": REVIEW_VERSION, "score": score, "grade": grade, "alt_grade": alt_grade,
            "reasons": reasons, "pinned": kind == "pinned", "kind": kind, "files": len(files), "lines": lines,
            "agent_rules": touched_rules}


def extra_for(cfg, repo_name=None, repo_cfg=None, settings=None, rules=None):
    """공통 기본값의 레포 이름별 추가(매니저 레포 자신) + 대상 레포 origin/main의 설정 + 보정용 인수.
    rules: main의 CLAUDE.md가 불러오는 규칙 파일 — rule_sets의 결과(dict) 또는 파일 목록(list, 있는 파일로 본다)."""
    named = cfg.get("repos", {}).get((repo_name or "").split("/")[-1].lower(), {})
    out = _merge_extra(named, repo_cfg, settings)
    sets = rules if isinstance(rules, dict) else {"files": list(rules or [])}
    out["rule_files"] = list(sets.get("files", [])) + list(sets.get("missing", []))
    out["rule_dirs"] = list(sets.get("dirs", []))
    out["rule_missing"] = list(sets.get("missing", []))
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
    extra = extra_for(cfg, repo_name, repo_settings(repo), rules=rule_sets(repo, cfg))
    res = score_changes(diff_files(repo, "origin/main", head), cfg, extra)
    res.update(base_sha=base, head_sha=head, pr=S.pr_ref(pr) if pr else None)
    return res


def verdict_record(res):
    """작업에 남길 판정(review_verdict). source: risk-only — 위험 점수만(am review score). 자동 병합 대상이 아니다."""
    return {**{k: res[k] for k in VERDICT_KEEP if k in res}, "at": S.now(), "source": "risk-only"}


VERDICT_KEEP = ("version", "score", "grade", "alt_grade", "reasons", "pinned", "kind", "base_sha", "head_sha", "pr", "files", "lines")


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


def _rank(grade):
    return GRADES.index(grade)


def worst(*grades):
    return max((g for g in grades if g), key=_rank, default="green")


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


def show_markdown(p, t, root=None):
    """🔴 보고용 마크다운: 의도, 아키텍처, 전체 판정과 이유, 지적 표. root: 복사본이 있는 매니저 레포."""
    v = t.get("review_verdict") or {}
    if v.get("source") != "review":
        raise ReviewError(f"{t['id']}: 검증 판정(am review record)이 없습니다 — 위험 점수만 있거나 판정 전입니다")
    copy = (v.get("review_json") or {}).get("copy")
    doc = None
    if copy:
        try:
            doc = json.loads((Path(root or S.ROOT) / copy).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
    L = [f"## {p['slug']} {t['id']} 리뷰 판정 — {MARK.get(v['grade'], '?')} {v['grade']}"
         + (f" ({S.pr_ref(t['pr'])})" if t.get("pr") else ""), ""]
    if not (isinstance(doc, dict) and isinstance(doc.get("intent"), str) and isinstance(doc.get("architecture"), str)
            and isinstance(doc.get("findings", []), list)):
        doc = None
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
