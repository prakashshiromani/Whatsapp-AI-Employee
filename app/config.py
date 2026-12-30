"""Centralized application settings loaded from .env (TRD §9 / §13)."""
import os
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _normalize_database_url(url: str) -> str:
    """Neon/libpq style DATABASE_URL ko asyncpg ke hisaab se theek karo.

    Neon ka copy-paste URL `sslmode=require&channel_binding=require`
    ke saath aata hai. asyncpg in dono naam ko nahi pehchanta
    (TypeError: connect() got an unexpected keyword argument
    'sslmode'), isliye migration aur app dono connection par hi
    ruk jaate hain. Yahan ek hi jagah normalization hai taaki
    Alembic (env.py) aur app engine (connection.py) dono ko hamesha
    chalne wala URL mile:

    - postgres:// ya postgresql:// -> postgresql+asyncpg://
    - sslmode=<mode> -> ssl=<mode> (agar ssl pehle se hai to wahi
      jeetega, sslmode gir jayega)
    - channel_binding gir jayega (asyncpg use nahi karta)
    - baaki sab (host, password, db naam, dusre params) waise ke
      waise; local localhost wala URL bilkul nahi badlega.
    """
    raw = (url or "").strip().strip('"').strip("'")
    if not raw:
        return raw
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    if scheme != "postgresql+asyncpg":
        return raw
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    ssl_seen = any(k.lower() == "ssl" for k, _ in pairs)
    out: list[tuple[str, str]] = []
    for key, value in pairs:
        lowered = key.lower()
        if lowered == "channel_binding":
            continue
        if lowered == "sslmode":
            if not ssl_seen:
                out.append(("ssl", value or "require"))
                ssl_seen = True
            continue
        out.append((key, value))
    return urlunsplit(
        (scheme, parts.netloc, parts.path, urlencode(out), parts.fragment)
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "dev"
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/whatsapp_ai"
    jwt_secret: str = ""
    wa_phone_number_id: str = ""
    # Audit-3 WA claim proof: owner apne business number se
    # code IS number par bhejta hai (platform number ka
    # display roop, sirf guide/message me dikhta hai).
    # Khaali ho to message "hamare diye hue number" bolega —
    # owner akele kar paye isliye production me set karo.
    wa_platform_display_number: str = ""
    wa_access_token: str = ""
    wa_app_secret: str = ""
    wa_verify_token: str = ""
    llm_provider: str = "gemini"
    llm_model_small: str = ""
    llm_model_large: str = ""
    llm_fallback_provider: str = "groq"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    embed_provider: str = "gemini"
    embed_model: str = ""
    embed_dim: int = 768
    voyage_api_key: str = ""
    stt_provider: str = "sarvam"
    tts_provider: str = "sarvam"
    sarvam_api_key: str = ""
    # M5 voice (brief m5-part1-pc-brief.md §6) — defaults verified 19 Dec 2026.
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_mode: str = "translit"
    sarvam_tts_model: str = "bulbul:v4-flash"
    # Female Hindi customer-support persona (docs.sarvam.ai Voices page,
    # verified 19 Dec 2026). User chose a female voice.
    tts_speaker: str = "aparna_hi_customer"
    tts_language: str = "hi-IN"
    edge_tts_voice: str = "hi-IN-SwaraNeural"
    whisper_model: str = "small"
    voice_reply_max_chars: int = 300
    stt_confidence_min: float = 0.5
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    vector_store: str = "qdrant"
    pinecone_api_key: str = ""
    pinecone_index: str = "kb-gemini-embedding-001-768"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "https://us.cloud.langfuse.com"
    tavily_api_key: str = ""
    template_dry_run: bool = True
    # M6 Step 6 (delivery queue): reminder + template + n8n.
    # Sab default band/surakshit hain — template naam aur webhook
    # URL env se aate hain, client/dashboard se kabhi nahi.
    reminder_lead_hours: int = 3
    delivery_sweep_enabled: bool = True
    delivery_sweep_seconds: int = 60
    wa_reminder_template_name: str = ""
    wa_reminder_template_lang: str = "hi"
    wa_generic_template_name: str = ""
    n8n_webhook_url: str = ""
    # M6 Step 6 part 2: Sheets/Calendar sync aur lead alert ke
    # alag n8n webhook (alag workflow, alag path). Khaali = band,
    # queue row hi nahi banti. URL sirf env se, dashboard se nahi.
    n8n_sync_webhook_url: str = ""
    n8n_lead_webhook_url: str = ""
    # IN-02 owner WhatsApp (faisla 25 Dec 2026): subah report aur
    # lead alert owner ko WhatsApp par. Number pehle business ke
    # owner_wa_id se, ye env sirf demo fallback hai. Template naam
    # khaali = window band hone par message queue me intezaar
    # karega (template banana Prakash ka alag faisla, pending).
    owner_whatsapp_number: str = ""
    wa_owner_template_name: str = ""
    wa_owner_template_lang: str = "hi"
    owner_report_hour: int = 9
    # Flows multi-service select (27 Dec): sab default band.
    # wa_flow_enabled on + wa_flow_id set ho tabhi service picker
    # par list ki jagah Flow jata hai; warna purani list/add-on
    # loop waisa hi. Mode draft = bina publish test (test number
    # par yahi chalega), published = publish ke baad live.
    # Per-business override Business.settings["flow_id"] se ho
    # sakta hai. Private key sirf future endpoint ke liye hai,
    # static Flow ko iski zaroorat nahi; chat me kabhi nahi.
    wa_flow_enabled: bool = False
    wa_flow_id: str = ""
    wa_flow_mode: str = "draft"
    wa_flow_private_key_pem: str = ""
    # M7 Step 7 Google connect: OAuth client ek baar ka hamara
    # setup hai (Google Cloud), admin sirf Allow dabata hai.
    # Client id/secret khaali = Settings me saaf "setup baki hai",
    # jhootha Connect vaada nahi. Redirect URI Google Cloud me
    # hu-bahu yahi dalegi. Encryption key khaali ho to refresh
    # token ki key JWT_SECRET se banti hai (ek secret kam
    # sambhalna pade; JWT secret badle to dobara connect hoga).
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = (
        "https://whatsapp-ai-employee.onrender.com/api/google/callback"
    )
    google_token_encryption_key: str = ""
    # Audit-fix (28 Dec): seed owner password sirf env se — code me
    # default credential kabhi nahi. Khaali = naya owner seed nahi
    # banega (maujooda owner par reseed bina iske chalega).
    seed_admin_password: str = ""
    # X-Forwarded-For bharosa: kitne proxy hop hamare hain.
    # -1 = auto (Render par 1, local par 0). 0 = XFF kabhi mat
    # mano (direct connection). Render ek hop jodta hai, isliye
    # asal client XFF ka aakhri entry hai — pehla entry client
    # khud bhej sakta hai (spoof), use kabhi mat lo.
    trusted_proxy_hops: int = -1
    # Webhook hifazat: body cap + HMAC-fail flood cap.
    webhook_max_body_bytes: int = 262144
    webhook_hmac_fail_limit_per_minute: int = 60
    # Pending offer/order/context ki umar seema (ghante). Isse
    # purana pending "haan" par resume nahi hoga.
    pending_state_ttl_hours: float = 24.0
    n8n_webhook_secret: str = ""

    @field_validator("database_url", mode="before")
    @classmethod
    def _db_url_asyncpg_ready(cls, value: object) -> object:
        if isinstance(value, str):
            return _normalize_database_url(value)
        return value

    @field_validator("trusted_proxy_hops", mode="before")
    @classmethod
    def _trusted_hops_safe(cls, value: object) -> object:
        try:
            hops = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            hops = -1
        if hops < 0:
            # Auto: Render proxy ke peeche 1 hop, warna 0.
            return 1 if os.environ.get("RENDER") else 0
        return min(hops, 5)

    @field_validator("wa_flow_mode", mode="before")
    @classmethod
    def _flow_mode_safe(cls, value: object) -> object:
        # Galat mode par draft hi chalega — published galti se
        # kabhi nahi lagega jab Flow publish hi na hua ho.
        text = str(value or "draft").strip().lower()
        return text if text in ("draft", "published") else "draft"

    @model_validator(mode="after")
    def _jwt_secret_strong_in_prod(self) -> "Settings":
        # Production me kamzor/khaali JWT_SECRET par app start hi nahi
        # hoga (fail-fast). Khaali secret se forged token nahi banta
        # (PyJWT khaali key reject karta hai) — asal khatra har login par
        # 500 ka hai; wo deploy par hi pakda jaye, customer ke saamne
        # nahi. Local dev/test par ye rok nahi hai (wahan .env ka
        # secret chhota ho sakta hai; test apna secret set karte hain).
        prod = (self.app_env or "").strip().lower() in (
            "production",
            "prod",
            "staging",
        ) or bool(os.environ.get("RENDER"))
        if prod and len(self.jwt_secret or "") < 32:
            raise ValueError(
                "JWT_SECRET kam se kam 32 characters ka hona chahiye"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
