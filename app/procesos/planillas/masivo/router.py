from fastapi import APIRouter, UploadFile, File, Form
from typing import Optional
from .service import process_bulk_csv
from .models import BulkProcessResponse
from app.core.config import settings

router = APIRouter()

@router.post("/procesar-masivo", 
             response_model=BulkProcessResponse,
             summary="Procesamiento masivo integral (P1 + P2)",
             description="""
Sube un archivo Excel/CSV y procesa cada registro en dos fases:
1. **Generación (P1)**: Crea la planilla en el portal.
2. **Descarga (P2)**: Recupera el PDF una vez pagado o generado.
Utiliza WebSockets para notificar el progreso si se provee un `client_id`.
""")
async def procesar_masivo(
    file: UploadFile = File(..., description="Archivo XLSX o CSV con los datos de los cotizantes"),
    do_p1: bool = Form(True, description="Indica si se debe ejecutar la Fase 1 (Generación)"),
    do_p2: bool = Form(True, description="Indica si se debe ejecutar la Fase 2 (Descarga)"),
    batch_size: int = Form(settings.DEFAULT_BATCH_SIZE, description="Tamaño del lote para procesamiento concurrente"),
    client_id: Optional[str] = Form(None, description="ID único del cliente para notificaciones vía WebSocket")
):
    result = await process_bulk_csv(file, do_p1, do_p2, batch_size, client_id)
    return result

@router.post("/procesar-masivo-generacion", 
             response_model=BulkProcessResponse,
             summary="Procesamiento masivo: Solo Generación (P1)",
             description="Sube un archivo y ejecuta únicamente la fase de creación de planillas.")
async def procesar_masivo_generacion(
    file: UploadFile = File(...),
    batch_size: int = Form(settings.DEFAULT_BATCH_SIZE),
    client_id: Optional[str] = Form(None)
):
    return await process_bulk_csv(file, True, False, batch_size, client_id)

@router.post("/procesar-masivo-descarga", 
             response_model=BulkProcessResponse,
             summary="Procesamiento masivo: Solo Descarga (P2)",
             description="Sube un archivo y ejecuta únicamente la fase de recuperación de PDFs.")
async def procesar_masivo_descarga(
    file: UploadFile = File(...),
    batch_size: int = Form(settings.DEFAULT_BATCH_SIZE),
    client_id: Optional[str] = Form(None)
):
    return await process_bulk_csv(file, False, True, batch_size, client_id)

