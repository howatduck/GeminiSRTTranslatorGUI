# -*- coding: utf-8 -*-
"""Tkinter 포팅(app_tk) 회귀 테스트.

설정 저장소·워커·모델 체인은 디스플레이 없이도 검증하고, 창 구성
테스트는 DISPLAY가 있을 때만(xvfb-run) 실행한다.
"""

import json
import os
import queue
import threading
import time
import types

import pytest


# ----------------------------------------------------------------------
# JsonSettings
# ----------------------------------------------------------------------
def test_json_settings_roundtrip_and_casts(tmp_path):
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    assert s.value("missing", "dflt") == "dflt"
    s.setValue("batch_size", 250)
    s.setValue("append_lang", True)
    s.setValue("temperature", 0.7)
    s.setValue("last_model", "gemini-x")

    s2 = JsonSettings("Org", "App", path=path)
    assert s2.value("batch_size", 0, type=int) == 250
    assert s2.value("append_lang", False, type=bool) is True
    assert s2.value("temperature", 0.0, type=float) == 0.7
    assert s2.value("last_model", "", type=str) == "gemini-x"
    # 문자열로 저장된 값의 캐스팅 (QSettings ini 이전 대비)
    s2.setValue("flag_str", "true")
    assert s2.value("flag_str", False, type=bool) is True
    s2.setValue("num_str", "42")
    assert s2.value("num_str", 0, type=int) == 42


def test_json_settings_relative_path_no_dir(tmp_path, monkeypatch):
    """디렉터리 없는 상대 경로(settings.json)도 저장·재로드돼야 한다."""
    from app_tk.settings import JsonSettings

    monkeypatch.chdir(tmp_path)
    s = JsonSettings("Org", "App", path="settings.json")
    s.setValue("batch_size", 123)
    assert (tmp_path / "settings.json").is_file()
    s2 = JsonSettings("Org", "App", path="settings.json")
    assert s2.value("batch_size", 0, type=int) == 123


def test_json_settings_unserializable_value_does_not_raise(tmp_path):
    """직렬화 불가 값(set 등)이 있어도 setValue가 예외를 던지지 않고 .tmp를 남기지 않는다.
    불가 키만 제외하고 정상 키는 계속 저장돼야 한다 (연쇄 실패 방지)."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("ok", 1)
    s.setValue("bad", {1, 2, 3})  # json.dump 불가
    s.setValue("raw", b"\x00\x01")  # bytes도 직렬화 불가 (QByteArray 계열)
    assert not os.path.exists(path + ".tmp")
    # 불가 키를 제외한 나머지는 저장된다
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"ok": 1}
    # 불가 키는 메모리에만 남아 세션 중에는 계속 읽힌다
    assert s.value("bad") == {1, 2, 3}
    assert s.value("raw") == b"\x00\x01"
    # 이후 정상 setValue도 계속 저장된다
    s.setValue("later", 2)
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"ok": 1, "later": 2}


def test_json_settings_setvalue_failure_restores_memory(tmp_path, monkeypatch):
    """저장 실패 시 setValue가 메모리도 원래 상태로 되돌려야 한다 —
    디스크는 이전 값인데 value()만 새 값을 돌려주는 불일치 방지."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("ok", 1)

    def _boom(*args, **kwargs):
        raise OSError("replace 실패 시뮬레이션")

    monkeypatch.setattr("os.replace", _boom)
    s.setValue("ok", 2)  # 기존 키 덮어쓰기 실패
    assert s.value("ok") == 1
    s.setValue("new", 3)  # 신규 키 추가 실패
    assert not s.contains("new")
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"ok": 1}


def test_json_settings_remove_failure_restores_key(tmp_path, monkeypatch):
    """저장 실패 시 remove가 삭제한 키를 메모리에 복원해야 한다."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("ok", 1)

    def _boom(*args, **kwargs):
        raise OSError("replace 실패 시뮬레이션")

    monkeypatch.setattr("os.replace", _boom)
    s.remove("ok")
    assert s.contains("ok")
    assert s.value("ok") == 1
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"ok": 1}


def test_json_settings_unserializable_warns_once_per_key(tmp_path, capsys):
    """직렬화 불가 키 경고는 키별 1회만 나가고, 키가 빠졌다가 다시
    불가 값이 되면 새로 경고한다."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("bad", {1, 2})
    s.setValue("ok", 1)
    s.sync()
    err = capsys.readouterr().err
    assert err.count("[설정 저장 경고]") == 1
    assert "재시작 시 보존되지 않음" in err
    # 키를 뺐다가 다시 불가 값을 넣으면 경고가 다시 나간다
    s.remove("bad")
    capsys.readouterr()
    s.setValue("bad", {3, 4})
    assert capsys.readouterr().err.count("[설정 저장 경고]") == 1


