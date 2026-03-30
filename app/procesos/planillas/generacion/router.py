from fastapi import APIRouter
from .models import PlanillaGenerationRequest, PlanillaGenerationResponse
from .service import process_planilla_generation, process_planilla_presencial

router = APIRouter()

@router.post("/generar", 
             response_model=PlanillaGenerationResponse,
             status_code=200,
             summary="Generar planilla estándar (Fase 1)",
             description="""
Inicia el flujo de generación de planilla de forma síncrona:
1. Autenticación en el portal.
2. Selección de periodo y tipo de planilla.
3. Validación de errores e intentos de corrección automática.
4. Generación final y retorno de radicado.
""")
async def generar_planilla(request: PlanillaGenerationRequest):
    result = await process_planilla_generation(request)
    return result

@router.post("/generar-presencial", 
             response_model=PlanillaGenerationResponse,
             status_code=200,
             summary="Generar planilla presencial con corrección avanzada",
             description="""
Variante del flujo de generación especializada en corregir errores complejos del portal MiPlanilla, 
asegurando la liquidación correcta antes de proceder al pago presencial.
""")
async def generar_planilla_presencial(request: PlanillaGenerationRequest):
    result = await process_planilla_presencial(request)
    return result


