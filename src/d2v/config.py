from __future__ import annotations

from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM プロバイダー選択: "openai" / "azure" / "anthropic" / "ollama"
    llm_provider: Literal["openai", "azure", "anthropic", "ollama"] = "openai"

    # OpenAI
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-4o"

    # Azure OpenAI Service（api-key ヘッダー方式の REST エンドポイント）
    azure_openai_api_key: SecretStr = SecretStr("")
    # モデルまで含んだ完全なエンドポイント URL
    # 例: https://api.ai-service.global.fujitsu.com/ai-foundation/chat-ai/gpt/gpt-5.1
    azure_openai_endpoint: str = ""

    # Anthropic
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = "claude-3-5-sonnet-20241022"

    # Ollama（ローカル LLM）
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:70b"

    # 生成トークン上限（v2d の抽出・diff の要約・検証の説明で使う）。
    # モデルの上限を超えるとエラーになるため、利用モデルに合わせて .env で調整可能。
    llm_max_tokens: int = 8192

    # エージェント設定
    max_retries: int = 5

    # 構成図 (d2v.diagram) の表記の規約 notation.yaml のパス。CLI の --notation や
    # Web API の notation が無いときに使う。d2v は色・形・線をコードに持たない。
    d2v_notation_path: str = ""

    # v2d（画像→トポロジ）: vision LLM へ渡す画像の最大辺ピクセル。
    # これを超える画像は縦横比を保って縮小する（トークン量と精度のバランス）。
    v2d_max_image_dim: int = 2048

    # Web GUI: 貼り付け YAML の最大バイト数（過大入力によるリソース枯渇を防ぐ）。
    webui_max_yaml_bytes: int = 1_000_000

    # Web GUI: 同時に実行できるジョブ数の上限（待機中＋実行中の合計）。
    webui_max_active_jobs: int = 4


settings = Settings()