def test_json_settings_non_str_unserializable_key_does_not_block(tmp_path):
    """비str 키의 직렬화 불가 값이 경고 포맷에서 TypeError를 내
    정상 키 저장까지 전부 막던 회귀를 막는다."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue(123, {1, 2})  # 키가 int, 값이 직렬화 불가
    s.setValue("later", 9)
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"later": 9}
    # 불가 키는 메모리에만 남는다
    assert s.value(123) == {1, 2}


def test_json_settings_sync_failure_removes_tmp(tmp_path, monkeypatch):
    """쓰기·교체 실패 시 .tmp 잔류 파일을 정리한다."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("ok", 1)

    def _boom(*args, **kwargs):
        raise OSError("replace 실패 시뮬레이션")

    monkeypatch.setattr("os.replace", _boom)
    s.sync()  # 예외 없이 조용히 실패해야 한다
    assert not os.path.exists(path + ".tmp")
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"ok": 1}


def test_json_settings_migrates_qsettings_ini(tmp_path, monkeypatch):
    from app_tk.settings import JsonSettings

    home = tmp_path / "home"
    conf_dir = home / ".config" / "GeminiSrtTranslatorGUI"
    conf_dir.mkdir(parents=True)
    (conf_dir / "GeminiSrtTranslatorGUI.conf").write_text(
        "[General]\n"
        "gemini_api_key_1=migrated-key\n"
        "batch_size=777\n"
        "append_lang=true\n",
        encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("app_tk.settings._read_qsettings_via_pyqt",
                        lambda org, app: None)

    path = str(tmp_path / "tk.json")
    s = JsonSettings("GeminiSrtTranslatorGUI", "GeminiSrtTranslatorGUI", path=path)
    assert s.value("gemini_api_key_1", "") == "migrated-key"
    assert s.value("batch_size", 0, type=int) == 777
    assert s.value("append_lang", False, type=bool) is True
    # 이전 결과가 JSON 파일로 고정됐는지
    assert json.loads(open(path, encoding="utf-8").read())["batch_size"] in (777, "777")


# ----------------------------------------------------------------------
# Signal / 워커
# ----------------------------------------------------------------------
def test_signal_dispatch_and_disconnect():
    from app_tk.workers import Signal

    sig = Signal()
    got = []
    sig.connect(got.append)
    sig.emit("a")
    sig.disconnect(got.append)
    sig.emit("b")
    assert got == ["a"]

    dispatched = []
    sig2 = Signal()
    sig2.dispatch = dispatched.append
    seen = []
    sig2.connect(seen.append)
    sig2.emit("x")
    assert seen == [] and len(dispatched) == 1
    dispatched[0]()
    assert seen == ["x"]


def test_model_fetcher_tk_filter_parity(monkeypatch):
    import app_tk.workers as workers

    class _M:
        def __init__(self, name, methods):
            self.name = name
            self.supported_generation_methods = methods

    class _Models:
        def list(self):
            return [
                _M("models/gemini-2.5-flash", ["generateContent"]),
                _M("models/gemini-embedding-001", ["embedContent"]),
                _M("models/gemini-omni-1.2-flash", []),
            ]

    fake_client = types.SimpleNamespace(models=_Models())
    monkeypatch.setattr(workers, "genai",
                        types.SimpleNamespace(Client=lambda api_key: fake_client))

    for include_all, expected in (
        (False, ["gemini-2.5-flash"]),
        (True, ["gemini-2.5-flash", "gemini-embedding-001", "gemini-omni-1.2-flash"]),
    ):
        thread = workers.ModelFetcherThread("key", include_all=include_all)
        got = []
        thread.models_fetched.connect(got.append)
        thread.run()
        assert got == [expected]


def test_translation_worker_tk_cancel(monkeypatch):
    import app_tk.workers as workers
    from core.backend import BackendCancelRequested

    class FakeAdapter:
        def run(self, args, mode=None, cancel_token=None):
            for _ in range(200):
                if cancel_token and cancel_token():
                    raise BackendCancelRequested("cancelled")
                time.sleep(0.05)
            raise AssertionError("취소가 걸리지 않음")

    monkeypatch.setattr(workers, "GstAdapter", FakeAdapter)
    job_queue = queue.Queue()
    job_queue.put(("in.srt", "Korean", "out.srt", False, None, None))
    worker = workers.TranslationWorker(["key"], job_queue, {"task_mode": "translate"})
    finished = threading.Event()
    translated = []
    worker.finished_signal.connect(finished.set)
    worker.job_translated.connect(lambda *a: translated.append(a))
    worker.start()
    time.sleep(0.3)
    worker.requestInterruption()
    assert finished.wait(timeout=5)
    worker.join(timeout=5)
    assert translated == []


# ----------------------------------------------------------------------
# 모델 체인 (Tk 변수 없이 스텁으로 검증)
# ----------------------------------------------------------------------
def _chain_window(order, disabled=(), fallback_on=True, show_all=False):
    from app_tk.main_window import TranslatorAppTk

    win = object.__new__(TranslatorAppTk)
    win.vars = {"model_fallback": types.SimpleNamespace(get=lambda: fallback_on)}
    win.model_fallback_order = list(order)
    win.model_fallback_disabled = list(disabled)
    win.show_all_models = show_all
    return win


def test_tk_model_chain_parity():
    win = _chain_window(["m2", "m3"])
    assert win._model_chain("m1") == ["m1", "m2", "m3"]
    win = _chain_window(["m2", "m3"], fallback_on=False)
    assert win._model_chain("m1") == ["m1"]
    win = _chain_window(["m2", "m3"], disabled=["m2"])
    assert win._model_chain("m1") == ["m1", "m3"]
    # 번역 불가 모델은 기본 제외, '모든 모델 표시'면 포함 (PyQt판과 동일)
    win = _chain_window(["gemini-embedding-001", "m2"])
    assert win._model_chain("m1") == ["m1", "m2"]
    win = _chain_window(["gemini-embedding-001", "m2"], show_all=True)
    assert win._model_chain("m1") == ["m1", "gemini-embedding-001", "m2"]


# ----------------------------------------------------------------------
# 창 구성 (디스플레이 필요)
# ----------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_tk_window_builds_and_settings_roundtrip(tmp_path):
    tk = pytest.importorskip("tkinter")
    import app_tk.main_window as mw
    if mw.gst is None:
        pytest.skip("gemini-srt-translator 미설치 환경 (시작 경고 모달 방지)")
    from app_tk.main_window import TranslatorAppTk

    root = tk.Tk()
    root.withdraw()
    try:
        path = str(tmp_path / "tk-settings.json")
        app = TranslatorAppTk(root, settings_path=path)
        # 핵심 위젯·변수가 구성됐는지
        assert app.vars["model"].get()
        assert app.log_output is not None
        app.api_key_vars[0].set("test-key-1")
        app.vars["batch"].set(321)
        app.save_settings()
        data = json.loads(open(path, encoding="utf-8").read())
        assert data["gemini_api_key_1"] == "test-key-1"
        assert data["batch_size"] == 321

        # 재시작(새 인스턴스) 시 복원되는지
        app2 = TranslatorAppTk(root, settings_path=path)
        assert app2.api_key_vars[0].get() == "test-key-1"
        assert app2.vars["batch"].get() == 321
    finally:
        root.destroy()


# ----------------------------------------------------------------------
# 2단계: 레트로 테마 + 다이얼로그 4종 (디스플레이 필요)
# ----------------------------------------------------------------------
class _StubApp:
    """다이얼로그 테스트용 최소 앱 스텁 (tr_str만 실제 i18n 사용)."""

    app_lang = "ko"
    custom_presets = {}
    input_files = []

    def tr_str(self, key, **kwargs):
        from app.i18n import I18N
        template = I18N["ko"].get(key, key)
        if kwargs:
            try:
                return template.format(**kwargs)
            except Exception:
                return template
        return template


def _no_modal(monkeypatch):
    class FakeMB:
        @staticmethod
        def showinfo(*a, **k):
            return "ok"

        @staticmethod
        def showwarning(*a, **k):
            return "ok"

        @staticmethod
        def showerror(*a, **k):
            return "ok"

        @staticmethod
        def askyesno(*a, **k):
            return True

    monkeypatch.setattr("app_tk.dialogs2.messagebox", FakeMB)


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_retro_theme_applies_and_strip_builds(tmp_path):
    tk = pytest.importorskip("tkinter")
    from app_tk.theme import apply_retro_theme, make_title_strip, FACE, NAVY

    root = tk.Tk()
    root.withdraw()
    try:
        apply_retro_theme(root)
        assert root.cget("background") == FACE
        strip = make_title_strip(root, "TEST", "sub")
        assert str(strip.cget("background")) == NAVY
        # 이름 폰트가 GC로 사라지지 않고 유지되는지 (버튼 폭 폭증 회귀 방지)
        from tkinter import font as tkfont
        from tkinter import ttk as _ttk
        assert "RetroUI" in tkfont.names()
        btn = _ttk.Button(root, text="전체 해제")
        btn.pack()
        root.update_idletasks()
        assert btn.winfo_reqwidth() < 130
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_preview_dialog_loads_edits_and_saves(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    _no_modal(monkeypatch)
    from app_tk.dialogs2 import SubtitlePreviewDialogTk

    srt = ("1\n00:00:01,000 --> 00:00:02,000\nHello world\n\n"
           "2\n00:00:03,000 --> 00:00:04,000\nSecond line\n")
    trans = tmp_path / "movie.ko.srt"
    orig = tmp_path / "movie.srt"
    trans.write_text(srt, encoding="utf-8")
    orig.write_text(srt, encoding="utf-8")

    root = tk.Tk()
    root.withdraw()
    try:
        dlg = SubtitlePreviewDialogTk(root, _StubApp(), str(trans), str(orig))
        root.update_idletasks()
        assert len(dlg.trans_entries) == 2
        assert len(dlg.tree.get_children()) == 2
        # 검색 필터
        dlg.search_var.set("Second")
        assert len(dlg.tree.get_children()) == 1
        dlg.search_var.set("")
        # 편집 반영 + 저장 (백업 생성 포함)
        dlg.trans_entries[0]["text"] = "안녕 세상"
        dlg._dirty = True
        dlg._save()
        saved = trans.read_text(encoding="utf-8")
        assert "안녕 세상" in saved
        assert (tmp_path / "movie.ko.srt.bak").exists()
        dlg._close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_skill_and_agent_dialogs(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    _no_modal(monkeypatch)
    from app_tk.dialogs2 import AgentExchangeDialogTk, SkillInstallDialogTk

    root = tk.Tk()
    root.withdraw()
    try:
        # 스킬 설치: 프로젝트 범위로 agy 대상 설치 → 결과 텍스트가 채워짐
        skill = SkillInstallDialogTk(root, _StubApp())
        skill.scope_var.set(1)
        skill._on_scope_changed()
        skill.folder_var.set(str(tmp_path))
        skill.cmb_platform.current(skill._target_ids.index("agy"))
        skill._do_install()
        assert skill.result.get("1.0", "end").strip()
        skill._close()

        # 에이전트 교환: 내보내기 → 상태 확인까지
        srt = tmp_path / "ep.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n",
                       encoding="utf-8")
        agent = AgentExchangeDialogTk(root, _StubApp())
        agent.file_var.set(str(srt))
        agent._do_export()
        out = agent.result.get("1.0", "end")
        assert out.strip()
        agent._do_status()
        assert agent.result.get("1.0", "end").strip()
        agent._close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_subtitle_tools_dialog_empty_folder(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    _no_modal(monkeypatch)
    from app_tk.dialogs2 import SubtitleToolsDialogTk

    root = tk.Tk()
    root.withdraw()
    try:
        dlg = SubtitleToolsDialogTk(root, _StubApp())
        dlg.folder_var.set(str(tmp_path))
        dlg._refresh_preview()  # 빈 폴더: 예외 없이 종료
        dlg._close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_dialog_bottom_buttons_not_clipped(tmp_path, monkeypatch):
    """하단 버튼 행이 로그 Text에 밀려 높이 0이 되면 안 된다 (실행 버튼 실종 버그)."""
    tk = pytest.importorskip("tkinter")
    _no_modal(monkeypatch)
    from app_tk.dialogs2 import AgentExchangeDialogTk, SubtitleToolsDialogTk

    root = tk.Tk()  # withdraw하면 transient 다이얼로그도 따라 숨는다

    def _settle(widget):
        for _ in range(40):
            root.update()
            if widget.winfo_height() > 1:
                return
            time.sleep(0.05)
        root.update()

    try:
        dlg = SubtitleToolsDialogTk(root, _StubApp())
        _settle(dlg.btn_run)
        assert dlg.btn_run.winfo_height() > 10
        assert dlg.btn_close.winfo_height() > 10
        dlg._close()

        agent = AgentExchangeDialogTk(root, _StubApp())
        close_btn = agent.dlg.winfo_children()[-1].winfo_children()[0]
        _settle(close_btn)
        assert close_btn.winfo_height() > 10
        agent._close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_dialog_bottom_buttons_not_clipped_more_dialogs(tmp_path, monkeypatch):
    """SkillInstall 버튼 행과 Preview 편집창 버튼 행도 클리핑되면 안 된다."""
    tk = pytest.importorskip("tkinter")
    from tkinter import ttk
    _no_modal(monkeypatch)
    from app_tk.dialogs2 import SkillInstallDialogTk, SubtitlePreviewDialogTk

    root = tk.Tk()  # withdraw하면 transient 다이얼로그도 따라 숨는다

    def _settle(widget):
        for _ in range(40):
            root.update()
            if widget.winfo_height() > 1:
                return
            time.sleep(0.05)
        root.update()

    def _buttons(widget):
        return [w for w in _all_children(widget) if isinstance(w, ttk.Button)]

    try:
        skill = SkillInstallDialogTk(root, _StubApp())
        _settle(skill.btn_install)
        assert skill.btn_install.winfo_height() > 10
        for btn in _buttons(skill.dlg):
            assert btn.winfo_height() > 10
        skill._close()

        srt = tmp_path / "sample.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\n안녕하세요\n\n",
                       encoding="utf-8")
        preview = SubtitlePreviewDialogTk(root, _StubApp(), str(srt))
        assert len(preview.trans_entries) == 1
        _settle(preview.btn_save)
        preview._edit_entry(0)
        edit_dlg = next(w for w in _all_children(preview.dlg)
                        if isinstance(w, tk.Toplevel) and w is not preview.dlg)
        btns = _buttons(edit_dlg)
        assert len(btns) == 2  # 확인/취소
        _settle(btns[0])
        for btn in btns:
            assert btn.winfo_height() > 10
        edit_dlg.destroy()
        preview._close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_enable_file_drop_degrades_gracefully():
    tk = pytest.importorskip("tkinter")
    from app_tk.widgets import enable_file_drop

    root = tk.Tk()
    root.withdraw()
    try:
        lb = tk.Listbox(root)
        result = enable_file_drop(lb, lambda paths: None)
        assert result in (True, False)  # tkinterdnd2 유무에 따라 다름, 크래시만 없으면 됨
    finally:
        root.destroy()


# ----------------------------------------------------------------------
# 레트로 아이콘 + 스플래시
# ----------------------------------------------------------------------
def test_tk_icon_assets_valid():
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    png = os.path.join(root_dir, "assets", "app_tk.png")
    ico = os.path.join(root_dir, "assets", "app_tk.ico")
    assert os.path.isfile(png) and os.path.getsize(png) > 500
    assert os.path.isfile(ico) and os.path.getsize(ico) > 1000
    with open(png, "rb") as f:
        assert f.read(8) == b"\x89PNG\r\n\x1a\n"
    with open(ico, "rb") as f:
        assert f.read(4) == b"\x00\x00\x01\x00"  # ICO 매직


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_splash_constructs_and_progresses(tmp_path):
    tk = pytest.importorskip("tkinter")
    from app_tk.splash import SplashScreen
    from app_tk.theme import apply_retro_theme

    root = tk.Tk()
    root.withdraw()
    try:
        apply_retro_theme(root)
        splash = SplashScreen(root)
        splash.set_progress(0.5, "절반 로딩 중...")
        assert splash._fraction == 0.5
        assert splash.status_var.get() == "절반 로딩 중..."
        splash.set_progress(1.0, "완료")
        splash.close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_failure_help_toggle_gates_dialog(tmp_path):
    tk = pytest.importorskip("tkinter")
    import app_tk.main_window as mw
    if mw.gst is None:
        pytest.skip("gemini-srt-translator 미설치 환경 (시작 경고 모달 방지)")
    from app_tk.main_window import TranslatorAppTk

    root = tk.Tk()
    root.withdraw()
    try:
        path = str(tmp_path / "tk-fh.json")
        app = TranslatorAppTk(root, settings_path=path)
        # 기본값은 켜짐 (기존 동작 유지)
        assert app.vars["show_failure_help"].get() is True
        assert app._failure_help_enabled() is True

        shown = []
        app._show_failure_dialog = shown.append
        app._failure_help_pending = 3
        app._maybe_show_failure_dialog()
        assert shown == [3]
        assert app._failure_help_pending == 0

        # 끄면 설정에 즉시 저장되고, 안내창은 건너뛴다
        app.vars["show_failure_help"].set(False)
        app._sync_failure_help()
        data = json.loads(open(path, encoding="utf-8").read())
        assert data["show_failure_help"] is False
        app._failure_help_pending = 2
        app._maybe_show_failure_dialog()
        assert shown == [3]  # 추가 호출 없음
        assert app._failure_help_pending == 0

        # 재시작 시 꺼진 상태가 복원된다
        app2 = TranslatorAppTk(root, settings_path=path)
        assert app2.vars["show_failure_help"].get() is False
        assert app2._failure_help_enabled() is False
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_custom_lang_placeholder_shows_guidance(tmp_path):
    tk = pytest.importorskip("tkinter")
    import app_tk.main_window as mw
    if mw.gst is None:
        pytest.skip("gemini-srt-translator 미설치 환경 (시작 경고 모달 방지)")
    from app_tk.main_window import TranslatorAppTk

    root = tk.Tk()
    root.withdraw()
    try:
        app = TranslatorAppTk(root, settings_path=str(tmp_path / "tk-ph.json"))
        label = app._custom_lang_ph
        # Qt판과 같은 안내문구, 값은 오염시키지 않는다
        assert label.cget("text") == app.tr_str("custom_lang_ph")
        assert app.vars["custom_lang"].get() == ""
        root.update_idletasks()
        assert label.place_info()  # 빈 칸이라 안내가 보인다
        # 입력하면 사라지고, 지우면 돌아온다
        app.vars["custom_lang"].set("Vietnamese")
        assert not label.place_info()
        app.vars["custom_lang"].set("")
        root.update_idletasks()
        assert label.place_info()
    finally:
        root.destroy()


# ----------------------------------------------------------------------
# UI 언어 전환 (영어 선택 시 전체 영문화 — Qt판 update_ui_language 패리티)
# ----------------------------------------------------------------------
def _registered(app, key):
    return next(w for w, k, _kw in app._i18n_texts if k == key)


def _all_children(widget):
    """위젯 서브트리 전수 순회 (팝업 내부 버튼 탐색용)."""
    yield widget
    for child in widget.winfo_children():
        yield from _all_children(child)


def _fix_start_language(app, lang="한국어"):
    """테스트 시작 언어 고정 — 마이그레이션된 QSettings가 시작 언어에
    영향을 주지 않게 명시적으로 설정한다."""
    app.vars["app_lang"].set(lang)
    app._on_app_lang_changed()


def _root_alive(root):
    """파괴된 Tk 인터프리터에서는 winfo_exists() 자체가 TclError라 감싼다."""
    import tkinter as tk
    try:
        return bool(root.winfo_exists())
    except tk.TclError:
        return False


def _make_tk_app(tmp_path, name="tk-lang.json"):
    """언어 전환 테스트용 앱 생성 (기존 창 테스트와 같은 가드 패턴)."""
    tk = pytest.importorskip("tkinter")
    import app_tk.main_window as mw
    if mw.gst is None:
        pytest.skip("gemini-srt-translator 미설치 환경 (시작 경고 모달 방지)")
    from app_tk.main_window import TranslatorAppTk
    root = tk.Tk()
    root.withdraw()
    app = TranslatorAppTk(root, settings_path=str(tmp_path / name))
    return root, app


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_i18n_key_parity():
    from app.i18n import I18N
    assert set(I18N["ko"]) == set(I18N["en"])


def test_errors_bilingual_classify_and_advice():
    from core.errors import classify_worker_error, failure_advice, failure_kind

    class QuotaError(Exception):
        pass

    en_msg = classify_worker_error(
        QuotaError("429 quota exceeded"), msg_key="Key 1/2",
        base_name="a.srt", lang="en")
    assert en_msg.startswith("Job failed")
    assert "quota" in en_msg.lower()
    # 영어 메시지도 종류 판정 키워드를 유지한다
    assert failure_kind(en_msg) == "quota"
    label, advice = failure_advice([en_msg], lang="en")
    assert label == "API quota exhausted"
    assert advice and all("가" not in line[:1] for line in advice)

    ko_msg = classify_worker_error(
        QuotaError("429 quota exceeded"), msg_key="키 1/2",
        base_name="a.srt")
    assert ko_msg.startswith("작업 실패")
    label_ko, _ = failure_advice([ko_msg])
    assert label_ko == "API 할당량 고갈"


def test_worker_tr_english():
    from app.workers import _tr as qt_tr
    from app_tk.workers import TranslationWorker as TkWorker

    assert qt_tr("en", "wrk_no_genai") == \
        "The google-genai library is not available."
    assert qt_tr("ko", "wrk_no_genai") == "google-genai 라이브러리가 없습니다."
    assert qt_tr("en", "wrk_start", task="Translate", count=2) == \
        "==== Translate worker started (API keys: 2) ===="

    import queue as _queue
    worker = TkWorker([], _queue.Queue(), {}, lang="en")
    assert worker._tr("wrk_job_translate") == "Translate"
    assert worker._tr("wrk_key_label", index=1, total=3) == "Key 1/3"


def test_tk_worker_job_messages_bilingual():
    """Tk 워커 실행 경로: {key}/{lang} 플레이스홀더 충돌 없이 영어로 찍힌다."""
    import queue as _queue

    import app_tk.workers as tk_workers

    class _FakeBackend:
        def __init__(self):
            self.seen = []

        def run(self, args, mode=None, cancel_token=None):
            self.seen.append(args["model_name"])

    backend = _FakeBackend()
    orig = tk_workers.GstAdapter
    tk_workers.GstAdapter = lambda: backend
    try:
        jobs = _queue.Queue()
        jobs.put(("in.srt", "Korean", "out.ko.srt", False, None, None))
        worker = tk_workers.TranslationWorker(
            ["key1"], jobs, {"model_chain": ["m1"], "batch_size": 100},
            lang="en")
        logs, oks = [], []
        worker.progress_update.connect(logs.append)
        worker.job_translated.connect(lambda p, lang: oks.append(p))
        worker.run()
    finally:
        tk_workers.GstAdapter = orig
    assert backend.seen == ["m1"]
    assert oks == ["out.ko.srt"]
    assert any("worker started" in line for line in logs)
    assert any("Job start" in line for line in logs)


def test_tk_language_switch_retexts_main_window(tmp_path):
    from app.i18n import I18N
    root, app = _make_tk_app(tmp_path)
    try:
        _fix_start_language(app, "한국어")
        assert app.btn_start.cget("text") == "🚀 작업 시작"
        assert app.api_group.cget("text") == "API 키 설정"
        assert app.advanced_dialog.title() == "고급 설정 및 튜닝 (v3.8.3 기능)"
        assert app.api_keys_dialog.title() == "API 키 관리 (최대 10개)"
        assert _registered(app, "chk_streaming").cget("text") == "스트리밍"
        assert app.api_key_labels[0].cget("text") == "API 키 1:"
        assert app.chk_model_fallback.cget("text") == "폴백 사용"
        assert app.btn_model_order.cget("text") == "폴백 순서..."
        assert _registered(app, "chk_signature").cget("text") == "자막 서명 삽입"
        app.vars["signature_pos"].set("자막 끝")
        assert app._signature_pos_data() == "end"

        app.vars["app_lang"].set("English")
        app._on_app_lang_changed()
        assert app.btn_start.cget("text") == "🚀 Start Task"
        assert app.btn_stop.cget("text") == "🛑 Stop Task"
        assert app.api_group.cget("text") == "API Key Settings"
        assert app.file_lang_group.cget("text") == \
            I18N["en"]["file_lang_group_title"]
        assert app.advanced_dialog.title() == I18N["en"]["advanced_dialog_title"]
        assert app.api_keys_dialog.title() == I18N["en"]["dialog_api_title"]
        assert _registered(app, "chk_streaming").cget("text") == \
            I18N["en"]["chk_streaming"]
        assert _registered(app, "chk_show_failure_help").cget("text") == \
            I18N["en"]["chk_show_failure_help"]
        assert _registered(app, "btn_fetch").cget("text") == "Fetch Models"
        assert app.btn_advanced.cget("text") == I18N["en"]["btn_advanced"]
        assert app.chk_model_fallback.cget("text") == "Use model fallback"
        assert app.btn_model_order.cget("text") == "Fallback Order..."
        assert _registered(app, "chk_signature").cget("text") == \
            "Insert subtitle signature"
        # 서명 위치: 표시만 영어로 바뀌고 데이터(end)는 유지된다
        assert list(app.cmb_signature_pos.cget("values")) == \
            ["Start of file", "End of file"]
        assert app.vars["signature_pos"].get() == "End of file"
        assert app._signature_pos_data() == "end"
        assert app.api_key_labels[0].cget("text") == "API Key 1:"
        assert app.api_key_labels[9].cget("text") == "API Key 10:"
        assert app.vars["audio_label"].get() == I18N["en"]["lbl_audio_file_ph"]

        app.vars["app_lang"].set("한국어")
        app._on_app_lang_changed()
        assert app.btn_start.cget("text") == "🚀 작업 시작"
        assert app.api_group.cget("text") == "API 키 설정"
        assert _registered(app, "chk_streaming").cget("text") == "스트리밍"
        assert app.vars["signature_pos"].get() == "자막 끝"
        assert app._signature_pos_data() == "end"
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_tk_dialogs_follow_app_language(tmp_path):
    from app.i18n import I18N
    from app_tk.dialogs2 import SkillInstallDialogTk, SubtitlePreviewDialogTk
    root, app = _make_tk_app(tmp_path, "tk-lang2.json")
    try:
        # 한글 모드 제목부터 (제목 키가 그대로 노출되는 버그 회귀 방지)
        _fix_start_language(app, "한국어")
        skill_ko = SkillInstallDialogTk(app.root, app)
        try:
            assert skill_ko.dlg.title() == I18N["ko"]["skill_dialog_title"]
        finally:
            skill_ko._close()

        app.vars["app_lang"].set("English")
        app._on_app_lang_changed()

        skill = SkillInstallDialogTk(app.root, app)
        try:
            assert skill.dlg.title() == I18N["en"]["skill_dialog_title"]
            assert "All" in list(skill.cmb_platform.cget("values"))
        finally:
            skill._close()

        srt = tmp_path / "en.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nHello\n",
                       encoding="utf-8")
        preview = SubtitlePreviewDialogTk(app.root, app, str(srt))
        try:
            assert preview.dlg.title() == I18N["en"]["preview_title"]
            assert preview.tree.heading("trans", "text") == \
                I18N["en"]["preview_col_trans"]
        finally:
            preview._request_close()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_checkable_dropdown_close_button_follows_language(tmp_path):
    """드롭다운 팝업 닫기 버튼이 앱 언어를 따른다 (하드코딩 '닫기' 회귀 방지)."""
    import tkinter as tk
    from tkinter import ttk
    root, app = _make_tk_app(tmp_path, "tk-close-btn.json")
    try:
        _fix_start_language(app, "한국어")
        app.cmb_langs._toggle_popup()
        root.update_idletasks()
        try:
            btns = [w for w in _all_children(app.cmb_langs._popup)
                    if isinstance(w, ttk.Button)]
            assert [b.cget("text") for b in btns] == ["닫기"]
        finally:
            app.cmb_langs._close_popup()

        _fix_start_language(app, "English")
        app.cmb_langs._toggle_popup()
        root.update_idletasks()
        try:
            btns = [w for w in _all_children(app.cmb_langs._popup)
                    if isinstance(w, ttk.Button)]
            assert [b.cget("text") for b in btns] == ["Close"]
        finally:
            app.cmb_langs._close_popup()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_saved_language_applies_at_startup(tmp_path):
    """저장된 언어(en)로 시작하면 빌드된 UI가 영어로 뜬다
    (load_settings가 app_lang만 복원하고 문구를 갱신하지 않던 회귀 방지).
    설정 파일이 이미 있으면 QSettings 마이그레이션을 타지 않아 결정적이다."""
    import json
    from app.i18n import I18N
    (tmp_path / "tk-saved-en.json").write_text(
        json.dumps({"app_lang": "en"}), encoding="utf-8")
    root, app = _make_tk_app(tmp_path, "tk-saved-en.json")
    try:
        # 수동 언어 전환 호출 없이, 생성 직후부터 영어 UI여야 한다
        assert app.btn_start.cget("text") == "🚀 Start Task"
        assert app.api_group.cget("text") == I18N["en"]["api_group_title"]
        assert app.vars["app_lang"].get() == "English"
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_checkable_dropdown_close_button_updates_while_open(tmp_path):
    """팝업이 열린 채로 언어를 바꾸면 열린 닫기 버튼 문구도 즉시 바뀐다."""
    import tkinter as tk
    from tkinter import ttk
    root, app = _make_tk_app(tmp_path, "tk-close-open.json")
    try:
        _fix_start_language(app, "한국어")
        app.cmb_langs._toggle_popup()
        root.update_idletasks()
        try:
            btns = [w for w in _all_children(app.cmb_langs._popup)
                    if isinstance(w, ttk.Button)]
            assert [b.cget("text") for b in btns] == ["닫기"]
            _fix_start_language(app, "English")
            root.update_idletasks()
            btns = [w for w in _all_children(app.cmb_langs._popup)
                    if isinstance(w, ttk.Button)]
            assert [b.cget("text") for b in btns] == ["Close"]
        finally:
            app.cmb_langs._close_popup()
    finally:
        root.destroy()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="DISPLAY 없음 (xvfb-run 필요)")
