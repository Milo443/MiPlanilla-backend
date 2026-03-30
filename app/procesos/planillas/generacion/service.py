import httpx
import re
import base64
import os
import io
import asyncio
import urllib.parse
from datetime import datetime
import html as html_lib
from xhtml2pdf import pisa
from fastapi import HTTPException
from app.core.config import settings
from app.core.logger import log_event
from ..shared.session_helper import MiPlanillaSession
from ..shared.templates import get_planilla_html_template
from .models import PlanillaGenerationRequest

# Semáforo global crítico: Limitamos a 3 generadores simultáneos de peso 
# (el batch puede ser 100, pero solo 3 pegan al portal comercial a la vez)
generation_semaphore = asyncio.Semaphore(3)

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



async def auditar_accion(session: MiPlanillaSession, descripcion: str, accion_id: int, objeto_id: int):
    """
    Replica la llamada de auditoría del portal para mantener la sesión activa y realista.
    """
    try:
        await session.client.post(
            f"{session.base_url}/PrivadoIndependientes/Auditoria/AuditarAccion",
            data={
                "prmAccion": str(accion_id),
                "prmAuditoria": "1",
                "prmDescripcion": descripcion,
                "prmObjeto": str(objeto_id)
            },
            headers={"x-requested-with": "XMLHttpRequest"}
        )
    except:
        pass

async def handle_planilla_errors(session: MiPlanillaSession, html_content: str, target_url: str):
    """
    Detecta y maneja errores de validación (LogErrores) o conflictos de duplicados.
    Retorna (action_performed, planilla_id, fecha_raw)
    """
    is_error = "LogErrores" in target_url or "LogErrores" in html_content
    
    # 1. Extraer identificadores siempre que sea posible
    planilla_id = None
    fecha_raw = None
    
    id_m = re.search(r'planillaId=([^&"\']+)', target_url) or re.search(r'planillaId=([^&"\'\\]+)', html_content)
    date_m = re.search(r'fechaPlanilla=([^&"\']+)', target_url) or re.search(r'fechaPlanilla=([^&"\'\\]+)', html_content)
    
    if id_m: planilla_id = id_m.group(1)
    if date_m: fecha_raw = urllib.parse.unquote(date_m.group(1))
    
    if not is_error and not ("Sugerencia" in html_content or "Advertencia" in html_content):
        return False, planilla_id, fecha_raw
        
    log_event(f"DEBUG ErrorHandler: Detectados errores o advertencias para planilla {planilla_id} en el portal.")
    
    # 2. Verificar conflictos de duplicados ("se encuentra en la planilla X")
    conflict_m = re.search(r'se encuentra en la planilla (\d+)', html_content)
    if conflict_m:
        conflict_rad = conflict_m.group(1)
        log_event(f"WARNING ErrorHandler: Conflicto detectado con planilla {conflict_rad}. Se omite borrado (deshabilitado).")
        return False, planilla_id, fecha_raw

    # 3. Manejar Omitir Sugerencias (NUEVO)
    # Algunas planillas no fallan pero tienen advertencias de RUAF que bloquean
    # El portal usa 'OmitirSugerencia' (singular) o 'OmitirSugerencias' (plural)
    omit_match = re.search(r'href="([^"]*OmitirSugerencia[^"]*)"', html_content, re.I) or \
                 re.search(r'href="([^"]*ConfirmarSugerencia[^"]*)"', html_content, re.I) or \
                 re.search(r'href="([^"]*Continuar[^"]*)"', html_content, re.I)
    
    if omit_match:
        import html as html_lib_local
        omit_url = html_lib_local.unescape(omit_match.group(1))
        full_omit_url = f"{session.base_url}{omit_url}" if omit_url.startswith("/") else omit_url
        log_event(f"DEBUG ErrorHandler: Omitiendo sugerencias/advertencias del portal: {full_omit_url}")
        await session.client.get(full_omit_url)
        return True, planilla_id, fecha_raw
            
    # 4. Ejecutar Corrección Automática si existe el botón
    import html as html_lib_local
    corr_match = re.search(r'href="([^"]*CorrecionAutomatica[^"]*)"', html_content)
    if corr_match:
        corr_url = html_lib_local.unescape(corr_match.group(1))
        full_corr_url = f"{session.base_url}{corr_url}" if corr_url.startswith("/") else corr_url
        log_event(f"DEBUG ErrorHandler: Ejecutando Corrección Automática: {full_corr_url}")
        await session.client.get(full_corr_url)
        return True, planilla_id, fecha_raw
    elif planilla_id and fecha_raw:
        # Fallback manual si no hallamos el link pero tenemos los datos
        log_event(f"DEBUG ErrorHandler: Intentando Corrección Automática manual para {planilla_id}")
        await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/CorrecionAutomatica", 
                                 params={"idPlanilla": planilla_id, "fechaPlanilla": fecha_raw})
        return True, planilla_id, fecha_raw
        
    return False, planilla_id, fecha_raw

