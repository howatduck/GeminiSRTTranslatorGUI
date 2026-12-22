# -*- coding: utf-8 -*-
"""Tkinter판 설정 저장소 — QSettings 대체 (JSON 파일 + 기존 설정 마이그레이션).

PyQt판은 QSettings(윈도우 레지스트리 / 리눅스 ~/.config ini)에 설정을
저장한다. Tkinter판은 같은 키·기본값을 JSON 파일에 저장하고, 파일이
없을 때 한 번만 기존 QSettings 저장소에서 값을 읽어와 이전한다
(PyQt6가 있으면 QSettings로 정확히, 없으면 ini/레지스트리 직접 파싱).

인터페이스는 QSettings의 value()/setValue()와 호환되게 맞췄다.
"""

import configparser
import json
import os
import sys
import tempfile


def default_settings_path(org, app):
    """플랫폼별 설정 파일 경로."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, org, f"{app}.json")
    if sys.platform == "darwin":
        return os.path.expanduser(
            os.path.join("~", "Library", "Preferences", org, f"{app}.json"))
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, org, f"{app}.json")


def _cast(value, default, type_):
    """QSettings의 type= 캐스팅과 같은 규칙으로 변환한다."""
    if type_ is None:
        return value
    try:
        if type_ is bool:
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            return str(value).strip().lower() in ("true", "1", "yes", "on")
        if type_ is int:
            return int(float(value)) if isinstance(value, str) else int(value)
        if type_ is float:
            return float(value)
        if type_ is str:
            return "" if value is None else str(value)
    except (TypeError, ValueError):
        return default
    return value


def _read_qsettings_via_pyqt(org, app):
    """PyQt6가 설치돼 있으면 QSettings에서 그대로 읽는다 (가장 정확)."""
    try:
        from PyQt6.QtCore import QSettings
    except Exception:
        return None
    try:
        qs = QSettings(org, app)
        data = {}
        for key in qs.allKeys():
            data[key] = qs.value(key)
        return data
    except Exception:
        return None


def _read_qsettings_ini(org, app):
    """리눅스/맥: ~/.config/<org>/<app>.conf 를 직접 파싱 (best effort)."""
    if sys.platform.startswith("win"):
        return None
    path = os.path.expanduser(os.path.join("~", ".config", org, f"{app}.conf"))
    if not os.path.isfile(path):
        return None
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        parser.read(path, encoding="utf-8")
    except Exception:
        return None
    data = {}
    for section in parser.sections():
        for key, val in parser.items(section):
            # QSettings는 그룹을 'group/key'로 평탄화한다
            data[key if section == "General" else f"{section}/{key}"] = val
    return data


def _read_qsettings_registry(org, app):
    """윈도우: HKCU\\Software\\<org>\\<app> 레지스트리를 직접 읽는다."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import winreg
    except Exception:
        return None
    data = {}
    try:
        root = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, os.path.join("Software", org, app))
    except OSError:
        return None
    try:
        i = 0
        while True:
            try:
                name, val, _ = winreg.EnumValue(root, i)
            except OSError:
                break
            data[name.replace("\\", "/")] = val
            i += 1
    finally:
        winreg.CloseKey(root)
    return data


def migrate_qsettings(org, app):
    """기존 QSettings 저장소에서 설정을 읽어온다. 실패하면 빈 dict."""
    for reader in (_read_qsettings_via_pyqt, _read_qsettings_ini,
                   _read_qsettings_registry):
        try:
            data = reader(org, app)
        except Exception:
            data = None
        if data:
            return dict(data)
    return {}


