import httpx
import re
import base64
import os
from datetime import datetime
from fastapi import HTTPException
from ..shared.session_helper import MiPlanillaSession
from .models import LoginRequest

MONTHS_ES = {
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
    5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
    9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
}

def get_month_abbr(month_num):
    abbrs = {
        1: "ene", 2: "feb", 3: "mar", 4: "abr",
        5: "may", 6: "jun", 7: "jul", 8: "ago",
        9: "sep", 10: "oct", 11: "nov", 12: "dic"
    }
    return abbrs.get(month_num, "mes")

from app.core.config import settings

# Create absolute path for archivos (handled by settings.ARCHIVOS_DIR)

async def process_download_last_paid(request: LoginRequest, save_file: bool = True):
    session = MiPlanillaSession(usuario=request.usuario, clave=request.clave)
    try:
        await session.login()
        
        # 1. Access PlanillasPagadas to get kaj key
        resp = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/PlanillasPagadas")
        if resp.status_code != 200:
            raise HTTPException(status_code=500, detail="Error accediendo a PlanillasPagadas")
        
        kaj_match = re.search(r'id="kaj" value="([^"]+)"', resp.text)
        if not kaj_match:
            raise HTTPException(status_code=500, detail="No se pudo encontrar el token kaj")
        
        kaj_key = kaj_match.group(1)
        
        # 2. Get List of Paid Planillas
        list_url = f"{session.base_url}/PrivadoIndependientes/PlanillaAPI/__J29sxhT6W1OrSC"
        headers = {
            "Content-Type": "application/json",
            "x-requested-with": "XMLHttpRequest",
            "x-key-ajax": kaj_key,
            "Referer": f"{session.base_url}/PrivadoIndependientes/Planilla/PlanillasPagadas"
        }
        resp_list = await session.client.post(list_url, json={"bloque": 1}, headers=headers)
        
        if resp_list.status_code != 200:
            raise HTTPException(status_code=500, detail="Error obteniendo lista de planillas pagadas")
        
        data = resp_list.json()
        if not data.get("Datos") or not data["Datos"].get("Datos"):
            raise HTTPException(status_code=404, detail="No se encontraron planillas pagadas")
        
        ultima = data["Datos"]["Datos"][0]
        last_id = ultima["IdPlanilla"]
        last_rad = ultima["NumeroRadicado"]
        fecha_json = ultima["FechaPlanilla"] 
        
        # 3. Calculate Ticks
        ms_match = re.search(r'\d+', fecha_json)
        if not ms_match:
            raise HTTPException(status_code=500, detail="Error procesando la fecha de la planilla")
        
        ms = int(ms_match.group(0))
        ticks = (ms - (5 * 3600 * 1000)) * 10000 + 621355968000000000
        
        # 4. Download PDF
        pdf_url = f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPDFPlanillaPaga"
        pdf_params = {
            "planillaId": last_id,
            "fechaPlanilla": str(ticks),
            "numeroRadicado": last_rad,
            "origen": "PlanillasPagadas"
        }
        resp_pdf = await session.client.get(pdf_url, params=pdf_params)
        if resp_pdf.status_code != 200:
            raise HTTPException(status_code=500, detail="Error generando el PDF de la planilla")
        
        pdf_base64 = base64.b64encode(resp_pdf.content).decode('utf-8')
        
        # Calculate filename: {usuario}-{Mes}-{Año}.pdf
        try:
            # Re-use the ms obtained earlier (already adjusted for UTC-5 if needed)
            # Actually, standard datetime.fromtimestamp uses local time or UTC. 
            # Given we are in Colombia context, let's use the ms value directly.
            dt = datetime.fromtimestamp(ms / 1000)
            month_name = get_month_abbr(dt.month)
            year = dt.year
            usuario = session.usuario
            filename = f"{usuario}-{month_name}-{year}.pdf"
        except Exception as e:
            print(f"Error calculating filename: {e}")
            filename = f"{request.usuario or 'planilla'}-{last_rad}.pdf"

        file_path = os.path.join(settings.ARCHIVOS_DIR, filename)
        if save_file:
            with open(file_path, "wb") as f:
                f.write(resp_pdf.content)
            
        return {
            "id_planilla": str(last_id),
            "numero_radicado": str(last_rad),
            "pdf_base64": pdf_base64,
            "filename": filename
        }

    finally:
        await session.close()
