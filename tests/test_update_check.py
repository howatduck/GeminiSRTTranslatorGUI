# -*- coding: utf-8 -*-
"""core.update_check 테스트 (네트워크 호출 제외)."""

from core.update_check import _parse_version, is_newer


def test_parse_simple():
    assert _parse_version("3.8.3") == (3, 8, 3)
    assert _parse_version("10.0") == (10, 0)


def test_parse_prerelease_is_none():
    assert _parse_version("3.8.3b1") is None
    assert _parse_version("3.8.3rc1") is None
    assert _parse_version("3.8.3.dev0") is None


def test_parse_version_prerelease_separators():
    # 구분자('-'/'_') 뒤 태그 + '.' 구분 숫자도 pre-release로 걸러낸다
    assert _parse_version("1.2.0-rc.1") is None
    assert _parse_version("1.2.0-rc_1") is None
    assert _parse_version("1.2.0_rc_1") is None
    assert _parse_version("1.2.0-rc1") is None
    assert _parse_version("1.2.0_rc1") is None
    assert _parse_version("1.2.0-b.1") is None
    assert _parse_version("1.2.0") == (1, 2, 0)


def test_parse_invalid_is_none():
    assert _parse_version("") is None
    assert _parse_version(None) is None
    assert _parse_version("not-a-version") is None


def test_is_newer():
    assert is_newer("3.8.4", "3.8.3") is True
    assert is_newer("3.8.3", "3.8.3") is False
    assert is_newer("3.8.3", "3.8.4") is False
    assert is_newer("4.0", "3.9.9") is True
    # 자리수만 다른 동일 버전은 새 버전이 아님 (0 패딩 비교)
    assert is_newer("1.2.0", "1.2") is False
    assert is_newer("1.2", "1.2.0") is False
    assert is_newer("1.2.1", "1.2") is True
    assert is_newer("1.2", "1.2.1") is False


def test_is_newer_uncomparable():
    assert is_newer(None, "3.8.3") is False
    assert is_newer("3.8.4", None) is False
    assert is_newer("3.8.4b1", "3.8.3") is False


def _fake_pypi_response(monkeypatch, payload):
    """urlopen을 가짜 PyPI JSON 응답으로 교체한다."""
    import json as _json
    import urllib.request
    from core import update_check

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return _json.dumps(payload).encode("utf-8")

    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp())
    return update_check


def test_fetch_latest_version_filters_empty_and_yanked(monkeypatch):
    """파일이 없거나 전부 yanked인 릴리스는 최신 후보에서 제외한다."""
    update_check = _fake_pypi_response(monkeypatch, {
        "releases": {
            "3.8.6": [],  # 파일 없음
            "3.8.5": [{"yanked": True}],  # 전부 yanked
            "3.8.4": [{"yanked": True}, {"yanked": False}],  # 일부 yanked → 유지
            "3.8.3": [{"yanked": False}],
            "3.8.7b1": [{"yanked": False}],  # pre-release → 제외
        }
    })
    assert update_check.fetch_latest_version() == "3.8.4"


def test_fetch_latest_version_ignores_malformed_entries(monkeypatch):
    """releases 항목이 비정상(None·비리스트·비dict 요소)이어도 전체 조회가 죽지 않는다."""
    update_check = _fake_pypi_response(monkeypatch, {
        "releases": {
            "3.8.9": None,
            "3.8.8": "not-a-list",
            "3.8.7": [{"yanked": False}, "junk"],
            "3.8.6": [{"yanked": True}],
        }
    })
    assert update_check.fetch_latest_version() == "3.8.7"


def test_fetch_latest_version_padded_compare(monkeypatch):
    """자리수만 다른 동일 버전은 is_newer()와 같은 기준(0 패딩)으로 비교하고,
    동률이면 원본 자리수가 긴 쪽(1.2.0)으로 결정적으로 정한다."""
    update_check = _fake_pypi_response(monkeypatch, {
        "releases": {
            "1.2": [{"yanked": False}],
            "1.2.0": [{"yanked": False}],
        }
    })
    assert update_check.fetch_latest_version() == "1.2.0"


def test_fetch_latest_version_tie_break_order_independent(monkeypatch):
    """동률 tie-break는 releases 응답 순서와 무관하게 같아야 한다."""
    update_check = _fake_pypi_response(monkeypatch, {
        "releases": {
            "1.2.0": [{"yanked": False}],
            "1.2": [{"yanked": False}],
        }
    })
    assert update_check.fetch_latest_version() == "1.2.0"


def test_fetch_latest_version_releases_not_dict(monkeypatch):
    """releases가 dict가 아니면 조회 실패(None)로 처리한다."""
    update_check = _fake_pypi_response(monkeypatch, {
        "releases": ["1.2.3"],
    })
    assert update_check.fetch_latest_version() is None