async def buscar_planilla_tecnica(session: MiPlanillaSession, target_radicado: str, target_cc: str = None):
    """
    Busca una planilla por radicado (o sufijo) o por Cédula (CC) en el grid 
    y devuelve su ID y Fecha técnica. Revisa hasta 2 páginas.
    """
    # 1. Asegurar navegación a AdministrarPlanillas para refrescar el grid
    await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/AdministrarPlanillas")
    
    # 2. Intentos de búsqueda (Radicado -> Cédula -> Escaneo Visual)
    search_criteria = []
    if target_radicado:
        suffix = target_radicado[-8:] if len(target_radicado) >= 8 else target_radicado
        search_criteria.append(("numplanilla", suffix))
    
    if target_cc:
        # Intentar con el valor original (ej. CC111111)
        search_criteria.append(("numeroidentificacion", target_cc))
        # Intentar con el valor numérico puro (ej. 111111)
        cc_puro = re.sub(r'\D', '', target_cc)
        if cc_puro and cc_puro != target_cc:
            search_criteria.append(("numeroidentificacion", cc_puro))

    for attempt in range(2):
        for param, value in search_criteria:
            log_event(f"DEBUG: Buscando técnicamente por {param}={value} (intento {attempt+1})")
            
            # Probar en Página 1 y Página 2
            for page in ["1", "2"]:
                resp_search = await session.client.post(
                    f"{session.base_url}/PrivadoIndependientes/Planilla/paginarPlanillasPendientesPago", 
                    data={"Parametro": param, "Valor": value, "Pagina": page}, 
                    headers={"x-requested-with": "XMLHttpRequest"}
                )
                html_search = resp_search.text
                
                # Extraer data-id y data-date (el data-date es vital para el borrado)
                rows = html_search.split('<tr')
                for row in rows:
                    if value in row or (target_radicado and target_radicado[-6:] in row):
                        id_m = re.search(r'data-id="([^"]+)"', row)
                        date_m = re.search(r'data-date="([^"]+)"', row)
                        if not date_m:
                            date_m = re.search(r'fechaPlanilla=([^&"\']+)', row)
                        
                        if id_m and date_m:
                            raw_date = urllib.parse.unquote(date_m.group(1)).split('.')[0]
                            fecha_norm = raw_date
                            try:
                                if '/' in raw_date:
                                    parts = raw_date.split(' ')[0].split('/')
                                    time_part = raw_date.split(' ')[1] if ' ' in raw_date else "00:00:00"
                                    if len(parts[0]) == 4: # YYYY/MM/DD
                                        fecha_norm = f"{parts[1]}/{parts[2]}/{parts[0]} {time_part}"
                            except: pass
                            
                            log_event(f"DEBUG: Localizado técnicamente obstacle {value} -> ID={id_m.group(1)} en pág {page}")
                            return id_m.group(1), fecha_norm

        if attempt == 0:
            log_event(f"DEBUG: No hallado todavía, esperando 5s para reintento final con escaneo total...")
            await asyncio.sleep(5)
            # Fallback final: Escanear página 1 sin filtros
            search_criteria.append(("", "")) 
            
    return None, None

from app.core.config import settings

# Create absolute path for archivos (handled by settings.ARCHIVOS_DIR)

