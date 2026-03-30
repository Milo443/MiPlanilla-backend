"""
Scraper v5.1 - Réplica Exacta de RPA Original (Playwright Mirroring)
"""

import asyncio
import io
import re
import datetime
import logging
import concurrent.futures
from dataclasses import dataclass
from typing import Optional

from playwright.async_api import async_playwright, Page, BrowserContext, TimeoutError as PlaywrightTimeout
from ..shared.session_helper import MiPlanillaSession

logger = logging.getLogger(__name__)

PORTAL_URL = "https://independientes2.miplanilla.com"
PRINCIPAL_URL = f"{PORTAL_URL}/PrivadoIndependientes/Principal?omitiractdatos=true"
ADMIN_URL = f"{PORTAL_URL}/PrivadoIndependientes/Planilla/AdministrarPlanillas?omitiractdatos=true"
TIMEOUT_MS = 15_000
TIMEOUT_LONG_MS = 60_000

@dataclass
class ScraperResult:
    success: bool
    usuario: str
    planilla_id: Optional[str] = None
    radicado: Optional[str] = None
    fecha: Optional[str] = None
    total_pagar: Optional[str] = None
    error: Optional[str] = None
    duracion_seg: Optional[float] = None

def log(msg: str, usuario: str = ""):
    prefix = f"[SCRAPER v5.1 {usuario}] " if usuario else "[SCRAPER] "
    logger.info(prefix + msg)
    print(prefix + msg, flush=True)

# ─── AGGRESSIVE CLEANER ───

async def _limpiar_rpa(page: Page):
    """Limpia modales y backdrops tal como lo haría el RPA antes de cada acción."""
    try:
        await page.evaluate("""() => {
            document.querySelectorAll('.modal-backdrop, .modal-shadow, #pop-alert').forEach(el => el.remove());
            document.body.classList.remove('modal-open');
        }""")
        for _ in range(2):
            btn = page.locator('button.close, [data-dismiss="modal"], .close-modal, button:has-text("Omitir")').filter(visible=True).first
            if await btn.count() > 0:
                await btn.click(timeout=1000)
                await asyncio.sleep(0.5)
    except: pass

# ─── FASE 1: GENERACIÓN (Pasos 1-4) ───

async def _fase_generacion_rpa(page: Page, usuario: str) -> bool:
    log("Iniciando Fase 1: Generación desde Dashboard...", usuario)
    await page.goto(PRINCIPAL_URL, wait_until="domcontentloaded")
    await _limpiar_rpa(page)
    
    # Paso 1: Click btn-dashboard-generar-planilla
    log("Paso 1: Click btn-dashboard-generar-planilla", usuario)
    btn_gen = page.locator('a.btn-dashboard-generar-planilla').first
    await btn_gen.wait_for(state="visible", timeout=TIMEOUT_MS)
    await btn_gen.click()

    # Paso 2: Wait for div-tipo-generacion
    log("Paso 2: Wait for #div-tipo-generacion (attached)", usuario)
    # Cambiamos a attached porque a veces Playwright lo ve hidden aunque esté ahí
    await page.wait_for_selector('#div-tipo-generacion', state="attached", timeout=TIMEOUT_MS)
    
    # Paso 3: Run JS forEach -> Click opción (Replica exacta lógica RPA)
    log("Paso 3: Click opción de generación (Tipo I / Propios aportes)", usuario)
    await page.evaluate("""() => {
        // Intentar clic directo en el label que el usuario identificó
        const lblI = document.querySelector('#lbl-planilla-I') || document.querySelector('label[for="I"]');
        if (lblI) { lblI.click(); return; }
        
        const opciones = document.querySelectorAll('.card-body-generacion-planilla, label.btn-primary');
        for (const op of opciones) {
            if (op.textContent.includes('propios aportes') || op.textContent.includes('Marzo de 2026')) {
                op.click(); return;
            }
        }
    }""")
    await asyncio.sleep(1)

    # Paso 3.5: Click #btnGenerarPlanilla
    log("Paso 3.5: Click #btnGenerarPlanilla", usuario)
    btn_final = page.locator('#btnGenerarPlanilla, button:has-text("Generar Planilla")').first
    await btn_final.wait_for(state="visible", timeout=TIMEOUT_MS)
    await btn_final.click()

    # Paso 4: Race condition - Wait for icon-ok OR Paga aquí
    log("Paso 4: Esperando confirmación de éxito O botón de pago...", usuario)
    try:
        # En Python 3.11+ (y especialmente 3.14) debemos crear Tasks explícitas antes de asyncio.wait
        t1 = asyncio.create_task(page.wait_for_selector('i.icon-ok-circled, .icon-ok-circled', state="visible"))
        t2 = asyncio.create_task(page.wait_for_selector('a.btn-primary[id^="Pago_"]', state="visible"))
        
        done, pending = await asyncio.wait(
            [t1, t2], 
            timeout=25000, 
            return_when=asyncio.FIRST_COMPLETED
        )
        
        # Limpiar tareas pendientes
        for t in pending:
            t.cancel()
            
        if await page.is_visible('a.btn-primary[id^="Pago_"]'):
            log("¡Botón de pago detectado directamente! Saltando a Fase de Pago...", usuario)
            return True
        
        log("Generación exitosa confirmada visualmente (icon-ok).", usuario)
        return True
    except Exception as e:
        log(f"No se detectó confirmación visual inmediata: {e}. Verificando tabla...", usuario)
        return False

