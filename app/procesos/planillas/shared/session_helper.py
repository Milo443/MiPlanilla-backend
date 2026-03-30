import httpx
import re
from fastapi import HTTPException
from app.core.config import settings

class MiPlanillaSession:
    def __init__(self, usuario: str = None, clave: str = None):
        self.base_url = settings.MI_PLANILLA_BASE_URL
        self.public_url = settings.MI_PLANILLA_PUBLIC_URL
        self.client = httpx.AsyncClient(follow_redirects=True, timeout=30.0)
        self.usuario = usuario or settings.DEFAULT_USUARIO
        self.clave = clave or settings.DEFAULT_CLAVE
        self.csrf_token = None

    async def login(self):
        # 1. Access index to get CSRF token
        response = await self.client.get(self.public_url)
        if response.status_code != 200:
            raise HTTPException(status_code=500, detail="Error accediendo a MiPlanilla para pre-login")
        
        token_match = re.search(r'name="__RequestVerificationToken" type="hidden" value="([^"]+)"', response.text)
        if not token_match:
            raise HTTPException(status_code=500, detail="No se pudo encontrar el token CSRF")
        
        self.csrf_token = token_match.group(1)
        
        # 2. Perform Login
        login_data = {
            "__RequestVerificationToken": self.csrf_token,
            "usuario": self.usuario,
            "clave": self.clave,
            "MPuser": "",
            "UserName": "",
            "UserPass": ""
        }
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": self.public_url
        }
        
        response = await self.client.post(self.public_url, data=login_data, headers=headers)
        
        # Some users hit /CambioClave or /Dashboard after login — navigate to internal area to confirm session
        final_url = str(response.url)
        if "CambioClave" in final_url or "Dashboard" in final_url or "IndexIndependientes" in final_url:
            # Navigate directly to the generation page to confirm the session is active
            resp_check = await self.client.get(f"{self.base_url}/PrivadoIndependientes/Planilla/GenerarPlanilla")
            check_url = str(resp_check.url)
            if "IndexIndependientes" in check_url or "login" in check_url.lower():
                raise HTTPException(status_code=401, detail="Fallo en la autenticación con MiPlanilla")
        elif "IndexIndependientes" in final_url:
            raise HTTPException(status_code=401, detail="Login fallido: credenciales inválidas")
        
        return True

    async def get_planillas_api(self):
        """
        Consulta la API JSON interna de MiPlanilla para obtener planillas listas para pagar.
        """
        try:
            resp = await self.client.post(
                f"{self.base_url}/PrivadoIndependientes/PlanillaAPI/__KtlmXAfi5CvdI4",
                json={"pagina": 1},
                headers={"x-requested-with": "XMLHttpRequest", "Content-Type": "application/json; charset=UTF-8"}
            )
            if resp.status_code == 200:
                data = resp.json()
                return data.get("Datos", {}).get("Datos", [])
        except Exception:
            pass
        return []

    async def close(self):
        await self.client.aclose()
