import os
from datetime import datetime
from app.core.config import settings

def get_daily_log_path():
    """Genera el path del log diario: log-DD-MM-YY.txt"""
    now = datetime.now()
    filename = f"log-{now.strftime('%d-%m-%y')}.txt"
    return os.path.join(settings.LOGS_DIR, filename)

def _clean_old_logs(max_files: int = 4):
    """Mantiene solo los últimos N archivos de log"""
    try:
        files = [os.path.join(settings.LOGS_DIR, f) for f in os.listdir(settings.LOGS_DIR) if f.endswith(".txt")]
        if len(files) <= max_files:
            return
        
        # Ordenar por fecha de modificación (más antiguos primero)
        files.sort(key=os.path.getmtime)
        
        files_to_delete = files[:-max_files]
        for f in files_to_delete:
            os.remove(f)
            print(f"DEBUG Cleanup: Log eliminado -> {os.path.basename(f)}")
    except Exception as e:
        print(f"Error limpiando logs: {e}")

def _clean_massive_reports():
    """Elimina reportes masivos antiguos de la carpeta archivos"""
    try:
        for f in os.listdir(settings.ARCHIVOS_DIR):
            if f.startswith("resultado_masivo_") and f.endswith(".xlsx"):
                path = os.path.join(settings.ARCHIVOS_DIR, f)
                os.remove(path)
                print(f"DEBUG Cleanup: Reporte eliminado -> {f}")
    except Exception as e:
        print(f"Error limpiando reportes: {e}")

def _clean_scraper_artifacts():
    """Limpia la carpeta de capturas y temporales del scraper"""
    try:
        scraper_dir = os.path.join(settings.ARCHIVOS_DIR, "scraper")
        if os.path.exists(scraper_dir):
            for f in os.listdir(scraper_dir):
                path = os.path.join(scraper_dir, f)
                if os.path.isfile(path):
                    os.remove(path)
            print("DEBUG Cleanup: Carpeta scraper limpia.")
    except Exception as e:
        print(f"Error limpiando scraper artifacts: {e}")

def _clean_debug_files():
    """Limpia la carpeta de diagnósticos HTML"""
    try:
        if os.path.exists(settings.DEBUG_DIR):
            for f in os.listdir(settings.DEBUG_DIR):
                path = os.path.join(settings.DEBUG_DIR, f)
                if os.path.isfile(path):
                    os.remove(path)
            print("DEBUG Cleanup: Carpeta debug limpia.")
    except Exception as e:
        print(f"Error limpiando archivos debug: {e}")

def log_event(message: str, separator: bool = False):
    """Escribe un mensaje en el log diario con timestamp y lo muestra en terminal"""
    path = get_daily_log_path()
    now = datetime.now()
    timestamp = now.strftime("%H:%M:%S")
    formatted_msg = f"[{timestamp}] {message}"
    
    # Imprimir en terminal
    print(formatted_msg)
    
    with open(path, "a", encoding="utf-8") as f:
        if separator:
            f.write("\n" + "="*60 + "\n")
        f.write(f"{formatted_msg}\n")

def log_process_start(process_name: str, details: str = ""):
    """Registra el inicio de un proceso y limpia archivos antiguos"""
    # Ejecutar limpiezas automáticas al iniciar procesos masivos o pesados
    if "MASIVA" in process_name.upper():
        print(f"--- Iniciando Limpieza Automática para {process_name} ---")
        _clean_massive_reports()
        _clean_scraper_artifacts()
        _clean_debug_files()
        _clean_old_logs(4)
        
    log_event(f"INICIO PROCESO: {process_name} - {details}", separator=True)

def log_process_end(process_name: str, summary: str = ""):
    """Registra el fin de un proceso"""
    log_event(f"FIN PROCESO: {process_name} - {summary}")
    log_event("="*60)
