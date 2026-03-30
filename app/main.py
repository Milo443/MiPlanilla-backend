from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import os
from app.core.config import settings
from app.core.websocket_manager import manager
from fastapi import WebSocket, WebSocketDisconnect
from app.procesos.planillas.generacion.router import router as generacion_router
from app.procesos.planillas.descarga.router import router as descarga_router
from app.procesos.planillas.masivo.router import router as masivo_router
from app.procesos.planillas.scraper.router import router as scraper_router

# Metadatos para Redoc: Define la organización y descripciones de las secciones
tags_metadata = [
    {
        "name": "Generación",
        "description": "📦 **Operaciones de generación de planillas**. Incluye la lógica de autenticación y creación de formularios I o E en MiPlanilla.",
    },
    {
        "name": "Procesamiento Masivo",
        "description": "⚡ **Gestión de lotes a gran escala**. Permite procesar archivos CSV con cientos de registros utilizando concurrencia optimizada y WebSockets para seguimiento en tiempo real.",
    },
    {
        "name": "Descarga",
        "description": "📥 **Recuperación de archivos**. Endpoints para obtener PDFs generados y datos de la última planilla pagada.",
    },
    {
        "name": "Scraper Fase 2",
        "description": "🛠️ **Lógica de Rescate (Autosanación)**. Rutas que disparan el motor de Playwright para corregir y procesar planillas que fallaron en la Fase 1 (API).",
    },
]

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="""
## 🚀 API Planillas Cis: Sistema Automatizado de Gestión de Planillas

Este servicio proporciona una interfaz unificada para interactuar con el portal **MiPlanilla**, permitiendo la generación masiva, corrección y descarga de planillas de seguridad social.

### 🏛️ Arquitectura de Funcionamiento
El sistema opera bajo un modelo de **doble fase de ejecución**:

1.  **Fase 1 (HTTPX)**: Comunicación directa con la API del portal para operaciones estándar de alta velocidad.
2.  **Fase 2 (Playwright/Scraper)**: Motor de autosanación que emula la interacción humana con un navegador *headless* para resolver conflictos de portal que la API estándar no puede cubrir.

### 📡 Comunicación en Tiempo Real
Para procesos masivos, se utiliza un canal de **WebSockets** (`/ws/{client_id}`) para notificar el progreso granular de cada lote al frontend.
""",
    openapi_tags=tags_metadata,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers con sus etiquetas ya definidas en tags_metadata
app.include_router(generacion_router, prefix="/api/planillas", tags=["Generación"])
app.include_router(descarga_router, prefix="/api/planillas", tags=["Descarga"])
app.include_router(masivo_router, prefix="/api/planillas", tags=["Procesamiento Masivo"])
app.include_router(scraper_router, prefix="/api", tags=["Scraper Fase 2"])


# Static Files
app.mount("/archivos", StaticFiles(directory=settings.ARCHIVOS_DIR), name="archivos")

# WebSocket Endpoint
@app.websocket("/ws/{client_id}")
async def websocket_endpoint(websocket: WebSocket, client_id: str):
    await manager.connect(client_id, websocket)
    try:
        while True:
            # Keep connection alive
            data = await websocket.receive_text()
            # Handle incoming messages if needed
    except WebSocketDisconnect:
        manager.disconnect(client_id)

@app.get("/")
async def root():
    return {"message": f"Welcome to {settings.APP_NAME}", "version": settings.APP_VERSION}
