# Alegra Cofounder

Asistente AI de back-office para **Alegra (Colombia)**: consulta cartera, ventas, stock y clientes; propone facturas/pagos con **aprobación humana** antes de escribir en Alegra.

Repo: [jupabego97/alegra-cofounder](https://github.com/jupabego97/alegra-cofounder)

## Seguridad (importante)

Las API keys **nunca** van al frontend, al HTML, ni al repositorio.

| Secreto | Dónde vive | Qué NO es |
|---|---|---|
| `OPENAI_API_KEY` | Solo env del servidor / Railway | No es el token de login |
| `ALEGRA_TOKEN` | Solo env del servidor / Railway | No se envía al navegador |
| `APP_ACCESS_TOKEN` | Env + login de usuarios | Token para entrar a la app |
| `SECRET_KEY` | Env | Firma cookies HttpOnly |

Medidas incluidas:

- `SecretStr` en configuración (no se imprimen en logs/repr)
- Login con `APP_ACCESS_TOKEN` + cookie firmada HttpOnly
- Rate limiting por IP
- Headers de seguridad (`X-Frame-Options`, `nosniff`, `no-store`, …)
- Swagger/OpenAPI deshabilitados
- Redacción de secretos en errores
- `.env` en `.gitignore`; solo se versiona `.env.example` vacío
- Escrituras a Alegra requieren aprobación en UI

> En producción pública **debes** definir `APP_ACCESS_TOKEN` y `SECRET_KEY`.

## Stack

- FastAPI + chat web
- OpenAI (tool calling)
- API REST Alegra
- SQLite local / PostgreSQL en Railway

## MVP

| Capacidad | Detalle |
|---|---|
| Chat web | Conversación en español |
| Cartera vencida | Facturas abiertas vencidas |
| Briefing / ventas / stock | Consultas a Alegra |
| Crear factura / pago | Propuesta → Aprobar / Rechazar |

No timbra DIAN automáticamente. Tú eres responsable de compliance.

## Desarrollo local

```bash
cd alegra-cofounder
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Completa `.env` (archivo local, no se sube a git):

```env
OPENAI_API_KEY=...
ALEGRA_EMAIL=...
ALEGRA_TOKEN=...
APP_ACCESS_TOKEN=elige-un-token-largo-para-entrar
SECRET_KEY=otra-cadena-larga-aleatoria
ENVIRONMENT=development
```

```bash
python run.py
```

Abre http://localhost:8000 — si hay `APP_ACCESS_TOKEN`, primero verás `/login`.

## Railway

1. Conecta este repo en Railway.
2. En **Settings → Deploy**, el Start Command debe ser exactamente:
   ```
   python start.py
   ```
   Si ves `uvicorn ... --port ${PORT:-8000}`, **bórralo** (es un override viejo) o reemplázalo por `python start.py`.
3. Variables (Settings → Variables), **nunca** en el código:

| Variable | Requerida |
|---|---|
| `OPENAI_API_KEY` | Sí |
| `ALEGRA_EMAIL` | Sí |
| `ALEGRA_TOKEN` | Sí |
| `APP_ACCESS_TOKEN` | Sí (prod) |
| `SECRET_KEY` | Sí (prod) |
| `ENVIRONMENT` | `production` |
| `DATABASE_URL` | Si usas Postgres |

3. Generate Domain → `/health` debe responder `{"status":"ok",...}`.

## API

Con acceso (cookie de login o header `X-App-Token: <APP_ACCESS_TOKEN>`):

```http
POST /api/chat
POST /api/actions/{id}/resolve
```

Público: `GET /health`, `GET|POST /login`.

## Estructura

```
app/
  agent/      # OpenAI + tools
  api/        # chat, auth, health
  services/   # Alegra client + approvals
  security.py # redacción de secretos
  auth.py     # gate + rate limit
  static/ templates/
```
