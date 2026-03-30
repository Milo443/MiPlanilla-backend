import pandas as pd
import os
import io
from fastapi import UploadFile, HTTPException
from ..generacion.service import process_planilla_presencial
from ..generacion.models import PlanillaGenerationRequest
from ..descarga.service import process_download_last_paid
from ..descarga.models import LoginRequest
from .models import BulkProcessResponse, BulkProcessResultRow
from app.core.logger import log_event, log_process_start, log_process_end

from app.core.config import settings

def find_column(df, possible_names):
    for name in possible_names:
        for col in df.columns:
            if col.strip().lower() == name.lower():
                return col
    return None

import asyncio
from ....core.websocket_manager import manager

async def process_single_row(
    index, row, col_usuario, col_clave, col_periodo, col_tipo, 
    procesar_generacion, procesar_descarga, semaphore, client_id=None, total=0, batch_size=50,
    is_retry=False, prev_res: BulkProcessResultRow = None
):
    async with semaphore:
        usuario = str(row[col_usuario]).strip()
        batch_num = (int(index) // batch_size) + 1
        log_event(f"DEBUG: [Batch {batch_num}] {'REINTENTO ' if is_retry else ''}Iniciando proceso {int(index)+1}/{total} (Usuario: {usuario})")
        clave = str(row[col_clave]).strip()
        nombre = str(row.get("NOMBRE", row.get("Nombre", ""))).strip()
        periodo = str(row[col_periodo]).strip() if col_periodo else "2026-03-01"
        tipo_planilla = str(row[col_tipo]).strip() if col_tipo else "I"
        
        res_row = BulkProcessResultRow(usuario=usuario, nombre=nombre)
        res_row.extra_data = row.to_dict()
        
        # Process 1: Generar
        if procesar_generacion:
            # Si ya estaba completado, preservar
            if prev_res and prev_res.status_p1 == "Completado":
                res_row.status_p1 = "Completado"
                res_row.pdf_p1_base64 = prev_res.pdf_p1_base64
                res_row.filename_p1 = prev_res.filename_p1
                res_row.numero_planilla_p1 = prev_res.numero_planilla_p1
                res_row.valor_pagar_p1 = prev_res.valor_pagar_p1
            else:
                try:
                    req1 = PlanillaGenerationRequest(usuario=usuario, clave=clave, periodo=periodo, tipo_planilla=tipo_planilla)
                    p1_res = await process_planilla_presencial(req1, save_file=False, debug=False, is_retry=is_retry)
                    res_row.status_p1 = "Completado"
                    res_row.pdf_p1_base64 = p1_res.get("pdf_base64")
                    res_row.filename_p1 = p1_res.get("filename")
                    res_row.numero_planilla_p1 = p1_res.get("numero_radicado")
                    res_row.valor_pagar_p1 = p1_res.get("total_pagar")
                except Exception as e:
                    res_row.status_p1 = "Error"
                    res_row.error_p1 = str(e)
        else:
            res_row.status_p1 = "N/A"
            
        # Process 2: Descargar
        if procesar_descarga:
            # Si ya estaba completado, preservar
            if prev_res and prev_res.status_p2 == "Completado":
                res_row.status_p2 = "Completado"
                res_row.pdf_p2_base64 = prev_res.pdf_p2_base64
                res_row.filename_p2 = prev_res.filename_p2
            else:
                try:
                    req2 = LoginRequest(usuario=usuario, clave=clave)
                    p2_res = await process_download_last_paid(req2, save_file=False)
                    res_row.status_p2 = "Completado"
                    res_row.pdf_p2_base64 = p2_res.get("pdf_base64")
                    res_row.filename_p2 = p2_res.get("filename")
                except Exception as e:
                    res_row.status_p2 = "Error"
                    res_row.error_p2 = str(e)
        else:
            res_row.status_p2 = "N/A"
            
        # Broadcast progress
        if client_id:
            msg = {
                "type": "progress",
                "index": int(index),
                "processed": int(index) + 1,
                "total": int(total),
                "usuario": usuario,
                "nombre": nombre,
                "status_p1": res_row.status_p1,
                "error_p1": res_row.error_p1,
                "numero_planilla_p1": res_row.numero_planilla_p1,
                "valor_pagar_p1": res_row.valor_pagar_p1,
                "status_p2": res_row.status_p2,
                "error_p2": res_row.error_p2,
                "is_retry": is_retry
            }
            await manager.send_personal_message(msg, client_id)
            
        return res_row

async def process_bulk_csv(
    file: UploadFile, 
    procesar_generacion: bool = True, 
    procesar_descarga: bool = True, 
    batch_size: int = 50,
    client_id: str = None
):
    # Read file content
    content = await file.read()
    file_ext = os.path.splitext(file.filename)[1].lower()
    
    try:
        if file_ext == '.xlsx':
            df = pd.read_excel(io.BytesIO(content))
        else:
            df = pd.read_csv(io.StringIO(content.decode('utf-8')))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Error leyendo el archivo: {str(e)}")

    if df.empty:
        raise HTTPException(status_code=400, detail="El archivo está vacío")
        
    # Flexible column mapping
    col_usuario = find_column(df, ["usuario", "USUARIO", "CEDULA", "IDENTIFICACION"])
    col_clave = find_column(df, ["clave", "CONTRASEÑA", "CONTRASEÑA", "PASSWORD", "PASS"])
    col_periodo = find_column(df, ["periodo", "PERIODO"])
    col_tipo = find_column(df, ["tipo_planilla", "TIPO_PLANILLA", "TIPO"])

    if not col_usuario or not col_clave:
        raise HTTPException(status_code=400, detail="No se encontraron las columnas 'USUARIO' (o CEDULA) y 'CONTRASEÑA'")

    # Initialize semaphore for concurrency control
    semaphore = asyncio.Semaphore(batch_size)
    total_rows = len(df)
    total_batches = (total_rows + batch_size - 1) // batch_size
    log_event(f"DEBUG: --- Iniciando Proceso Masivo ---")
    log_event(f"DEBUG: Total registros: {total_rows}")
    log_event(f"DEBUG: Concurrencia (batch_size): {batch_size}")
    log_event(f"DEBUG: Total batches estimados: {total_batches}")
    
    # Create tasks for each row
    tasks = []
    for index, row in df.iterrows():
        tasks.append(process_single_row(
            index, row, col_usuario, col_clave, col_periodo, col_tipo,
            procesar_generacion, procesar_descarga, semaphore, 
            client_id=client_id, total=total_rows, batch_size=batch_size
        ))
    
    # 1. Run tasks concurrently (First Pass)
    # --- LOG START ---
    log_process_start("CARGA MASIVA", f"Archivo: {file.filename}, Filas: {len(df)}")
    log_event(f"FASE 1: Iniciando procesamiento de {len(df)} registros.")

    results_list = await asyncio.gather(*tasks)
    
    log_event(f"FASE 1 FINALIZADA.")
    
    # 2. Identify errors for Retry (Second Pass)
    retry_indices = []
    if settings.ENABLE_RETRY_PHASE:
        for i, res in enumerate(results_list):
            # We retry if any active process failed
            has_error = (procesar_generacion and res.status_p1 == "Error") or \
                        (procesar_descarga and res.status_p2 == "Error")
            if has_error:
                retry_indices.append(i)
            
    if retry_indices:
        log_event(f"DEBUG: --- Iniciando Reintento para {len(retry_indices)} registros fallidos ---")
        if client_id:
            await manager.send_personal_message({
                "type": "retry_phase_start", 
                "total_retry": len(retry_indices)
            }, client_id)

        log_event(f"FASE 2 (REINTENTO): Iniciando para {len(retry_indices)} registros.")
        retry_tasks = []
        for idx in retry_indices:
            row = df.iloc[idx]
            retry_tasks.append(process_single_row(
                idx, row, col_usuario, col_clave, col_periodo, col_tipo,
                procesar_generacion, procesar_descarga, semaphore, 
                client_id=client_id, total=total_rows, batch_size=batch_size,
                is_retry=True, prev_res=results_list[idx]
            ))
        
        retry_results = await asyncio.gather(*retry_tasks)
        log_event(f"FASE 2 FINALIZADA.")
        # Update original results with retried results
        for i, idx in enumerate(retry_indices):
            results_list[idx] = retry_results[i]

    exitosos = 0
    fallidos = 0
    pdf1_count = 0
    pdf2_count = 0
    for res_row in results_list:
        is_p1_ok = res_row.status_p1 in ["Completado", "N/A"]
        if res_row.pdf_p1_base64: pdf1_count += 1
        is_p2_ok = res_row.status_p2 in ["Completado", "N/A"]
        if res_row.pdf_p2_base64: pdf2_count += 1
        
        if is_p1_ok and is_p2_ok:
            exitosos += 1
        else:
            fallidos += 1
    
    print(f"AUDITORIA: Final - Exitosos: {exitosos}, Fallidos: {fallidos}")
    print(f"AUDITORIA: PDFs P1: {pdf1_count}, PDFs P2: {pdf2_count}")
    

            
    # Generate Output Excel for tracking
    output_results = []
    total_valor_pagar = 0
    for r in results_list:
        d = r.extra_data.copy()
        d["Proceso 1"] = r.status_p1
        if procesar_generacion:
            d["Planilla P1"] = r.numero_planilla_p1 or "N/A"
            # Valor a Pagar (numérico para poder sumar)
            try:
                vp = int(str(r.valor_pagar_p1 or "0").replace(".", "").replace(",", "").strip())
            except (ValueError, AttributeError):
                vp = 0
            d["Valor a Pagar"] = vp
            total_valor_pagar += vp
        d["Proceso 2"] = r.status_p2
        output_results.append(d)

    import time
    timestamp = int(time.time())
    output_df = pd.DataFrame(output_results)

    # --- Fila de totales al final del reporte ---
    if procesar_generacion and "Valor a Pagar" in output_df.columns:
        totals_row = {col: "" for col in output_df.columns}
        totals_row["Proceso 1"] = "TOTAL"
        totals_row["Valor a Pagar"] = total_valor_pagar
        output_df = pd.concat([output_df, pd.DataFrame([totals_row])], ignore_index=True)

    output_filename = f"resultado_masivo_{timestamp}_{os.path.splitext(file.filename)[0]}.xlsx"
    output_path = os.path.join(settings.ARCHIVOS_DIR, output_filename)

    log_event(f"DEBUG: Guardando reporte final {output_filename} con {len(output_results)} filas. Total a pagar: {total_valor_pagar}")
    # Log simple para verificar que los corregidos esten OK en memoria
    if retry_indices:
        for idx in retry_indices[:5]: # solo los primeros 5 para no saturar
            r = results_list[idx]
            log_event(f"DEBUG: Fila corregida {idx} -> Status P1: {r.status_p1}, Planilla: {r.numero_planilla_p1}")

    output_df.to_excel(output_path, index=False)
    
    # --- LOG END ---
    log_process_end("CARGA MASIVA", f"Archivo: {file.filename}, Exitosos: {exitosos}, Fallidos: {fallidos}, Reporte: {output_filename}")
            
    return BulkProcessResponse(
        total_registros=len(df),
        procesados_exitosos=exitosos,
        procesados_fallidos=fallidos,
        resultados=results_list,
        reporte_resultado_url=f"/archivos/{output_filename}"
    )