def test_on_close_skips_wait_when_fetcher_idle(tmp_path):
    """가져오기 스레드가 없으면 대기 없이 바로 닫힌다."""
    root, app = _make_tk_app(tmp_path, "tk-close-idle.json")
    try:
        app.translation_worker = None
        app.model_fetcher_thread = None
        app._on_close()
        assert not _root_alive(root)
    finally:
        if _root_alive(root):
            root.destroy()


def test_json_settings_unserializable_key_does_not_block(tmp_path):
    """tuple 같은 직렬화 불가 키가 있어도 정상 키 저장이 막히지 않는다 —
    값만 사전 검증하면 불가 키가 전체 dumps에서 터지던 구멍."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue((1, 2), "x")
    s.setValue("ok", 1)
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"ok": 1}
    assert s.value((1, 2)) == "x"  # 메모리에만 남는다


def test_json_settings_sync_uses_unique_tmp_and_cleans_up(tmp_path, monkeypatch):
    """sync는 고정 .tmp가 아닌 고유 임시 파일을 쓰고 잔류를 남기지 않는다 —
    같은 경로 동시 sync 경합 방지."""
    import tempfile as _tempfile

    from app_tk.settings import JsonSettings

    seen = []
    real_mkstemp = _tempfile.mkstemp

    def _spy(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        seen.append(name)
        return fd, name

    monkeypatch.setattr("app_tk.settings.tempfile.mkstemp", _spy)
    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("a", 1)
    s.setValue("b", 2)
    assert len(seen) == 2 and len(set(seen)) == 2
    assert all(not os.path.exists(name) for name in seen)
    assert not list(tmp_path.glob(".settings-*.tmp"))


def test_json_settings_fdopen_failure_closes_fd_once(tmp_path, monkeypatch):
    """os.fdopen 실패 시 fd를 정확히 한 번 닫고 tmp를 남기지 않으며
    기존 파일과 메모리 롤백이 보존된다."""
    from app_tk.settings import JsonSettings

    path = str(tmp_path / "settings.json")
    s = JsonSettings("Org", "App", path=path)
    s.setValue("a", 1)

    real_close = os.close
    closed = []

    def _spy_close(fd):
        closed.append(fd)
        return real_close(fd)

    def _fail_fdopen(fd, *args, **kwargs):
        raise OSError("fdopen 실패 주입")

    monkeypatch.setattr("app_tk.settings.os.fdopen", _fail_fdopen)
    monkeypatch.setattr("app_tk.settings.os.close", _spy_close)
    s.setValue("b", 2)
    assert len(closed) == 1
    assert not list(tmp_path.glob(".settings-*.tmp"))
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"a": 1}
    assert s.value("b") is None  # 저장 실패 롤백


def test_patched_sleep_negative_raises_value_error(monkeypatch):
    """워커 스레드의 patched_sleep도 표준 time.sleep처럼 음수에
    ValueError를 던지고, 0은 정상 반환한다."""
    import app_tk.workers as workers
    from core.backend import BackendCancelRequested

    results = {}

    class FakeAdapter:
        def run(self, args, mode=None, cancel_token=None):
            try:
                time.sleep(-0.1)
                results["negative"] = "no-raise"
            except ValueError:
                results["negative"] = "ValueError"
            time.sleep(0)
            results["zero"] = "ok"
            raise BackendCancelRequested("done")

    monkeypatch.setattr(workers, "GstAdapter", FakeAdapter)
    job_queue = queue.Queue()
    job_queue.put(("in.srt", "Korean", "out.srt", False, None, None))
    worker = workers.TranslationWorker(["key"], job_queue, {"task_mode": "translate"})
    finished = threading.Event()
    worker.finished_signal.connect(finished.set)
    worker.start()
    assert finished.wait(timeout=5)
    worker.join(timeout=5)
    assert results == {"negative": "ValueError", "zero": "ok"}