# ─── FASE 2: CORRECCIÓN (Pasos 5-7) ───

async def _fase_correccion_rpa(page: Page, usuario: str) -> bool:
    log("Iniciando Fase 2: Corrección y Omitir Sugerencias...", usuario)
    
    # NUEVO: Si estamos en el grid (AdministrarPlanillas) y vemos un botón de "Validar",
    # significa que la planilla ya existe pero requiere intervención.
    validar_btn = page.locator('a.btn:has-text("Validar"), a.btn-primary:has-text("Validar")').first
    if await validar_btn.count() > 0:
        log("Botón 'Validar' detectado. Entrando a flujo de validación...", usuario)
        await validar_btn.click()
        await page.wait_for_load_state("domcontentloaded")
        await _limpiar_rpa(page)

    # Pasos 5 & 6: Click 'Corregir errores' y 'Omitir sugerencias'
    # Usamos forEach como el RPA original
    log("Pasos 5 & 6: Corregir y Omitir (JS logic)", usuario)
    await page.evaluate("""() => {
        const btns = document.querySelectorAll('button, a.btn');
        btns.forEach(b => {
            const txt = b.textContent.trim().toLowerCase();
            if (txt.includes('corregir errores')) b.click();
            if (txt.includes('omitir sugerencias')) b.click();
            if (txt.includes('confirmar sugerencia')) b.click();
            if (txt.includes('omitir')) b.click();
            if (txt.includes('continuar')) b.click();
        });
    }""")
    await asyncio.sleep(3)

    # Paso 7: Reload Page para ver si ya aparece el botón de pago
    log("Paso 7: page.reload()", usuario)
    await page.reload(wait_until="domcontentloaded")
    return True

# ─── FASE 3: PAGO (Pasos 8-12) ───

