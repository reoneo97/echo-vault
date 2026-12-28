from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # LLM
    openrouter_api_key: str = ""
    openrouter_model: str = "qwen/qwen3-32b"
    system_prompt: str = "You are a helpful assistant."

    # Generation hyperparameters
    temperature: float = 0.7
    top_p: float = 0.9
    max_tokens: int = 4096  # cards now carry explanation + per-option rationales + source excerpt

    # Card store — path to the vault's EchoVault/ directory
    # Set ECHOVAULT_STORE_PATH in .env to e.g. /path/to/vault/EchoVault
    echovault_store_path: str = ""

    # Vault root — the server's read-only Syncthing copy of the notes (knowledge/, attachments/).
    # Generation jobs scan and read notes here; nothing in it is ever written.
    echovault_vault_path: str = ""
    # Folders under the vault root that become cards, and folders to skip inside them
    echovault_scope: list[str] = ["knowledge"]
    echovault_exclude_paths: list[str] = []
    # Where the backend keeps its own files (request/feedback logs, job history).
    # Empty = backend/logs next to the code.
    echovault_data_dir: str = ""

    # Generation jobs
    job_concurrency: int = 3          # notes processed in parallel inside one job
    job_default_max_cards: int = 5    # per note, when the caller doesn't say
    job_sync_wait_seconds: int = 120  # how long a job waits for a note to arrive via Syncthing

    # Reo's local time zone: the review day (4am rollover) and the automatic-generation hour use it
    user_timezone: str = "Asia/Singapore"
    # Automatic generation (app/schedule.py): every N days at this local hour; 0 days = off
    auto_generate_every_days: int = 3
    auto_generate_hour: int = 3
    auto_generate_limit: int = 20           # notes per run
    auto_generate_max_cards: int = 5        # cards per note
    auto_generate_min_idle_minutes: int = 60  # skip notes edited in the last hour

    # Registry alias of echovault-flashcard-generator that live generation uses (falls back to the
    # newest version if the alias doesn't exist). Registering a version changes nothing until the alias moves.
    generator_prompt_alias: str = "production"

    # Agent pipeline
    critic_model: str = "deepseek/deepseek-v4-flash"
    # OpenRouter provider fallbacks — tried in order when primary fails
    generator_fallback_models: list[str] = ["qwen/qwen3-32b:nitro", "qwen/qwen3-32b:floor"]
    critic_fallback_models: list[str] = ["deepseek/deepseek-v4-flash:nitro"]
    # Blind comparisons: picks the better card set per note (same model as evals/judge.py)
    judge_model: str = "deepseek/deepseek-v4.1-flash-1017"
    # coverage.drop_near_verbatim: word-overlap (Jaccard) above which a new card counts as a copy; 0 = off
    dedup_word_threshold: float = 0.6
    # Chat recaps (recap.py): entries are routed to the closest vault notes by embedding similarity
    recap_embedding_model: str = "openai/text-embedding-3-small"
    recap_route_threshold: float = 0.55  # checked on the first recap: correct notes score 0.55-0.70, noise below
    recap_route_top_k: int = 2
    # Distractor agent (agents/distractors.py): writes MCQ wrong options between generator and critic
    paper_insight: bool = True             # a key-insight card for every `type: paper` note (agents/insight.py)
    paper_insight_model: str = ""           # empty = the live generator model
    distractor_agent: bool = True
    distractor_model: str = ""              # empty = the live generator model
    distractor_max_answer_words: int = 40   # standard cards with longer answers aren't offered for conversion
    distractor_max_length_ratio: float = 1.25  # drop a set whose correct option is this much longer than every distractor
    # Guessability eval (guessability.py). Blind/options-only solver: a small model standing in for a
    # half-informed learner (a strong model knows the ML anyway; checked on the labelled set 2026-12-19).
    # The with-source ambiguity check needs a careful reader, so it uses a strong model.
    guess_model: str = "liquid/lfm-3-1.7b"
    ambiguity_model: str = "deepseek/deepseek-v4-flash"
    # How much of the note the critic reads (it used to be 3000 chars, which hid later sections)
    critic_source_chars: int = 24000
    # Per-request cap so a stalled provider raises and the fallback list gets a turn
    llm_timeout_seconds: float = 120.0
    # qwen3 thinking + Tenstorrent routing made tool-call generation ~20x slower
    generator_reasoning: bool = False
    openrouter_ignore_providers: list[str] = ["Tenstorrent"]
    # Route to the cheapest provider that serves the model (OpenRouter falls through to the next
    # cheapest on errors). Prices for one model vary ~3x across providers.
    openrouter_provider_sort: str = "price"
    # Skip 4-bit hosts (fp4/int4): cheaper, but quantization that low costs card quality.
    openrouter_quantizations: list[str] = ["fp8", "fp16", "bf16", "fp32", "unknown"]

    # Observability
    mlflow_tracking_uri: str = "https://mlflow.reoneo.dev"  # homelab MLflow — the only tracking server
    mlflow_experiment_name: str = "echovault"
    environment: str = "development"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()