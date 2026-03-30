from pydantic import BaseModel, Field
from typing import List, Optional, Any, Dict

class BulkProcessResultRow(BaseModel):
    usuario: str = Field(..., description="Cédula o identificación del cotizante", examples=["CC31986508"])
    nombre: Optional[str] = Field(None, description="Nombre completo del cotizante", examples=["JUAN PEREZ"])
    status_p1: str = Field("Pendiente", description="Estado de la Fase 1 (Generación)", examples=["Completado", "Error"])
    pdf_p1_base64: Optional[str] = Field(None, description="PDF de generación en base64")
    filename_p1: Optional[str] = Field(None, description="Nombre del archivo PDF de Fase 1", examples=["p1_CC...pdf"])
    error_p1: Optional[str] = Field(None, description="Mensaje de error si P1 falló", examples=["No se encontró planilla"])
    numero_planilla_p1: Optional[str] = Field(None, description="Número de planilla generado en P1", examples=["8371003758"])
    valor_pagar_p1: Optional[str] = Field(None, description="Total liquidado a pagar en P1", examples=["285000"])
    status_p2: str = Field("Pendiente", description="Estado de la Fase 2 (Descarga/Recuperación)", examples=["Completado", "Error"])
    pdf_p2_base64: Optional[str] = Field(None, description="PDF de descarga en base64")
    filename_p2: Optional[str] = Field(None, description="Nombre del archivo PDF de Fase 2", examples=["p2_CC...pdf"])
    error_p2: Optional[str] = Field(None, description="Mensaje de error si P2 falló")
    extra_data: Dict[str, Any] = Field({}, description="Metadatos adicionales tomados del archivo original")

class BulkProcessResponse(BaseModel):
    total_registros: int = Field(..., description="Cantidad total de registros enviados en el lote", examples=[100])
    procesados_exitosos: int = Field(..., description="Cantidad de registros exitosos (P1 o P2)", examples=[95])
    procesados_fallidos: int = Field(..., description="Cantidad de registros con error", examples=[5])
    resultados: List[BulkProcessResultRow] = Field(..., description="Lista detallada de resultados por cotizante")
    reporte_resultado_url: Optional[str] = Field(None, description="URL para descargar el consolidado Excel de la operación masiva", examples=["/archivos/resultado_masivo_123.xlsx"])

