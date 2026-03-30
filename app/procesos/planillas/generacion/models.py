from pydantic import BaseModel, Field
from typing import Optional

class LoginRequest(BaseModel):
    usuario: Optional[str] = Field(None, description="Identificación del aportante en MiPlanilla", examples=["CC1114875706"])
    clave: Optional[str] = Field(None, description="Contraseña de acceso al portal", examples=["Gane2025*"])

class PlanillaGenerationRequest(LoginRequest):
    periodo: str = Field("2026-03-01", description="Periodo de cotización en formato YYYY-MM-DD (debe ser el primer día del mes)", examples=["2026-03-01"])
    tipo_planilla: str = Field("I", description="Código del tipo de planilla a generar (I = Independiente, E = Empleado)", examples=["I"])

class PlanillaGenerationResponse(BaseModel):
    id_planilla: str = Field(..., description="UUID único asignado por MiPlanilla para la transacción", examples=["0e01fbdb-98ef-45c3-97e3-e6934af98795"])
    numero_radicado: str = Field(..., description="Número de radicado final generado (P1 o P2)", examples=["8371003758"])
    fecha_planilla: str = Field(..., description="Fecha y hora técnica de la planilla", examples=["03/30/2026 12:34:08"])
    html_content: str = Field(..., description="Fragmento HTML del resumen de la planilla (paga aquí)")
    pdf_base64: Optional[str] = Field(None, description="Contenido del archivo PDF codificado en base64 para previsualización inmediata")
    filename: Optional[str] = Field(None, description="Nombre del archivo guardado localmente", examples=["planilla_CC1114875706_8371003758.pdf"])

