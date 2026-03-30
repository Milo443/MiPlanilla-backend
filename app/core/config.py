from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
import os

class Settings(BaseSettings):
    APP_NAME: str = "API Planillas Cis"
    APP_VERSION: str = "1.0.0"
    
    # MiPlanilla URLs
    MI_PLANILLA_BASE_URL: str = "https://independientes2.miplanilla.com"
    MI_PLANILLA_PUBLIC_URL: str = "https://independientes2.miplanilla.com/PublicoIndependientes/Publico/IndexIndependientes"
    
    # Auth (Default for testing, should be passed in request or .env)
    DEFAULT_USUARIO: str = "CC1114875706"
    DEFAULT_CLAVE: str = "Gane2025*"

    # Processing configuration
    DEFAULT_BATCH_SIZE: int = 100
    PHASE1_WAIT_TIME: int = 5
    RETRY_WAIT_TIME: int =  5
    ENABLE_RETRY_PHASE: bool = True
    POLLING_INTERVAL: int = 10

    # --- MASTER LIMITS (Configuración Maestra de Concurrencia) ---
    # Máximo de procesos técnicos simultáneos (HTTPX)
    MASTER_HTTPX_CONCURRENCY: int = 3
    
    # Máximo de instancias de Playwright/Scraper en paralelo
    MASTER_WEBSCRAPER_CONCURRENCY: int = 5
    
    # Máximo de reintentos simultáneos en la Fase 2
    MASTER_RETRY_CONCURRENCY: int = 2

    # Path configuration
    @property
    def BASE_DIR(self):
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    @property
    def ARCHIVOS_DIR(self):
        root_dir = os.path.dirname(self.BASE_DIR)
        path = os.path.join(root_dir, "archivos")
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=True)
        return path

    @property
    def LOGS_DIR(self):
        path = os.path.join(self.ARCHIVOS_DIR, "logs")
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=True)
        return path

    @property
    def DEBUG_DIR(self):
        path = os.path.join(self.ARCHIVOS_DIR, "debug")
        if not os.path.exists(path):
            os.makedirs(path, exist_ok=True)
        return path

    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()
