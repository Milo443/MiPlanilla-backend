from pydantic import BaseModel, Field
from typing import Optional

class LoginRequest(BaseModel):
    usuario: Optional[str] = Field(None, description="Identificación del aportante en MiPlanilla", examples=["CC1114875706"])
    clave: Optional[str] = Field(None, description="Contraseña de acceso al portal", examples=["Gane2025*"])

class DownloadResponse(BaseModel):
    id_planilla: str = Field(..., description="UUID único de la planilla recuperada", examples=["bcebd136-08d1-4b70-9359-a3a26f9af2e3"])
    numero_radicado: str = Field(..., description="Número de radicado asociado a la última planilla pagada", examples=["8312345678"])
    pdf_base64: str = Field(..., description="Contenido binario del PDF codificado en base64")
    filename: str = Field(..., description="Nombre sugerido para el archivo descargado", examples=["descarga_CC1114875706_8312345678.pdf"])

