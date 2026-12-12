"""Korean display terms for PharmCAT. Unknown terms retain their source spelling."""

import json
import re
from functools import lru_cache
from pathlib import Path


PHENOTYPES = {
    "Poor Metabolizer": "저대사형", "Intermediate Metabolizer": "중간 대사형",
    "Normal Metabolizer": "정상 대사형", "Rapid Metabolizer": "빠른 대사형",
    "Ultrarapid Metabolizer": "초고속 대사형",
    "Likely Poor Metabolizer": "저대사형으로 추정",
    "Likely Intermediate Metabolizer": "중간 대사형으로 추정",
    "Normal Function": "정상 기능", "Decreased Function": "기능 감소",
    "Poor Function": "저기능", "Increased Function": "기능 증가",
    "Normal": "정상", "Unknown": "알 수 없음", "No Result": "판정 결과 없음",
    "Indeterminate": "판정 불확실", "Uncertain Susceptibility": "감수성 불확실",
    "Positive": "양성", "Negative": "음성", "n/a": "해당 없음",
    "ivacaftor non-responsive in CF patients": "낭성 섬유증 환자에서 이바카프토르 비반응형",
}

CLASSIFICATIONS = {
    "Strong": "강한 권고", "Moderate": "중등도 권고", "Optional": "선택적 권고",
    "No recommendation": "별도 권고 없음", "Unspecified": "강도 미지정",
}

POPULATIONS = {
    "general": "일반 대상", "adults": "성인", "pediatrics": "소아", "n/a": "해당 없음",
    "PHT naive": "페니토인 첫 사용", "PHT use >3mos": "페니토인 3개월 초과 사용",
    "CBZ naive": "카르바마제핀 첫 사용", "CBZ use >3mos": "카르바마제핀 3개월 초과 사용",
    "CBZ-no alternatives": "카르바마제핀 대체약 없음",
    "OXC naive": "옥스카르바제핀 첫 사용", "OXC use >3 mos": "옥스카르바제핀 3개월 초과 사용",
    "CVI ACS PCI": "심혈관 적응증 · 급성 관상동맥 증후군 또는 경피적 관상동맥 중재술",
    "CVI non-ACS non-PCI": "심혈관 적응증 · 급성 관상동맥 증후군 및 경피적 관상동맥 중재술 이외",
    "NVI": "신경혈관 적응증",
    "child >40kg_adult": "체중 40 kg 초과 소아 또는 성인",
    "Affected subgroup: CYP2D6 ultrarapid, intermediate, or poor metabolizers":
        "CYP2D6 초고속·중간·저대사형",
    "Affected subgroup: CYP2D6 ultrarapid, normal, intermediate, or poor metabolizers":
        "CYP2D6 초고속·정상·중간·저대사형",
    "Affected subgroup: CYP2D6 intermediate or poor metabolizers": "CYP2D6 중간·저대사형",
    "Affected subgroup: CYP3A5 intermediate or normal metabolizers": "CYP3A5 중간·정상 대사형",
    "Affected subgroup: HLA-B*57:01 allele positive": "HLA-B*57:01 양성",
    "Affected subgroup: HLA-B*15:02 allele positive": "HLA-B*15:02 양성",
    "HLA-B*15:02 allele positive": "HLA-B*15:02 양성",
}

SOURCES = {
    "CPIC Guideline Annotation": "CPIC 지침", "DPWG Guideline Annotation": "DPWG 지침",
    "FDA Label Annotation": "미국 FDA 허가사항", "FDA PGx Association": "미국 FDA 약물유전체 연관 정보",
}


def phenotype(value):
    match = re.fullmatch(r"(\*\d+(?::\d+)*) (positive|negative)", value, re.IGNORECASE)
    if match:
        return f"{match[1]} {PHENOTYPES[match[2].capitalize()]}"
    return PHENOTYPES.get(value, value)


@lru_cache(maxsize=1)
def drug_names():
    path = Path(__file__).resolve().parent / "data" / "drug_names_ko.json"
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def recommendation_records():
    path = Path(__file__).resolve().parent / "data" / "recommendations_ko.json"
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


@lru_cache(maxsize=1)
def recommendations():
    """Return Korean text keyed by the complete normalized source wording."""
    return {text: record["ko"] for text, record in recommendation_records().items()}
