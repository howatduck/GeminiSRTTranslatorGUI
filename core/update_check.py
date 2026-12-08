# -*- coding: utf-8 -*-
"""gemini-srt-translator 라이브러리 업데이트 확인 (순수 함수).

라이브러리 내장 `utils.get_latest_pypi_version()`은 타임아웃이 없어
GUI 스레드에서 직접 호출하기 위험하므로, 타임아웃을 적용한 자체 구현을 사용한다.
"""

import json
import urllib.request

PACKAGE_NAME = "gemini-srt-translator"
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE_NAME}/json"
REQUEST_TIMEOUT = 10


def get_installed_version():
    """설치된 라이브러리 버전. 없으면 None."""
    try:
        from importlib.metadata import version, PackageNotFoundError
        return version(PACKAGE_NAME)
    except Exception:
        return None


def _parse_version(v_str):
    """'3.8.3' -> (3, 8, 3). 숫자 부분만 비교, pre-release는 None."""
    import re
    v_str = (v_str or "").strip()
    # pre-release/dev 태그가 있으면 stable이 아님
    if re.search(r"(a|b|rc|alpha|beta|dev|post)\d*$", v_str, re.IGNORECASE):
        return None
    # 구분자 뒤 태그 + '.' 구분 숫자(예: 1.2.0-rc.1)도 pre-release
    if re.search(r"[-_](a|b|rc|alpha|beta|dev|post)(?=\d|$|[-_.])", v_str, re.IGNORECASE):
        return None
    parts = []
    for p in v_str.split("."):
        m = re.match(r"(\d+)", p)
        if not m:
            return None
        parts.append(int(m.group(1)))
    return tuple(parts) if parts else None


def fetch_latest_version(timeout=REQUEST_TIMEOUT):
    """PyPI에서 최신 stable 버전 조회. 실패 시 None."""
    try:
        req = urllib.request.Request(
            PYPI_URL, headers={"User-Agent": "GeminiSRTTranslatorGUI"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
        releases = data.get("releases", {})
        if not isinstance(releases, dict):
            return None
        versions = []
        for v_str, files in releases.items():
            if not isinstance(files, list):
                continue
            # 설치 가능한 파일이 하나라도 있어야 후보가 된다:
            # 파일 없음·전부 yanked·비정상 항목만 있는 릴리스는 제외
            usable = [f for f in files
                      if isinstance(f, dict) and not f.get("yanked", False)]
            if not usable:
                continue
            v = _parse_version(v_str)
            if v:
                versions.append((v, v_str))
        if versions:
            # is_newer()와 같은 기준(0 패딩)으로 비교한다. 패딩 후 동률이면
            # 원본 자리수가 긴 쪽(1.2.0)을 골라 응답 순서와 무관하게
            # 결정적으로 정한다.
            max_len = max(len(v) for v, _ in versions)
            return max(versions,
                       key=lambda item: (item[0] + (0,) * (max_len - len(item[0])),
                                         len(item[0])))[1]
    except Exception:
        pass
    return None


def is_newer(latest, installed):
    """latest가 installed보다 새 버전이면 True. 비교 불가 시 False."""
    lv, iv = _parse_version(latest), _parse_version(installed)
    if not lv or not iv:
        return False
    n = max(len(lv), len(iv))
    lv = lv + (0,) * (n - len(lv))
    iv = iv + (0,) * (n - len(iv))
    return lv > iv