async def process_planilla_generation(request: PlanillaGenerationRequest, save_file: bool = True):
    session = MiPlanillaSession(usuario=request.usuario, clave=request.clave)
    try:
        await session.login()
        
        # --- NUEVO: Movemos el Semáforo al inicio para proteger también los GET iniciales ---
        async with generation_semaphore:
            log_event(f"DEBUG: [{request.usuario}] Entrando a Semáforo de Generación...")

            # --- ALINEACIÓN POSTMAN (plaplia): Secuencia de inicio ---
            await session.client.get(f"{session.base_url}/PrivadoIndependientes/Principal")
            await session.client.get(f"{session.base_url}/PrivadoIndependientes/ActualizacionDatos/ActualizacionDatos")
            await auditar_accion(session, "Menu/Planillas - Generar planilla", 44, 5)

            # 1. Access GenerarPlanilla to get Cotizantes data and CSRF
            resp = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla")
            if resp.status_code != 200:
                log_event(f"ERROR: No se pudo acceder a GenerarPlanilla para {request.usuario} (Status: {resp.status_code})")
                raise HTTPException(status_code=500, detail="Error accediendo a GenerarPlanilla")
            
            # Refined extraction logic
            cot_val_match = re.search(r'id="Cotizantes".*?value=(?:"([^"]*)"|\'([^\']*)\')', resp.text)
            num_cot_match = re.search(r'id="pnlNumeroCotizantes".*?value="([0-9]+)"', resp.text)
            
            if cot_val_match:
                raw_cot = cot_val_match.group(1) or cot_val_match.group(2) or ""
                cotizantes_data = html_lib.unescape(raw_cot)
            else:
                cot_json_match = re.search(r'\[{"ActividadEconomicaARL".*?\}\]', resp.text)
                if cot_json_match:
                    cotizantes_data = cot_json_match.group(0)
                else:
                    cot_last_match = re.search(r'name="Cotizantes".*?value=(?:"([^"]*)"|\'([^\']*)\')', resp.text)
                    if cot_last_match:
                        raw_cot = cot_last_match.group(1) or cot_last_match.group(2) or ""
                        cotizantes_data = html_lib.unescape(raw_cot)
                    else:
                        raise HTTPException(status_code=500, detail="No se pudo extraer data de cotizantes de GenerarPlanilla")

            csrf_match = re.search(r'name="__RequestVerificationToken".*?value="([^"]+)"', resp.text)
            id_empresa_match = re.search(r'id="IdEmpresa".*?value="([^"]+)"', resp.text)
            periodo_match = re.search(r'id="Periodo".*?value="([^"]+)"', resp.text)
            periodo_pension_match = re.search(r'id="PeriodoPension".*?value="([^"]+)"', resp.text)
            desc_periodo_match = re.search(r'id="DescripcionPeriodo".*?value="([^"]+)"', resp.text)
            
            if not csrf_match:
                raise HTTPException(status_code=500, detail="No se pudo extraer CSRF de GenerarPlanilla")

            #  Precarga de Cotizantes ---
            id_empresa = id_empresa_match.group(1) if id_empresa_match else "3961125"
            num_cotizantes = num_cot_match.group(1) if num_cot_match else "1"
            periodo_extracted = periodo_match.group(1) if periodo_match else ""
        periodo_pension_extracted = periodo_pension_match.group(1) if periodo_pension_match else (periodo_extracted or "2026-03-01")
        desc_periodo = desc_periodo_match.group(1) if desc_periodo_match else ""

        await auditar_accion(session, "Generar planilla - Seleccion tipo planilla: I", 44, 2)
        
        # Simular carga dinámica de cotizantes del grid (crucial para algunas validaciones del portal)
        await session.client.get(
            f"{session.base_url}/PrivadoIndependientes/Planilla/CotizantesPlanilla",
            params={
                "IdEmpresa": id_empresa,
                "TipoPlanilla": "I",
                "Periodo": periodo_extracted or "2026-03-01",
                "DescripcionPeriodo": desc_periodo or "Marzo de 2026",
                "NumeroRegistrosPaginado": "5",
                "NumeroPagina": "1"
            }
        )
        log_event(f"DEBUG: Precarga CotizantesPlanilla completada para {periodo_extracted}")
        
        csrf_token = csrf_match.group(1)
        log_event(f"DEBUG: IdEmpresa detectado: {id_empresa}")
        
        with open("debug_get_generar.html", "w", encoding="utf-8") as f:
            f.write(resp.text)

        # 2. Generate Planilla
        # PRIORIDAD: Usar siempre el periodo sugerido por el portal para evitar errores 500
        periodo_miplanilla = periodo_extracted if (periodo_extracted and "-" in periodo_extracted) else "2026-03-01"
        periodo_pension = periodo_pension_extracted if (periodo_pension_extracted and "-" in periodo_pension_extracted) else periodo_miplanilla
        
        log_event(f"DEBUG: Using portal's default period: {periodo_miplanilla}")
        
        # Paso intermedio CRÍTICO: Cargar Cotizantes via AJAX (descubierto en HAR)
        # Esto inicializa los datos del cotizante en la sesión del servidor
        descripcion_periodo = f"{MONTHS_ES.get(int(periodo_miplanilla.split('-')[1]), '')} de {periodo_miplanilla.split('-')[0]}"
        cot_params = {
            "IdEmpresa": id_empresa,
            "TipoPlanilla": request.tipo_planilla,
            "Periodo": periodo_miplanilla,
            "DescripcionPeriodo": descripcion_periodo,
            "NumeroRegistrosPaginado": "5",
            "NumeroPagina": "1"
        }
        from collections import OrderedDict
        cot_headers = {
            "x-requested-with": "XMLHttpRequest",
            "Referer": f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla"
        }
        resp_cot = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/CotizantesPlanilla", params=cot_params, headers=cot_headers)
        with open("debug_cotizantes.html", "w", encoding="utf-8") as f:
            f.write(resp_cot.text)
        
        # Extraer cotizantes de la respuesta AJAX (si están ahí) o de la principal
        cotizantes_match = re.search(r'id="Cotizantes".*?value="([^"]+)"', resp_cot.text)
        if not cotizantes_match:
            # Reintento con la respuesta original (fallback)
            cotizantes_match = re.search(r'id="Cotizantes".*?value="([^"]+)"', resp.text)
        
        if not cotizantes_match:
            print("WARNING: No se encontraron cotizantes en CotizantesPlanilla ni en GenerarPlanilla")
            cotizantes_data = "[]"
        else:
            cotizantes_data = cotizantes_match.group(1).replace("&quot;", '"')
            with open("debug_cot_to_send.json", "w", encoding="utf-8") as f:
                f.write(cotizantes_data)
            log_event(f"DEBUG: Cotizantes encontrados: {len(cotizantes_data)} caracteres")

        # Intentar extraer pnlNumeroCotizantes
        num_cot_match = re.search(r'id="pnlNumeroCotizantes".*?value="([^"]+)"', resp_cot.text)
        num_cotizantes = num_cot_match.group(1) if num_cot_match else "1"
        if not num_cot_match:
             num_cot_match = re.search(r'id="pnlNumeroCotizantes".*?value="([^"]+)"', resp.text)
             num_cotizantes = num_cot_match.group(1) if num_cot_match else "1"

        # Convertir TODO a tuples para el parámetro files de httpx
        # Esto fuerza que el form data sea generado exactamente en este orden,
        # intercalando campos de texto y el archivo binario vacío.
        multipart_data = [
            ("__RequestVerificationToken", (None, csrf_token)),
            ("IdEmpresa", (None, id_empresa)),
            ("ListaPeriodos", (None, "System.Collections.Generic.List`1[SitioPrivado.Models.Serializable.SelectListItemSerializable]")),
            ("NumeroRegistrosPaginado", (None, "5")),
            ("ValidarPoblacionUGPP", (None, "")),
            ("MensajeUGPP", (None, "")),
            ("PeriodoPension", (None, periodo_pension)),
            ("filtros", (None, request.tipo_planilla)),
            ("TipoPlanilla", (None, request.tipo_planilla)),
            ("generar", (None, "enlinea")),
            ("Periodo", (None, periodo_miplanilla)),
            ("file", ("", b"", "application/octet-stream")),
            ("pnlNumeroCotizantes", (None, num_cotizantes)),
            ("Cotizantes", (None, cotizantes_data)),
            ("periodoSeleccionado", (None, ""))
        ]
        
        headers_gen = {
            "Origin": session.base_url,
            "Referer": f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla"
        }
        resp_gen = await session.client.post(f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla", files=multipart_data, headers=headers_gen)
        
        log_msg = f"DEBUG: GenerarPlanilla Final Status: {resp_gen.status_code}\n"
        log_msg += f"DEBUG: GenerarPlanilla Final URL: {resp_gen.url}\n"
        if resp_gen.history:
            log_msg += f"DEBUG: GenerarPlanilla History: {[r.status_code for r in resp_gen.history]}\n"
        else:
            log_msg += "DEBUG: No history\n"
        
        with open("debug_history.log", "w") as f:
            f.write(log_msg)
        
        with open("last_post_gen_resp.html", "w", encoding="utf-8") as f:
            f.write(resp_gen.text)

        if resp_gen.status_code != 302:
             # Si no hay redirección, MiPlanilla suele mostrar el error en el mismo HTML
             with open("last_gen_error.html", "w", encoding="utf-8") as f:
                 f.write(resp_gen.text)
             log_event(f"DEBUG: Respuesta no es 302. HTML guardado en last_gen_error.html")
        
        # Detección de errores específicos en el HTML de respuesta (si no hay redirección)
        if resp_gen.status_code == 200:
            if "ya no pertenece" in resp_gen.text.lower() or "retirado" in resp_gen.text.lower():
                raise HTTPException(status_code=400, detail="El integrante parece estar retirado o no pertenece a la empresa.")
            if "error" in resp_gen.text.lower() and "validaci" in resp_gen.text.lower():
                # Nota: A veces da error 200 pero muestra mensaje de error en pantalla
                error_msg_match = re.search(r'class="text-danger">([\s\S]*?)</span>', resp_gen.text)
                if error_msg_match:
                    raise HTTPException(status_code=400, detail=f"Error MiPlanilla: {error_msg_match.group(1).strip()}")

        # --- Lógica de Manejo de Errores / Polling Robusto ---
        last_id = last_rad = raw_date = total_pagar = None
        current_planilla_id = None
        wait_interval = settings.POLLING_INTERVAL if settings.POLLING_INTERVAL > 0 else 8
        
        # 3. Verificación Inicial post-generación
        action, detected_id, _ = await handle_planilla_errors(session, resp_gen.text, str(resp_gen.url))
        if detected_id: current_planilla_id = detected_id
        if action:
            log_event(f"DEBUG Generation: Corrección inicial aplicada para {current_planilla_id}. Esperando...")
            await asyncio.sleep(5)
            
        # 4. Polling en AdministrarPlanillas (15 intentos)
        for attempt in range(15):
            log_event(f"DEBUG Generation: Polling {attempt+1}/15...")
            
            # Refrescar vista
            await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/AdministrarPlanillas")
            
            # Periodically check Log de Errores if not found in main grid
            if attempt % 3 == 0 or attempt == 14:
                resp_log = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/LogErrores")
                await handle_planilla_errors(session, resp_log.text, str(resp_log.url))

            # Obtener grid via XHR
            resp_pag = await session.client.post(
                f"{session.base_url}/PrivadoIndependientes/Planilla/paginarPlanillasPendientesPago", 
                data={"Parametro": "numplanilla", "Valor": "", "Pagina": "1"}, 
                headers={"x-requested-with": "XMLHttpRequest"}
            )
            html_pag = resp_pag.text
            
            # A. Revisar errores en el grid
            had_error, err_id, _ = await handle_planilla_errors(session, html_pag, "")
            if err_id: current_planilla_id = err_id
            if had_error:
                log_event(f"DEBUG Generation: Corrección en polling para {current_planilla_id}. Re-intentando...")
                await asyncio.sleep(5)
                continue
                
            # B. Buscar planilla
            target_id = current_planilla_id if (current_planilla_id and current_planilla_id in html_pag) else None
            if not target_id:
                id_m = re.search(r'data-id="([^"]+)"', html_pag)
                if id_m: target_id = id_m.group(1)
                
            if target_id:
                date_search = re.search(rf'data-id="{re.escape(target_id)}"[^>]*data-date="([^"]+)"', html_pag) or \
                              re.search(rf'data-date="([^"]+)"[^>]*data-id="{re.escape(target_id)}"', html_pag)
                raw_date = urllib.parse.unquote(date_search.group(1)).split('.')[0] if date_search else None
                
                rad_search = re.search(r'id="(\d{7,10})"', html_pag) or \
                             re.search(r'Número Planilla\s*<strong>(\d+)', html_pag) or \
                             re.search(r'GenerarPDF[^"]*numeroRadicado=(\d+)', html_pag)
                last_rad = rad_search.group(1) if rad_search else "0"
                
                tot_search = re.search(r'\$\s*([\d\.,\']+)', html_pag)
                total_pagar = tot_search.group(1).replace('.', '').replace(',', '').replace("'", "") if tot_search else "0"
                
                if raw_date:
                    last_id = target_id
                    log_event(f"DEBUG Generation: Planilla encontrada! ID={last_id}, RAD={last_rad}")
                    break
            
            await asyncio.sleep(wait_interval)
            
        if not last_id:
            log_event(f"ERROR Generation: No se encontró la planilla para {request.usuario} tras polling.")
            raise HTTPException(status_code=500, detail="No se encontró la planilla generada tras múltiples intentos y correcciones.")
        
        # Formatear fecha para endpoints que usan MM/DD/YYYY
        d_pts = raw_date.split(' ')[0].split('/')
        t_pt = raw_date.split(' ')[1]
        formatted_date = f"{d_pts[1]}/{d_pts[2]}/{d_pts[0]} {t_pt}"
        
        # Paso 5.3 (Análisis): ResumenPlanilla (GET previo para preparar sesión)
        await session.client.get(f"{session.base_url}/PrivadoIndependientes/Pagos/ResumenPlanilla", params={"idPlanilla": last_id, "fechaPlanilla": formatted_date})

        # Paso 5.3 (Análisis): ResumenPlanilla (POST para confirmar PIN)
        resumen_post_data = {
            "__RequestVerificationToken": csrf_token,
            "IdPlanilla": last_id,
            "NumeroPlanilla": last_rad,
            "EstadoPlanilla": "N",
            "TotalPagar": total_pagar, 
            "TipoPlanilla": "I - Planilla de Independientes",
            "FechaPlanilla": f"{raw_date}.000",
            "AportanteInconsistenteCCF24": "False",
            "AportanteInconsistenteCCF56": "False",
            "AmbosAportantesInconsistentes": ""
        }
        await session.client.post(f"{session.base_url}/PrivadoIndependientes/Pagos/ResumenPlanilla", data=resumen_post_data, headers=headers)
        
        # 5. Obtener Resumen de Pago Presencial
        params = {
            "IdPlanilla": last_id,
            "FechaPlanilla": formatted_date,
            "NumeroPlanilla": last_rad,
            "TipoPlanilla": "I - Planilla de Independientes",
            "EstadoPlanilla": "N"
            # Los demás campos son opcionales para la visualización básica
        }
        
        resp_resumen = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Pagos/ResumenPagoPresencial", params=params)
        
        # --- NUEVO: Extraer radicado definitivo del Resumen (Petición Usuario) ---
        final_rad_match = re.search(r'(?:Número Planilla|Radicado|Planilla Nro\.?)\s*[:\-]?\s*<strong>(\d+)</strong>', resp_resumen.text, re.IGNORECASE)
        if final_rad_match:
            new_rad = final_rad_match.group(1)
            if new_rad != last_rad:
                log_event(f"DEBUG: Actualizando radicado {last_rad} -> {new_rad} (extraído del resumen)")
                last_rad = new_rad
        
        # --- Generación/Descarga de PDF ---
        pdf_base64 = None
        
        # Intentar descargar el PDF original del servidor como prioridad (Paso 7 Análisis)
        try:
            pdf_params = {
                "planillaId": last_id,
                "fechaPlanilla": formatted_date,
                "numeroRadicado": last_rad,
                "origen": "PlanillasPagadas"
            }
            resp_pdf_srv = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPDF", params=pdf_params)
            if resp_pdf_srv.status_code == 200 and b'%PDF' in resp_pdf_srv.content[:100]:
                pdf_data = resp_pdf_srv.content
                pdf_base64 = base64.b64encode(pdf_data).decode('utf-8')
                print(f"PDF original descargado del servidor para {request.usuario}")
        except Exception as e:
            print(f"Error descargando PDF del servidor: {e}. Usando fallback HTML.")

        # --- Extracción de HTML para el frontend (siempre necesario) ---
        html_res = resp_resumen.text
        match_print = re.search(r'<div id="print"[\s\S]*?>([\s\S]*?)</div>\s*<!-- Modal Begin', html_res)
        if not match_print:
            match_print = re.search(r'<div id="print".*?>([\s\S]*?)</div>\s*</div>\s*</div>\s*</form>', html_res)
        
        print_content = match_print.group(1) if match_print else "No se encontró el bloque imprimible #print"
        print_content = re.sub(r'\s+', ' ', print_content.replace('<br />', ' ').replace('\n', ' '))
        # Asegurar URLs absolutas para imágenes/logos
        base_url = "https://independientes2.miplanilla.com"
        print_content = re.sub(r'src=["\']/(PrivadoIndependientes|private)/', rf'src="{base_url}/\1/', print_content)
        full_html = get_planilla_html_template(print_content)

        # Si falló la descarga directa, usar el generador manual xhtml2pdf como fallback
        if not pdf_base64:
            try:
                pdf_buffer = io.BytesIO()
                pisa_status = pisa.CreatePDF(full_html, dest=pdf_buffer)
                if not pisa_status.err:
                    pdf_data = pdf_buffer.getvalue()
                    pdf_base64 = base64.b64encode(pdf_data).decode('utf-8')
            except Exception as e:
                print(f"Error en fallback PDF: {e}")

        # --- Guardado en disco ---
        try:
            p_date = datetime.strptime(periodo_miplanilla, "%Y-%m-%d")
            filename = f"cc{request.usuario}-{get_month_abbr(p_date.month)}-{p_date.year}.pdf"
        except:
            filename = f"cc{request.usuario}-{last_rad}.pdf"

        if pdf_base64 and save_file:
            file_path = os.path.join(settings.ARCHIVOS_DIR, filename)
            with open(file_path, "wb") as f:
                f.write(base64.b64decode(pdf_base64))

        return {
            "id_planilla": str(last_id),
            "numero_radicado": str(last_rad),
            "fecha_planilla": formatted_date,
            "html_content": full_html,
            "pdf_base64": pdf_base64,
            "filename": filename
        }

    finally:
        await session.close()

async def process_planilla_presencial(request: PlanillaGenerationRequest, save_file: bool = True, debug: bool = True, is_retry: bool = False):
    wait_time = settings.RETRY_WAIT_TIME if is_retry else settings.PHASE1_WAIT_TIME
    log_event(f"DEBUG: Iniciando generacion presencial (is_retry={is_retry}, wait={wait_time}s)")
    from urllib.parse import quote
    session = MiPlanillaSession(usuario=request.usuario, clave=request.clave)
    try:
        await session.login()
        
        # 1. Access GenerarPlanilla to get Cotizantes data and CSRF
        resp = await session.client.get(f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla")
        if resp.status_code != 200:
            raise HTTPException(status_code=500, detail="Error accediendo a GenerarPlanilla")
            
        csrf_match = re.search(r'name="__RequestVerificationToken".*?value="([^"]+)"', resp.text)
        id_empresa_match = re.search(r'id="IdEmpresa".*?value="([^"]+)"', resp.text)
        
        if not csrf_match:
             raise HTTPException(status_code=500, detail="No se pudo extraer CSRF de GenerarPlanilla")
             
        csrf_token = csrf_match.group(1)
        id_empresa = id_empresa_match.group(1) if id_empresa_match else "3961125"

        # 1.5 Scrape Default Period and IdEmpresa from HTML
        p_match = re.search(r'id="Periodo".*?value="([^"]+)"', resp.text)
        pp_match = re.search(r'id="PeriodoPension".*?value="([^"]+)"', resp.text)
        id_empresa_match = re.search(r'id="IdEmpresa".*?value="([^"]+)"', resp.text)
        
        periodo_miplanilla = p_match.group(1) if p_match else "2026-03-01"
        periodo_pension = pp_match.group(1) if pp_match else periodo_miplanilla
        id_empresa = id_empresa_match.group(1) if id_empresa_match else "0"

        # Capturar descripción del periodo (ej: Marzo de 2026) desde el texto para logs/XHR
        desc_match = re.search(r'id="DescripcionPeriodo".*?value="([^"]+)"', resp.text)
        descripcion_periodo = desc_match.group(1) if desc_match else "Periodo Actual"
        
        log_event(f"DEBUG: Portal Default Period: {periodo_miplanilla}, Pension: {periodo_pension}, IdEmpresa: {id_empresa}")
        
        # Paso 3: Cargar Cotizantes vía GET, igual que hace el browser
        # El JS del browser usa $.get() con: IdEmpresa, TipoPlanilla, Periodo, DescripcionPeriodo, NumeroRegistrosPaginado, NumeroPagina
        id_empresa_m = re.search(r'id="IdEmpresa".*?value="([^"]+)"', resp.text)
        num_reg_m   = re.search(r'id="NumeroRegistrosPaginado".*?value="([^"]+)"', resp.text)
        id_empresa  = id_empresa_m.group(1) if id_empresa_m else "0"
        num_reg     = num_reg_m.group(1) if num_reg_m else "5"
        
        cot_params = {
            "IdEmpresa": id_empresa,
            "TipoPlanilla": request.tipo_planilla,
            "Periodo": periodo_miplanilla,   # YYYY-MM-DD
            "DescripcionPeriodo": descripcion_periodo,
            "NumeroRegistrosPaginado": num_reg,
            "NumeroPagina": "1"
        }
        cot_headers = {
            "x-requested-with": "XMLHttpRequest",
            "Referer": f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla"
        }
        resp_cot = await session.client.get(
            f"{session.base_url}/PrivadoIndependientes/Planilla/CotizantesPlanilla",
            params=cot_params,
            headers=cot_headers
        )
        if debug:
            with open("debug_presencial_cotizantes.html", "w", encoding="utf-8") as f:
                f.write(resp_cot.text)
        
        # Extraer cotizantes del HTML de respuesta
        cot_val_m   = re.search(r'id="Cotizantes".*?value="([^"]+)"', resp_cot.text)
        num_cot_m   = re.search(r'id="pnlNumeroCotizantes".*?value="([0-9]+)"', resp_cot.text)
        
        cotizantes_data = html_lib.unescape(cot_val_m.group(1)) if cot_val_m else "[]"
        num_cotizantes  = num_cot_m.group(1) if num_cot_m else "0"
        log_event(f"DEBUG Presencial: IdEmpresa={id_empresa}, cotizantes[:60]={cotizantes_data[:60]}, num={num_cotizantes}")
        if num_cotizantes == "0":
            log_event(f"DEBUG: Saltando {request.usuario} porque no tiene cotizantes activos.")
            raise HTTPException(status_code=400, detail="El aportante no tiene cotizantes activos para este periodo.")

        # Paso 4: Generar Nueva Planilla
        # El form tiene campos hidden requeridos que el modelo ASP.NET necesita (si faltan -> NullReferenceException)
        log_event(f"DEBUG: Generando planilla presencial para {request.usuario}...")
        csrf_m  = re.search(r'name="__RequestVerificationToken".*?value="([^"]+)"', resp.text)
        csrf_tok = csrf_m.group(1) if csrf_m else ""
        multipart_data = [
            ("__RequestVerificationToken", (None, csrf_tok)),
            ("IdEmpresa",               (None, id_empresa)),
            ("ListaPeriodos",           (None, "System.Collections.Generic.List`1[SitioPrivado.Models.Serializable.SelectListItemSerializable]")),
            ("NumeroRegistrosPaginado", (None, num_reg)),
            ("ValidarPoblacionUGPP",    (None, "")),
            ("MensajeUGPP",             (None, "")),
            ("PeriodoPension",          (None, periodo_pension)),
            ("filtros",                 (None, request.tipo_planilla)),
            ("TipoPlanilla",            (None, request.tipo_planilla)),
            ("generar",                 (None, "enlinea")),
            ("Periodo",                 (None, periodo_miplanilla)),
            ("file",                    ("", b"", "application/octet-stream")),
            ("pnlNumeroCotizantes",     (None, num_cotizantes)),
            ("Cotizantes",              (None, cotizantes_data)),
            ("periodoSeleccionado",     (None, ""))
        ]
        
        headers_gen = {
            "Origin": session.base_url,
            "Referer": f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla"
        }
        
        # POST de Generación (Ya estamos dentro del semáforo que envuelve toda la función)
        resp_gen = await session.client.post(f"{session.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla", files=multipart_data, headers=headers_gen)
        log_event(f"DEBUG: GenerarPlanilla status={resp_gen.status_code}, url={resp_gen.url}")
            
        if resp_gen.status_code == 500:
            log_event(f"WARNING: GenerarPlanilla reportó 500 para {request.usuario}. Continuando a fase de búsqueda/rescate...")
        
        if debug:
            with open("debug_gen_presencial.html", "w", encoding="utf-8") as f:
                f.write(resp_gen.text)
        last_id = last_rad = raw_date = total_pagar = None
        current_planilla_id = None
        wait_interval = settings.POLLING_INTERVAL if settings.POLLING_INTERVAL > 0 else 8
        
        # 5.1: Verificación Inicial post-generación (Action, ID, Date)
        action, detected_id, _ = await handle_planilla_errors(session, resp_gen.text, str(resp_gen.url))
        if detected_id: current_planilla_id = detected_id
        if action:
            log_event(f"DEBUG Presencial: Corrección inicial aplicada para {current_planilla_id}. Esperando estabilización...")
            await asyncio.sleep(5)
        # 5.2: Ciclo de Polling Robusto (15 intentos x wait_interval)
        for attempt in range(15):
            log_event(f"DEBUG Presencial: Polling {attempt+1}/15 - buscando planilla...")
            import html as _html_lib
            import datetime
            correction_applied = False
            
            # A. PRIMERO: Verificar si la planilla ya está disponible para pago via PlanillaAPI de Vue.js
            # POST /PlanillaAPI/__KtlmXAfi5CvdI4 devuelve JSON con planillas listas para pagar
            try:
                resp_api = await session.client.post(
                    f"{session.base_url}/PrivadoIndependientes/PlanillaAPI/__KtlmXAfi5CvdI4",
                    json={"pagina": 1},
                    headers={"x-requested-with": "XMLHttpRequest", "Content-Type": "application/json; charset=UTF-8"}
                )
                if resp_api.status_code == 200:
                    api_json = resp_api.json()
                    planillas_api = api_json.get("Datos", {}).get("Datos", [])
                    if planillas_api:
                        planilla_data = planillas_api[0]
                        pague_id = planilla_data.get("IdPlanilla", "")
                        pague_rad = str(planilla_data.get("NumeroRadicado", "0"))
                        pague_total = str(planilla_data.get("TotalPagar", "0"))
                        fecha_raw = planilla_data.get("FechaPlanilla", "")
                        ms_match = re.search(r'/Date\((\d+)\)/', fecha_raw)
                        if ms_match:
                            ms = int(ms_match.group(1))
                            dt = datetime.datetime.fromtimestamp(ms / 1000)
                            raw_date = dt.strftime("%m/%d/%Y %H:%M:%S")
                        else:
                            raw_date = fecha_raw
                        # Validar que sea un UUID real, no un template placeholder
                        if pague_id and len(pague_id) > 10 and not pague_id.startswith("p."):
                            last_id = pague_id
                            last_rad = pague_rad
                            total_pagar = pague_total
                            log_event(f"DEBUG Presencial: PlanillaAPI: Planilla disponible! ID={last_id}, RAD={last_rad}, Fecha={raw_date}")
                            break
                        else:
                            log_event(f"DEBUG Presencial: PlanillaAPI: Sin planillas disponibles para pago aún.")
                    else:
                        log_event(f"DEBUG Presencial: PlanillaAPI: Lista vacía, planilla aún en proceso.")
            except Exception as e_api:
                log_event(f"DEBUG Presencial: Error consultando PlanillaAPI: {e_api}")
            
            # B. Usar POST /Planilla/Recargar para obtener el HTML de planillas en proceso con errores
            # Este es el endpoint AJAX real que AdministrarPlanillas usa para cargar la sección de errores
            resp_recargar = await session.client.post(
                f"{session.base_url}/PrivadoIndependientes/Planilla/Recargar",
                headers={"x-requested-with": "XMLHttpRequest"}
            )
            html_recargar = _html_lib.unescape(resp_recargar.text)  # &amp; -> & para URLs correctas
            
            # C. Buscar links a LogErrores en el HTML de Recargar
            log_errores_links = re.findall(r'href="(/PrivadoIndependientes/Planilla/LogErrores\?[^"]+)"', html_recargar)
            
            if log_errores_links:
                log_event(f"DEBUG Presencial: {len(log_errores_links)} planilla(s) en error detectadas via Recargar")
                for log_link in log_errores_links:
                    full_log_url = f"{session.base_url}{log_link}"
                    pid_m = re.search(r'planillaId=([^&"]+)', log_link)
                    pid = pid_m.group(1) if pid_m else "?"
                    log_event(f"DEBUG Presencial: LogErrores de planilla {pid}: {full_log_url}")
                    resp_log = await session.client.get(full_log_url)
                    had_error, err_id, _ = await handle_planilla_errors(session, resp_log.text, full_log_url)
                    if err_id: current_planilla_id = err_id
                    if had_error:
                        log_event(f"DEBUG Presencial: Corrección aplicada para {pid}. Esperando...")
                        correction_applied = True
                        await asyncio.sleep(3)
                        break  # Re-poll desde el inicio del loop
            else:
                log_event(f"DEBUG Presencial: Recargar: Sin planillas en error. Esperando procesamiento...")
            
            if correction_applied:
                log_event(f"DEBUG Presencial: Corrección aplicada, re-verificando disponibilidad...")
                await asyncio.sleep(wait_interval)
                continue
            
            log_event(f"DEBUG Presencial: No lista aún, esperando {wait_interval}s...")
            await asyncio.sleep(wait_interval)
            
            # C. Obtener el grid de pendientes (XHR) - planillas listas para pagar (flujo normal sin errores)
            resp_pag = await session.client.post(
                f"{session.base_url}/PrivadoIndependientes/Planilla/paginarPlanillasPendientesPago", 
                data={"Parametro": "numplanilla", "Valor": "", "Pagina": "1"}, 
                headers={"x-requested-with": "XMLHttpRequest"}
            )
            html_pag = resp_pag.text
            
            # D. Buscar planilla por ID (si se conoce) o capturar la primera disponible para pago
            target_id = current_planilla_id if (current_planilla_id and current_planilla_id in html_pag) else None
            if not target_id:
                id_m = re.search(r'data-id="([^"]+)"', html_pag)
                if id_m: target_id = id_m.group(1)
            
            if target_id:
                # Extraer Fecha Técnica
                date_search = re.search(rf'data-id="{re.escape(target_id)}"[^>]*data-date="([^"]+)"', html_pag) or \
                              re.search(rf'data-date="([^"]+)"[^>]*data-id="{re.escape(target_id)}"', html_pag)
                raw_date = urllib.parse.unquote(date_search.group(1)).split('.')[0] if date_search else None
                
                # Extraer Radicado
                rad_search = re.search(r'id="(\d{7,10})"', html_pag) or \
                             re.search(r'Número Planilla\s*<strong>(\d+)', html_pag) or \
                             re.search(r'GenerarPDF[^"]*numeroRadicado=(\d+)', html_pag)
                last_rad = rad_search.group(1) if rad_search else "0"
                
                # Extraer Total
                tot_search = re.search(r'\$\s*([\d\.,\']+)', html_pag)
                total_pagar = tot_search.group(1).replace('.', '').replace(',', '').replace("'", "") if tot_search else "0"
                
                if raw_date:
                    last_id = target_id
                    log_event(f"DEBUG Presencial: Planilla encontrada! ID={last_id}, RAD={last_rad}, Fecha={raw_date}")
                    break
            
            log_event(f"DEBUG Presencial: No lista aún, esperando {wait_interval}s...")
            await asyncio.sleep(wait_interval)
            
        # 5.3: Rescate Final (Búsqueda por CC)
        if not last_id:
            log_event(f"WARNING: No hallada en polling. Rescate final por CC para {request.usuario}...")
            cc_puro = re.sub(r'\D', '', request.usuario)
            for page in ["1", "2"]:
                resp_res = await session.client.post(
                    f"{session.base_url}/PrivadoIndependientes/Planilla/paginarPlanillasPendientesPago",
                    data={"Parametro": "numeroidentificacion", "Valor": cc_puro, "Pagina": page},
                    headers={"x-requested-with": "XMLHttpRequest"}
                )
                if cc_puro in resp_res.text:
                    rows = resp_res.text.split('<tr')
                    for row in rows:
                        if cc_puro in row:
                            id_m = re.search(r'data-id="([^"]+)"', row)
                            date_m = re.search(r'data-date="([^"]+)"', row)
                            if id_m and date_m:
                                last_id = id_m.group(1)
                                raw_date = urllib.parse.unquote(date_m.group(1)).split('.')[0]
                                last_rad = re.search(r'(\d{7,10})', row).group(1) if re.search(r'(\d{7,10})', row) else "0"
                                log_event(f"DEBUG Presencial: Rescate exitoso! ID={last_id}, RAD={last_rad}")
                                break
                if last_id: break
        
        if not last_id:
            log_event(f"ERROR: No se encontró planilla para {request.usuario} tras polling y correcciones.")
            raise HTTPException(status_code=500, detail="No se encontró planilla generada tras múltiples intentos y correcciones automáticas")

        # ====================================================
        # Paso 5.3: ResumenPlanilla (como lo hace el manual)
        # ====================================================
        # NORMALIZACIÓN INTELIGENTE DE FECHA (Evita inversión DD/MM vs MM/DD)
        d_pts = raw_date.split(' ')[0].split('/')
        t_pt = raw_date.split(' ')[1] if ' ' in raw_date else '00:00:00'
        
        # Si d_pts[0] tiene 4 dígitos, es Año/Mes/Día (Formato interno) -> Trasponer a Mes/Día/Año (Formato Portal)
        if len(d_pts[0]) == 4:
            formatted_date = f"{d_pts[1]}/{d_pts[2]}/{d_pts[0]} {t_pt}"
        else:
            # Si no empieza por año, es probable que ya esté en MM/DD/YYYY o DD/MM/YYYY.
            # El portal suele usar MM/DD/YYYY en sus links de LogErrores. Lo mantenemos tal cual.
            formatted_date = f"{d_pts[0]}/{d_pts[1]}/{d_pts[2]} {t_pt}"
            
        date_encoded = urllib.parse.quote(formatted_date)
        log_event(f"DEBUG: Fecha normalizada para ResumenPlanilla: {formatted_date}")

        if not last_rad:
            last_rad = "0"

        log_event(f"DEBUG Presencial: → ResumenPlanilla id={last_id}, fecha={formatted_date}")
        resp_resumen = await session.client.get(
            f"{session.base_url}/PrivadoIndependientes/Pagos/ResumenPlanilla",
            params={"idPlanilla": last_id, "fechaPlanilla": formatted_date}
        )
        if debug:
            with open("debug_resumen_planilla.html", "w", encoding="utf-8") as f:
                f.write(resp_resumen.text)

        # ====================================================
        # Paso 6: ResumenPagoPresencial — con todos los parámetros del manual
        # URL manual: /Pagos/ResumenPagoPresencial?IdPlanilla=...&FechaPlanilla=...&NumeroPlanilla=...&TotalPagar=...
        # ====================================================
        pres_url = (
            f"{session.base_url}/PrivadoIndependientes/Pagos/ResumenPagoPresencial"
            f"?IdPlanilla={last_id}"
            f"&FechaPlanilla={date_encoded}"
            f"&NumeroPlanilla={last_rad}"
            f"&TipoPlanilla=I%20-%20Planilla%20de%20Independientes"
            f"&EstadoPlanilla=N"
            f"&FechaLimitePago=01%2F01%2F0001%2000%3A00%3A00"
            f"&TotalPagar={total_pagar}"
            f"&FechaLiquidacion=01%2F01%2F0001%2000%3A00%3A00"
            f"&Empresa=SitioPrivado.WCFProteccionSocialReference.Empresa"
            f"&Novedades=System.Collections.Generic.List%601%5BSystem.String%5D"
            f"&MostrarAlerta=False&NumeroEmpleados=0"
            f"&TotalesAdministradoras=System.Collections.Generic.List%601%5BSitioPrivado.Models.Pagos.AdministradoraModel%5D"
            f"&TotalIncapacidades=0&TotalAntesMora=0&TotalInteresMora=0&Total=0"
            f"&HabilitarBotonPSE=True&MostrarModalPlanillaAnterior=False"
            f"&MostrarBotonAsistido=True&MostrarBotonCENIT=False"
            f"&MostrarBotonTransferencia=False&MostrarModalExcepionesPago=False"
        )
        log_event(f"DEBUG Presencial: → ResumenPagoPresencial")
        resp_pres = await session.client.get(pres_url)
        html_res = resp_pres.text
        if debug:
            with open("debug_resumen_presencial.html", "w", encoding="utf-8") as f:
                f.write(html_res)

        # --- NUEVO: Extraer radicado definitivo del Resumen (Petición Usuario) ---
        # El radicado en el resumen suele ser el completo (ej: 8370336133)
        final_rad_match = re.search(r'(?:Número Planilla|Radicado|Planilla Nro\.?)\s*[:\-]?\s*<strong>(\d+)</strong>', html_res, re.IGNORECASE)
        if not final_rad_match:
            final_rad_match = re.search(r'Planilla No\.\s*(\d+)', html_res, re.IGNORECASE)
        if not final_rad_match:
            # Buscar cualquier número de 10 dígitos que parezca un radicado
            final_rad_match = re.search(r'\b(83\d{8})\b', html_res)
            
        if final_rad_match:
            new_rad = final_rad_match.group(1)
            if new_rad != last_rad:
                log_event(f"DEBUG Presencial: Actualizando radicado {last_rad} -> {new_rad} (extraído del resumen)")
                last_rad = new_rad

        # Paso 8: Generación PDF
        match_print = re.search(r'<div id="print"[\s\S]*?>([\s\S]*?)</div>\s*<!-- Modal Begin', html_res)
        if not match_print:
            match_print = re.search(r'<div id="print".*?>([\s\S]*?)</div>\s*</div>\s*</div>\s*</form>', html_res)
            
        print_content = match_print.group(1) if match_print else "No se pudo extraer block #print del HTML"
        print_content = re.sub(r'\s+', ' ', print_content.replace('<br />', ' ').replace('\n', ' '))
        base_url = "https://independientes2.miplanilla.com"
        print_content = re.sub(r'src=["\']/(PrivadoIndependientes|private)/', rf'src="{base_url}/\1/', print_content)
        
        full_html = get_planilla_html_template(print_content)
        
        pdf_base64 = None
        try:
            pdf_buffer = io.BytesIO()
            pisa_status = pisa.CreatePDF(full_html, dest=pdf_buffer)
            if not pisa_status.err:
                pdf_data = pdf_buffer.getvalue()
                pdf_base64 = base64.b64encode(pdf_data).decode('utf-8')
        except Exception as e:
            log_event(f"Error generando PDF xhtml2pdf: {e}")

        # Guardado en disco local
        try:
            p_date = datetime.strptime(periodo_miplanilla, "%Y-%m-%d")
            filename = f"cc{request.usuario}-{get_month_abbr(p_date.month)}-{p_date.year}.pdf"
        except:
            filename = f"cc{request.usuario}-{last_rad}.pdf"

        if pdf_base64 and save_file:
            file_path = os.path.join(settings.ARCHIVOS_DIR, filename)
            with open(file_path, "wb") as f:
                f.write(base64.b64decode(pdf_base64))

        return {
            "id_planilla": str(last_id),
            "numero_radicado": str(last_rad),
            "fecha_planilla": formatted_date,
            "html_content": full_html,
            "pdf_base64": pdf_base64,
            "filename": filename,
            "total_pagar": str(total_pagar) if total_pagar is not None else "0"
        }

    finally:
        await session.close()