class JsonSettings:
    """QSettings 호환 인터페이스를 가진 JSON 설정 저장소.

    UI 스레드 전용·단일 인스턴스 계약이다 — 내부 락이 없으므로 다른
    스레드나 같은 경로의 두 번째 인스턴스와 공유하지 않는다. 공유가
    필요해지면 setValue→sync→롤백 전 구간을 잠그는 설계가 선행돼야 한다.
    """

    def __init__(self, org, app, path=None):
        self._org = org
        self._app = app
        self._path = path or default_settings_path(org, app)
        self._data = {}
        self._warned_unserializable = set()
        if os.path.isfile(self._path):
            try:
                with open(self._path, encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self._data = loaded
            except (OSError, ValueError):
                self._data = {}
        else:
            # 첫 실행: 기존(PyQt판) 설정을 한 번만 이전한다
            self._data = migrate_qsettings(org, app)
            if self._data:
                self.sync()

    # -- QSettings 호환 API -------------------------------------------------
    def value(self, key, default=None, type=None):
        if key not in self._data:
            return _cast(default, default, type) if type is not None else default
        return _cast(self._data[key], default, type)

    def setValue(self, key, val):
        had_key = key in self._data
        old_val = self._data.get(key)
        self._data[key] = val
        if not self.sync():
            # 저장 실패 시 메모리도 원래 상태로 되돌린다 — 디스크와 어긋난
            # 값을 value()가 계속 돌려주는 일을 막는다.
            if had_key:
                self._data[key] = old_val
            else:
                self._data.pop(key, None)

    def contains(self, key):
        return key in self._data

    def remove(self, key):
        if key in self._data:
            old_val = self._data.pop(key)
            if not self.sync():
                self._data[key] = old_val

    def allKeys(self):
        return list(self._data.keys())

    def sync(self):
        """디스크에 저장한다. 성공하면 True, 실패하면 False."""
        tmp = None
        try:
            # 직렬화 불가 키는 제외하고 나머지만 저장한다 — 키 하나 때문에
            # 정상 설정 전체가 저장되지 않는 연쇄 실패를 막는다.
            # 제외된 키는 메모리에만 남아 세션 중에는 계속 읽힌다.
            # 키·값을 함께 검증한다 — tuple 같은 불가 키는 값만 검사하면
            # 통과해 전체 dumps에서 터진다.
            data = {}
            skipped = []
            for key, val in self._data.items():
                try:
                    json.dumps({key: val}, ensure_ascii=False)
                    data[key] = val
                except (TypeError, ValueError, RecursionError):
                    skipped.append(key)
            # 경고는 키별 1회만 낸다 — 같은 불가 키 때문에 sync 때마다
            # 경고가 반복되지 않게 한다. 키가 사라지거나 직렬화 가능해지면
            # 집합에서 빠져, 다시 불가 값이 들어오면 새로 경고한다.
            self._warned_unserializable.intersection_update(skipped)
            new_skipped = [k for k in skipped
                           if k not in self._warned_unserializable]
            if new_skipped:
                self._warned_unserializable.update(new_skipped)
                print("[설정 저장 경고] 직렬화 불가 키 제외"
                      "(재시작 시 보존되지 않음): "
                      f"{', '.join(map(str, new_skipped))}",
                      file=sys.stderr)
            payload = json.dumps(data, ensure_ascii=False, indent=1)
            parent = os.path.dirname(self._path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            # 고유 임시 파일 — 다중 프로세스/인스턴스가 같은 경로에
            # sync해도 고정 .tmp 경로 충돌로 서로의 쓰기를 덮지 않는다
            # (인스턴스 내부 동시성은 위 클래스 계약대로 보장하지 않는다).
            fd, tmp = tempfile.mkstemp(
                dir=parent or ".", prefix=".settings-", suffix=".tmp")
            # closefd=False로 fd 소유권을 유지해 정확히 한 번만 닫는다 —
            # fdopen이 실패 단계에 따라 fd를 이미 닫았을 수 있어, 실패
            # 시 무조건 os.close하면 이중 close 위험이 있다. 닫힌 뒤에야
            # os.replace/tmp 정리가 Windows에서도 핸들에 막히지 않는다.
            try:
                with os.fdopen(fd, "w", encoding="utf-8",
                               closefd=False) as f:
                    f.write(payload)
            finally:
                os.close(fd)
            os.replace(tmp, self._path)
            tmp = None
            return True
        except (OSError, TypeError, ValueError, RecursionError) as e:
            if tmp is not None:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            print(f"[설정 저장 실패] {self._path}: {e}", file=sys.stderr)
            return False

    @property
    def path(self):
        return self._path
