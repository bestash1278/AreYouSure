"""설정 로드: .env 읽기, 기본값, 비밀값 비노출."""
from config import ROOT_DIR, load_settings


def test_load_settings_defaults_and_secrets(tmp_path, monkeypatch):
    for key in ("AI_PROVIDER", "GEMINI_API_KEY", "AI_MODEL", "GITHUB_TOKEN", "DATABASE_PATH", "PROMPT_VERSION", "LOG_LEVEL"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text("AI_PROVIDER=gemini\nGEMINI_API_KEY=FAKE_KEY_123\nAI_MODEL=gemini-3.5-flash\nGITHUB_TOKEN=FAKE_GH\n", encoding="utf-8")
    s = load_settings(env)
    assert s.ai_model == "gemini-3.5-flash" and s.gemini_api_key == "FAKE_KEY_123"
    assert s.database_path == ROOT_DIR / "data" / "app.db" and s.prompt_version == "v1.1" and s.log_level == "INFO"
    assert s.has_github_token and s.effective_max_files == 150
    assert "FAKE_KEY_123" not in repr(s) and "FAKE_GH" not in repr(s)


def test_no_token_reduces_file_limit(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    s = load_settings(tmp_path / "missing.env")
    assert not s.has_github_token and s.effective_max_files == 50


def test_thinking_level_setting(tmp_path, monkeypatch):
    monkeypatch.delenv("AI_THINKING_LEVEL", raising=False)
    env = tmp_path / ".env"
    env.write_text("AI_THINKING_LEVEL=default\n", encoding="utf-8")
    assert load_settings(env).thinking_level == ""
    assert load_settings(tmp_path / "none.env").thinking_level == "low"