async def _fase_pago_rpa(page: Page, usuario: str) -> Optional[dict]:
    log("Iniciando Fase 3: Pago Físico...", usuario)
    
    # Paso 8: Wait for AdministrarPlanillas table
    log("Paso 8: Wait for AdministrarPlanillas table", usuario)
    try:
        await page.goto(ADMIN_URL, wait_until="domcontentloaded", timeout=TIMEOUT_LONG_MS)
        await _limpiar_rpa(page)
        # Esperamos el botón de pago directamente o el texto de la tabla (Basado en captura)
        log("Esperando botón de pago en tabla...", usuario)
        selector_pago_asist = 'a.btn-primary[id^="Pago_"], a:has-text("Paga aquí"), h4:has-text("disponibles para pago")'
        await page.wait_for_selector(selector_pago_asist, state="visible", timeout=30000)
    except Exception as e:
        log(f"Error cargando tabla de administración: {e}. Tomando captura...", usuario)
        await page.screenshot(path=f"archivos/scraper/error_pago_tabla_{usuario}.png")
        return None
    
    # Paso 9: Run JS: click 'Paga aquí' (con dispatch para evitar bloqueos)
    log("Paso 9: Click 'Paga aquí'", usuario)
    selector_pago = 'a.btn-primary[id^="Pago_"], a:has-text("Paga aquí")'
    try:
        btn_pagar = page.locator(selector_pago).first
        await btn_pagar.wait_for(state="visible", timeout=TIMEOUT_MS)
        
        # Extraer IDs antes de pagar
        info = await page.evaluate("""() => {
            const btn = document.querySelector('a.btn-primary[id^="Pago_"]');
            return btn ? { 
                id: btn.getAttribute('data-idplanilla'), 
                rad: btn.id.replace('Pago_', ''),
                date: btn.getAttribute('data-date')
            } : null;
        }""")
        
        await btn_pagar.dispatch_event("click")
        await asyncio.sleep(4)
    except Exception as e:
        log(f"Error en paso 9 (Pago): {e}", usuario)
        return None

    # Paso 10: Wait for btn-resumen-metodo-pago
    log("Paso 10: Wait for .btn-resumen-seleccionar-metodo-pago", usuario)
    selector_metodo = '.btn-resumen-seleccionar-metodo-pago, button:has-text("Seleccionar método de pago")'
    await page.wait_for_selector(selector_metodo, state="visible", timeout=TIMEOUT_LONG_MS)
    await page.click(selector_metodo)

    # Paso 11: Run JS: click a[data-pago=asistido]
    log("Paso 11: Click Pago Asistido (Físico)", usuario)
    await page.wait_for_selector('a[data-pago="asistido"]', state="visible", timeout=TIMEOUT_MS)
    await page.click('a[data-pago="asistido"]')

    # Paso 12: Wait for btn.btn-default (Resumen final)
    log("Paso 12: Esperando botón imprimir (Resumen alcanzado)", usuario)
    try:
        await page.wait_for_selector('a.btn.btn-default, #btnGenerarPdf, .text-center strong', timeout=TIMEOUT_LONG_MS)
        
        # Extraer total final
        total = await page.evaluate("""() => {
            const elements = document.querySelectorAll('strong');
            for (const el of elements) {
                if (el.textContent.includes('$')) return el.textContent.trim().replace('$ ', '').replace(/\\./g, '');
            }
            return '0';
        }""")
        
        await page.screenshot(path=f"archivos/scraper/resumen_rpa_{usuario}.png")
        return {
            "planilla_id": info["id"] if info else None,
            "radicado": info["rad"] if info else "0",
            "fecha": info["date"] if info else None,
            "total_pagar": total
        }
    except:
        log("Fallo al llegar al resumen final", usuario)
        return None


# ─── ORQUESTRACIÓN ───

async def _flujo_playwright(session: MiPlanillaSession, usuario: str, clave: str, headless: bool) -> ScraperResult:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless, args=['--disable-gpu', '--no-sandbox'])
        context = await browser.new_context(viewport={'width': 1280, 'height': 800})
        
        # Inyectar sesión httpx (Handoff)
        cookies = []
        for c in session.client.cookies.jar:
            cookies.append({
                "name": c.name, "value": c.value, 
                "domain": c.domain or "independientes2.miplanilla.com", "path": c.path or "/",
                "expires": c.expires or -1, "secure": c.secure or False, "sameSite": "Lax"
            })
        await context.add_cookies(cookies)
        
        page = await context.new_page()
        inicio = datetime.datetime.now()
        
        try:
            # 1. Verificar si ya hay planilla para pagar
            await page.goto(ADMIN_URL, wait_until="domcontentloaded")
            if not await page.is_visible('a.btn-primary[id^="Pago_"]'):
                log("No hay planilla lista, iniciando Fase de Generación...", usuario)
                if not await _fase_generacion_rpa(page, usuario):
                    # Podría ser que ya está generada pero hay que corregirla
                    log("Verificando si requiere corrección...", usuario)
            
            # 2. Corrección (siempre intentamos por si acaso)
            await _fase_correccion_rpa(page, usuario)
            
            # 3. Pago
            data = await _fase_pago_rpa(page, usuario)
            
            await browser.close()
            if data:
                return ScraperResult(
                    success=True, usuario=usuario, 
                    planilla_id=data["planilla_id"], radicado=data["radicado"], 
                    fecha=data["fecha"], total_pagar=data["total_pagar"]
                )
            return ScraperResult(success=False, usuario=usuario, error="No se completó el flujo RPA")
            
        except Exception as e:
            log(f"Falla crítica en réplica RPA: {e}", usuario)
            await browser.close()
            return ScraperResult(success=False, usuario=usuario, error=str(e))

