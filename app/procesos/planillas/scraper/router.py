"""
Endpoints de Fase 2: Reprocesamiento de planillas fallidas con scraper headless.
"""
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from app.procesos.planillas.scraper.service import (
    reprocesar_con_scraper,
    reprocesar_lote_scraper,
    reprocesar_lote_desde_excel,
    ScraperResult,
)

router = APIRouter(prefix="/scraper", tags=["Scraper Fase 2"])

# ── Modelos ────────────────────────────────────────────────────────────────────

class ReprocesarRequest(BaseModel):
    usuario: str = Field(..., description="ID del usuario a rescatar", examples=["CC31986508"])
    clave: str = Field(..., description="Clave de acceso")
    headless: bool = Field(True, description="Si es True, oculta la ventana del navegador")

class ReprocesarLoteRequest(BaseModel):
    registros: list[dict] = Field(..., description="Lista de diccionarios {usuario, clave}", examples=[[{"usuario": "CC123", "clave": "abc"}]])
    max_concurrencia: int = Field(3, description="Máximo de navegadores simultáneos", examples=[3])
    headless: bool = Field(True, description="Ejecución en segundo plano")

# ── Endpoints ──────────────────────────────────────────────────────────────────

@router.post("/reprocesar", 
             summary="Rescate individual (Scraper)",
             description="""
Ejecuta la Fase 2 (Autosanación) para un solo usuario. 
Emula la navegación humana para corregir problemas que bloquean la generación estándar.
""")
async def reprocesar_usuario(req: ReprocesarRequest):
    resultado = await reprocesar_con_scraper(
        usuario=req.usuario,
        clave=req.clave,
        headless=req.headless,
    )
    return {
        "success": resultado.success,
        "usuario": resultado.usuario,
        "planilla_id": resultado.planilla_id,
        "radicado": resultado.radicado,
        "fecha": resultado.fecha,
        "total_pagar": resultado.total_pagar,
        "error": resultado.error,
        "duracion_seg": resultado.duracion_seg,
    }

@router.post("/reprocesar-lote", 
             summary="Rescate por lote JSON (Scraper)",
             description="Recibe una lista JSON y procesa múltiples rescates concurrentemente.")
async def reprocesar_lote(req: ReprocesarLoteRequest):
    resultados = await reprocesar_lote_scraper(
        registros=req.registros,
        max_concurrencia=req.max_concurrencia,
        headless=req.headless,
    )
    exitosos = [r for r in resultados if r.success]
    fallidos  = [r for r in resultados if not r.success]

    return {
        "total": len(resultados),
        "exitosos": len(exitosos),
        "fallidos": len(fallidos),
        "resultados": [
            {
                "usuario":      r.usuario,
                "success":      r.success,
                "planilla_id":  r.planilla_id,
                "radicado":     r.radicado,
                "fecha":        r.fecha,
                "total_pagar":  r.total_pagar,
                "error":        r.error,
                "duracion_seg": r.duracion_seg,
            }
            for r in resultados
        ],
    }

@router.post(
    "/reprocesar-lote-excel",
    summary="Rescate masivo vía Excel/CSV (Scraper)",
    description="""
Sube un archivo con fallidos y genera un reporte Excel consolidado.
Es ideal para limpiezas de errores después de un proceso masivo habitual.
"""
)
async def reprocesar_lote_excel(
    file: UploadFile = File(..., description="Archivo XLSX o CSV con columnas USUARIO y CLAVE"),
    max_concurrencia: int = Form(3, description="Máximo de sesiones concurrentes (recomendado <= 3)"),
    headless: bool = Form(True, description="Ejecutar en modo invisible"),
):
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")


    try:
        resultado = await reprocesar_lote_desde_excel(
            file_content=content,
            filename=file.filename,
            max_concurrencia=max_concurrencia,
            headless=headless,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return resultado
