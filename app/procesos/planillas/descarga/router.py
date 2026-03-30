from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
import os
from .models import LoginRequest, DownloadResponse
from .service import process_download_last_paid
from app.core.config import settings

router = APIRouter()

@router.post("/descargar-ultima", 
             response_model=DownloadResponse,
             summary="Descargar última planilla pagada",
             description="Obtiene los datos de la última planilla pagada y su base64. El archivo PDF se guarda en la carpeta 'archivos'.")
async def descargar_ultima_pago(request: LoginRequest):
    result = await process_download_last_paid(request)
    return result

@router.get("/descargar-archivo/{filename}", 
            summary="Descargar archivo PDF",
            description="Permite descargar un archivo PDF previamente generado buscando por su nombre de archivo.")
async def descargar_archivo(filename: str):
    file_path = os.path.join(settings.ARCHIVOS_DIR, filename)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    return FileResponse(path=file_path, filename=filename, media_type='application/pdf')