async def reprocesar_con_scraper(usuario: str, clave: str, headless: bool = True) -> ScraperResult:
    inicio = datetime.datetime.now()
    session = MiPlanillaSession(usuario, clave)
    try:
        if not await session.login(): return ScraperResult(success=False, usuario=usuario, error="Login API fallido")
        
        def _run(): return asyncio.run(_flujo_playwright(session, usuario, clave, headless))
        
        loop = asyncio.get_event_loop()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            res = await loop.run_in_executor(executor, _run)
            
        res.duracion_seg = (datetime.datetime.now() - inicio).total_seconds()
        return res
    finally:
        await session.close()

async def reprocesar_lote_scraper(registros: list[dict], max_concurrencia: int = 3, headless: bool = True) -> list[ScraperResult]:
    semaphore = asyncio.Semaphore(min(max_concurrencia, 3))
    async def procesar_uno(r: dict) -> ScraperResult:
        async with semaphore: return await reprocesar_con_scraper(r["usuario"], r["clave"], headless)
    return list(await asyncio.gather(*[procesar_uno(r) for r in registros]))


async def reprocesar_lote_desde_excel(
    file_content: bytes,
    filename: str,
    max_concurrencia: int = 3,
    headless: bool = True,
) -> dict:
    """
    Lee un archivo XLSX/CSV con columnas USUARIO y CLAVE (o similares),
    ejecuta el scraper para cada fila y genera un reporte Excel con los resultados.
    Retorna metadata del reporte generado.
    """
    import pandas as pd
    import os
    import time
    from app.core.config import settings
    from app.core.logger import log_event

    # ── Leer archivo ──────────────────────────────────────────────────
    file_ext = os.path.splitext(filename)[1].lower()
    try:
        if file_ext in (".xlsx", ".xls"):
            df = pd.read_excel(io.BytesIO(file_content))
        else:
            df = pd.read_csv(io.StringIO(file_content.decode("utf-8")))
    except Exception as e:
        raise ValueError(f"Error leyendo el archivo: {e}")

    if df.empty:
        raise ValueError("El archivo está vacío.")

    # ── Mapeo flexible de columnas ────────────────────────────────────
    def find_col(df, names):
        for n in names:
            for c in df.columns:
                if c.strip().lower() == n.lower():
                    return c
        return None

    col_usuario = find_col(df, ["usuario", "USUARIO", "CEDULA", "IDENTIFICACION"])
    col_clave   = find_col(df, ["clave", "CLAVE", "CONTRASEÑA", "PASSWORD", "PASS"])

    if not col_usuario or not col_clave:
        raise ValueError("No se encontraron las columnas USUARIO (o CEDULA) y CLAVE (o CONTRASEÑA).")

    registros = [
        {"usuario": str(row[col_usuario]).strip(), "clave": str(row[col_clave]).strip()}
        for _, row in df.iterrows()
    ]

    log_event(f"DEBUG Scraper Excel: {len(registros)} registros leídos de {filename}")

    # ── Procesar con el scraper ───────────────────────────────────────
    resultados: list[ScraperResult] = await reprocesar_lote_scraper(
        registros=registros,
        max_concurrencia=max_concurrencia,
        headless=headless,
    )

    # ── Generar reporte Excel ─────────────────────────────────────────
    rows_reporte = []
    for r in resultados:
        rows_reporte.append({
            "USUARIO":       r.usuario,
            "ESTADO":        "Exitoso" if r.success else "Fallido",
            "PLANILLA_ID":   r.planilla_id or "",
            "RADICADO":      r.radicado or "",
            "FECHA":         r.fecha or "",
            "TOTAL_PAGAR":   r.total_pagar or "",
            "ERROR":         r.error or "",
            "DURACION_SEG":  round(r.duracion_seg, 2) if r.duracion_seg else "",
        })

    df_out = pd.DataFrame(rows_reporte)
    timestamp    = int(time.time())
    base_name    = os.path.splitext(filename)[0]
    out_filename = f"scraper_resultado_{timestamp}_{base_name}.xlsx"
    out_path     = os.path.join(settings.ARCHIVOS_DIR, out_filename)
    df_out.to_excel(out_path, index=False)

    exitosos = sum(1 for r in resultados if r.success)
    fallidos  = len(resultados) - exitosos

    log_event(f"DEBUG Scraper Excel: Reporte generado -> {out_filename} | Exitosos={exitosos} Fallidos={fallidos}")

    return {
        "total":      len(resultados),
        "exitosos":   exitosos,
        "fallidos":   fallidos,
        "reporte_url": f"/archivos/{out_filename}",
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

