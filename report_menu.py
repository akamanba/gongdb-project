"""Terminal selection and VCF processing for the PharmCAT report browser."""

import csv
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen


SAMPLE_URL = (
    "https://raw.githubusercontent.com/PharmGKB/PharmCAT/"
    "41f21b71886b961b24a00344ef2dad2387aaa0c9/docs/examples/pharmcat.example.vcf"
)


def choose(title, labels, back="이전", page_size=15):
    """Return a zero-based index or None. Navigation also uses only numbers."""
    page = 0
    while True:
        start = page * page_size
        visible = labels[start:start + page_size]
        print(f"\n{title}")
        for index, label in enumerate(visible, 1):
            print(f"  {index}. {label}")
        options = list(range(start, start + len(visible)))
        if start + len(visible) < len(labels):
            options.append("next")
            print(f"  {len(options)}. 다음 페이지")
        if page:
            options.append("prev")
            print(f"  {len(options)}. 이전 페이지")
        print(f"  0. {back}")
        answer = input("번호 선택 > ").strip()
        if answer == "0":
            return None
        if not answer.isascii() or not answer.isdigit() or len(answer) > 5 or not 1 <= int(answer) <= len(options):
            print("화면에 있는 번호를 입력하세요.")
            continue
        action = options[int(answer) - 1]
        if action == "next":
            page += 1
        elif action == "prev":
            page -= 1
        else:
            return action


def discover(root, suffixes):
    paths = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in {"node_modules", "__pycache__", "venv"}]
        if isinstance(suffixes, tuple) and Path(folder) == root / "demo" and "runs" in dirs:
            dirs.remove("runs")
        paths.extend(Path(folder) / name for name in files if name.lower().endswith(suffixes))
    return sorted(paths)


def run_vcf(path, root):
    """Use a fresh directory so reruns cannot select a stale report."""
    if shutil.which("docker") is None:
        raise ValueError("Docker가 필요합니다. Docker를 시작하거나 기존 report.json을 선택하세요.")
    runs = root / "demo" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="pharmcat-", dir=runs))
    local = folder / ("pharmcat.example.vcf" if path is None else path.name)
    try:
        if path is None:
            with urlopen(SAMPLE_URL, timeout=60) as source, local.open("wb") as dest:
                shutil.copyfileobj(source, dest)
        else:
            shutil.copyfile(path, local)
        print("\nPharmCAT 3.4.0 실행 중…", flush=True)
        subprocess.run(["docker", "run", "--rm", "-v", f"{folder.resolve()}:/pharmcat/data",
                        "pgkb/pharmcat:3.4.0", "pharmcat_pipeline", "-reporterJson", "-cp", "1",
                        f"data/{local.name}"], check=True)
    finally:
        local.unlink(missing_ok=True)
    reports = sorted(folder.rglob("*.report.json"))
    if not reports:
        raise ValueError(f"생성된 report.json을 찾을 수 없습니다. 실행 폴더: {folder}")
    print("결과 폴더:", folder)
    return reports


def select_input(root):
    while True:
        mode = choose("입력 방식", ["기존 PharmCAT 결과 JSON 열기", "VCF를 Docker로 분석하기"], "종료")
        if mode is None:
            return None
        if mode == 0:
            paths = discover(root, ".report.json")
            # The shared sample folder is alongside 코드 in the local workspace.
            project = Path(__file__).resolve().parent
            examples = project.parent.parent / "Pharmcat report 예시파일"
            if project.parent.name == "코드" and examples.is_dir():
                paths = sorted(set(paths).union(discover(examples, ".report.json")))
            if not paths:
                print("프로젝트 폴더에 *.report.json을 넣거나 VCF 분석을 선택하세요.")
                continue
        else:
            paths = discover(root, (".vcf", ".vcf.gz"))
            labels = ["공식 예제 VCF로 실행"] + [str(p.relative_to(root)) for p in paths]
            index = choose("분석할 VCF", labels)
            if index is None:
                continue
            try:
                paths = run_vcf(None if index == 0 else paths[index - 1], root)
            except (OSError, ValueError, subprocess.CalledProcessError) as exc:
                print(f"VCF 분석 실패: {exc}")
                continue
            if len(paths) == 1:
                return paths[0]
        labels = [str(p.relative_to(root)) if p.is_relative_to(root) else f"{p.parent.name}/{p.name}" for p in paths]
        index = choose("열 보고서", labels)
        if index is not None:
            return paths[index]


def disease_names():
    path = Path(__file__).resolve().parent / "data" / "disease_names_ko.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return {row["disease_id"]: (row["disease_name_ko"], row["aliases"].split("|"))
                for row in csv.DictReader(handle)}


def normalized(value):
    return "".join(value.casefold().split())


def disease_label(identifier, groups, names):
    english = groups[identifier].name
    korean = names.get(identifier, ("", []))[0]
    return f"{korean} · {english} ({identifier})" if korean else f"{english} ({identifier})"


def matches(query, identifier, english, names, partial=False):
    korean, aliases = names.get(identifier, ("", []))
    terms = [normalized(t) for t in [identifier, english, korean, *aliases] if t]
    needle = normalized(query)
    return bool(needle) and (any(needle in term for term in terms) if partial else needle in terms)


def select_disease(groups, names):
    ids = sorted(groups, key=lambda key: (groups[key].name.casefold(), key))
    bands = {}
    for key in ids:
        initial = groups[key].name[0].upper()
        band = next((b for b in ("A–D", "E–H", "I–L", "M–P", "Q–T", "U–Z") if b[0] <= initial <= b[-1]), "기타")
        bands.setdefault(band, []).append(key)
    while True:
        labels = ["한글명·영문명·ID로 검색"] + [f"{b}  ({len(v)}개)" for b, v in bands.items()]
        mode = choose("질환 선택 · 영문 알파벳 구간 또는 검색", labels, "파일 선택")
        if mode is None:
            return None
        if mode == 0:
            query = input("검색어 (예: 기침, 고콜레스테롤혈증) > ").strip()
            subset = [k for k in ids if matches(query, k, groups[k].name, names, partial=True)]
            if not subset:
                print("일치하는 질환이 없습니다.")
                continue
        else:
            subset = list(bands.values())[mode - 1]
        index = choose("질환 목록", [disease_label(k, groups, names) for k in subset])
        if index is not None:
            return subset[index]


def show_pages(title, lines, page_size=20):
    page = 0
    while True:
        start = page * page_size
        print(f"\n{title}  ({page + 1}/{max(1, (len(lines) + page_size - 1) // page_size)})")
        print("\n".join(lines[start:start + page_size]) or "표시할 항목이 없습니다.")
        actions = []
        if start + page_size < len(lines):
            actions.append("다음 페이지")
        if page:
            actions.append("이전 페이지")
        choice = choose("페이지 이동", actions)
        if choice is None:
            return
        page += 1 if actions[choice] == "다음 페이지" else -1
