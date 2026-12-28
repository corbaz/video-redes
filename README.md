# 📹 Multi-Platform Video Downloader

## 🌟 Plataformas Soportadas

✅ **Instagram** - Posts, Reels, Stories y Videos Privados (cookies + proxy de embeds)  
✅ **LinkedIn** - Videos de posts y Galerías de imágenes (descarga secuencial)  
✅ **X (Twitter)** - Videos de tweets (alta calidad garantizada)  
✅ **TikTok** - Videos sin marca de agua  
✅ **Facebook** - Videos públicos, Reels, enlaces `share/v/` (múltiples fallbacks) e historias (`/stories/` o `share/` que apunta a una historia, vía navegador headless con la cookie de Facebook)  
✅ **YouTube** - Videos y Shorts (Calidad Optimizada hasta 1080p + Audio)  
✅ **Pinterest** - Videos e Imágenes (Pin original)  
✅ **Twitch** - Clips y VODs  
✅ **Threads** - Videos de posts (vía navegador headless en el backend residencial)  

---

## 🏗️ Arquitectura híbrida (Railway + backend residencial)

Es **un solo código** (este repo). GitHub lo guarda; corre en dos lugares a la vez:

```
        Usuarios (celular / web)
                │
                ▼
   Railway (nube, URL pública fija)  ── contenido público → lo baja directo
                │
                │ contenido con login (Instagram/Facebook) o Threads
                ▼
   Tu PC (backend residencial, conectada a Railway)
     IP de casa + cookie de Meta + navegador (Playwright)
```

**Por qué:** Meta (Instagram/Facebook/Threads) bloquea las IPs de datacenter como la de Railway (HTTP 400 aunque la cookie sea válida). El pedido tiene que salir de una **IP residencial**. Entonces:

- **Railway** es la única URL pública, siempre online. Sirve todo el contenido público (YouTube, TikTok, X, Pinterest, Twitch, LinkedIn, reels públicos).
- Cuando un contenido exige login **o es de Threads**, Railway **se lo pasa a tu PC**, que está conectada esperando links. Tu PC lo resuelve con IP residencial + cookie y devuelve el resultado. Transparente para el usuario.
- Si tu PC está apagada: lo público sigue andando; lo de login/Threads no, hasta que la prendas.

Componentes:
- `src/common/home_link.py` — en Railway: guarda los links pendientes y se los entrega a tu PC. `handle_extract` lo usa cuando el resultado trae `needs_remote` o exige login.
- `src/server.py` — `/api/home/next` (tu PC pregunta si hay un link) y `/api/home/result` (manda la respuesta), protegidos por `ADMIN_SECRET`.
- `home_tunnel.py` — corre en tu PC: se conecta con Railway, resuelve cada link con la app local y vuelve a conectarse solo si se corta. La conexión siempre la abre tu PC, así que no tiene una dirección pública.
- `tunnel.bat` — un clic: levanta la app local + `home_tunnel.py`.
- Playwright NO está en `requirements.txt` (Railway no lo instala); tu venv local sí lo tiene → por eso Threads corre solo en tu PC.

---

## 🚀 Características Principales

- **UI/UX Unificada**: Misma experiencia para todas las plataformas desde una sola interfaz.
- **Calidad Optimizada**:
  - YouTube: Selección inteligente de video (1080p/720p) + audio fusionado.
  - X/Twitter: Enrutamiento especial para evitar errores 403.
  - Instagram: Soporte para historias y cuentas privadas (usando cookies del navegador).
- **Descargas Inteligentes**:
  - LinkedIn: Detecta si es video o galería. Si es galería, descarga imágenes secuencialmente (img-1, img-2...).
  - Archivos ZIP: Empaquetado automático para descargas múltiples.
- **Nombres de Archivo Unificados**: Todas las descargas siguen el formato `plataforma_titulo_aa-mm-dd_hh-mm-ss.ext` con hora de Buenos Aires, así dos descargas no se pisan (ej. `instagram_Mar_del_Plata_Drone_26-07-02_14-35-08.mp4`). Generado por `buildFilename()` en `src/common/card.js`.
- **Compartir liviano**: el botón **Compartir** prepara un MP4 H.264 de hasta 720p y unos 1000 kb/s, compatible con las redes y por debajo de los 50 MB que admite Chrome. **Descargar** sigue bajando la mejor calidad. Los videos de más de unos 13 minutos no se convierten; si además superan los 50 MB, se descargan y la web avisa el motivo. Detalle en [Compartir en redes](#-compartir-en-redes).
- **Autenticación con Cookies (Instagram)**: Soporte para archivo de cookies Netscape en `cookies/www.instagram.com_cookies.txt` (o variable de entorno `INSTAGRAM_COOKIES_FILE`). Necesario porque Instagram exige login para la mayoría de los reels. Exportar con la extensión "Get cookies.txt LOCALLY". El directorio `cookies/` está en `.gitignore`.
- **Interfaz Responsiva**: Diseño moderno, adaptable a móviles y escritorio.
- **Logging Detallado**: Información completa de resolución, bitrate y errores en consola.
- **API REST Local**: Endpoints para validación y extracción, listos para integración.

---

## 📁 Estructura del Proyecto

```bash
c:\www\video-redes\
├── src/
│   ├── server.py                 # Servidor principal (Entry Point)
│   ├── common/                   # Recursos compartidos
│   │   ├── card.js               # Tarjeta de video + buildFilename()
│   │   ├── ytdlp_cmd.py          # Resolución del ejecutable yt-dlp (venv/PATH/módulo)
│   │   ├── cookies_util.py       # Combina todos los .txt de cookies/ en uno
│   │   ├── share_video.py        # Versión liviana (720p H.264) para compartir en redes
│   │   ├── url_guard.py          # Valida el host real antes de abrir un link con el navegador
│   │   └── style.css             # Estilos globales
│   ├── youtube/                  # Módulo YouTube
│   │   ├── youtube_extractor.py  # Extracción de videos/shorts
│   │   └── youtube.js            # Lógica de presentación
│   ├── instagram/                # Módulo Instagram
│   │   ├── insta_extractor.py    # Extracción con soporte cookies
│   │   └── insta.js              # Lógica de presentación
│   ├── tiktok/                   # Módulo TikTok
│   │   ├── tiktok_extractor.py   # Extracción con yt-dlp
│   │   └── tiktok.js             # Lógica de presentación
│   ├── facebook/                 # Módulo Facebook
│   │   ├── facebook_extractor.py # Extracción con fallbacks
│   │   ├── facebook_story.py     # Historias: Playwright + progressive_urls
│   │   └── facebook.js           # Lógica de presentación
│   ├── linkedin/                 # Módulo LinkedIn
│   │   ├── linkedin_extractor.py # Videos + galerías + PDFs
│   │   └── linkedin.js           # Lógica de presentación
│   ├── x/                        # Módulo X (Twitter)
│   │   ├── x_extractor.py        # Extracción de tweets
│   │   └── x.js                  # Lógica de presentación
│   ├── pinterest/                # Módulo Pinterest
│   │   ├── pinterest_extractor.py
│   │   └── pinterest.js
│   ├── twitch/                   # Módulo Twitch
│   │   ├── twitch_extractor.py
│   │   └── twitch.js
│   └── threads/                  # Módulo Threads (navegador headless)
│       ├── threads_extractor.py  # Playwright + intercepción de GraphQL
│       └── threads.js
├── tests/
│   ├── routing_checks.py         # Tests del enrutado + diagnóstico de errores YouTube
│   ├── facebook_story_checks.py  # Tests de detección/extracción de historias de Facebook
│   ├── threads_checks.py         # Tests de validación de links de Threads
│   ├── home_tunnel_checks.py     # Tests del programa de la PC contra el servidor real
│   ├── home_link_checks.py       # Tests del lado de Railway: links pendientes y clave
│   ├── share_video_checks.py     # Tests de la versión liviana para compartir
│   ├── stop_tunnel_checks.py     # Tests del apagado del túnel (procesos de prueba)
│   └── tunnel_tray_checks.py     # Tests del ícono junto al reloj (túnel de prueba)
├── scripts/
│   ├── stop-tunnel.ps1           # Cierra solo el túnel y la app de este proyecto
│   ├── tunnel-tray.ps1           # Ícono junto al reloj: enciende y apaga con el clic derecho
│   └── hooks/pre-commit          # Hook que estampa la versión (copiar a .git/hooks/)
├── mobile/                       # App Android (cáscara Capacitor sobre la URL de Railway)
│   ├── capacitor.config.json     # server.url apunta a Railway → la web no requiere recompilar
│   ├── build-apk.bat             # Genera el APK de debug
│   ├── android/                  # Proyecto Gradle (versionado como respaldo)
│   └── RedesDownloader-debug.apk # APK distribuible (versionado)
├── cookies/                      # (no versionado) *.txt de la extensión; se combinan solos
├── home_tunnel.py                # Backend residencial: conecta tu PC con Railway
├── tunnel.bat                    # Un clic: app local + túnel (para usar tu PC de backend)
├── tunnel-status.bat             # Muestra si la app y el túnel están andando
├── tunnel-off.bat                # Apaga la app y el túnel, y avisa si no pudo
├── video-redes.ico               # Ícono del acceso directo para encender
├── video-redes-off.ico           # Ícono del acceso directo para apagar
├── index.html                    # Frontend principal
├── p.ps1                         # Script de inicio rápido (PowerShell)
├── p.bat                         # Script de inicio rápido (CMD, activa .venv)
├── Procfile                      # Configuración para despliegue
├── requirements.txt              # Dependencias (Playwright NO está: queda fuera de Railway)
├── runtime.txt                   # Versión de Python
└── README.md                     # Esta documentación
```

---

## 🏗️ Arquitectura del Sistema

### Stack Tecnológico

| Capa | Componente | Propósito |
|------|------------|-----------|
| **Backend** | Python 3.11+ | Lenguaje principal del servidor |
| **Backend** | http.server + socketserver | Servidor HTTP embebido con multithreading |
| **Backend** | yt-dlp | Biblioteca principal para extracción de videos |
| **Backend** | imageio-ffmpeg | Gestión de FFmpeg para procesamiento de video |
| **Backend** | requests | Cliente HTTP para scraping y proxy |
| **Backend** | threading | Manejo de descargas en segundo plano |
| **Frontend** | HTML5 + CSS3 | Estructura y estilos modernos |
| **Frontend** | Vanilla JavaScript | Lógica de cliente (ES6+) |
| **Frontend** | SweetAlert2 | Modales y notificaciones |
| **Frontend** | Hls.js | Reproducción de videos HLS (m3u8) |

### Diagrama de Arquitectura

```mermaid
flowchart TB
    subgraph Cliente
        UI[index.html + JavaScript]
        SWEET[SweetAlert2]
        HLS[Hls.js]
    end
    
    subgraph Servidor
        HTTP[ThreadedHTTPServer]
        API[API Endpoints]
        TASK[Task Manager]
    end
    
    subgraph Extractores
        YT[YouTube]
        IG[Instagram]
        TT[TikTok]
        FB[Facebook]
        LI[LinkedIn]
        X[X/Twitter]
        PI[Pinterest]
        TW[Twitch]
    end
    
    subgraph Core
        YTDLP[yt-dlp]
        FFMPEG[FFmpeg]
        REQ[requests]
    end
    
    UI --> HTTP
    HTTP --> API
    API --> TASK
    API --> Extractores
    Extractores --> YTDLP
    TASK --> YTDLP
    YTDLP --> FFMPEG
```

### Flujo de Descarga

```mermaid
sequenceDiagram
    participant U as Usuario
    participant B as Browser
    participant S as Servidor
    participant Y as yt-dlp
    participant F as FFmpeg

    U->>B: Pegar URL
    B->>S: POST /api/validate
    S-->>B: URL válida ✓
    B->>S: POST /api/extract
    S->>Y: Extraer info
    Y-->>S: Metadatos + formatos
    S-->>B: JSON: preview_url + download_target{url, mode}
    B->>B: Renderizar tarjeta (usa preview_url)
    U->>B: Click en "Descargar"
    B->>S: GET /api/download_start (manda download_target)
    S->>S: Crear thread
    alt mode = source
        S->>Y: Descargar desde URL original
        Y->>F: Fusionar pistas separadas (si las hay)
        F-->>S: MP4 con audio ✓
    else mode = direct
        S->>S: Descarga progresiva del CDN
    else mode = gallery
        S->>S: Empaquetar en ZIP
    end
    opt Botón "Compartir" (share=1)
        S->>F: Aligerar a 720p H.264
        F-->>S: MP4 liviano (o el original si no se pudo)
    end
    loop Progreso
        B->>S: GET /api/download_status
        S-->>B: {progress: 45%}
    end
    S-->>B: Redirigir a archivo
    B->>U: Iniciar descarga
```

---

## 🔌 API Endpoints

### GET Endpoints

| Endpoint | Descripción |
|----------|-------------|
| `/` | Servir index.html |
| `/api/download_start?url=...&filename=...` | Iniciar tarea de descarga (con `share=1` entrega la versión liviana para compartir) |
| `/api/download_cancel?id=task_id` | Cancelar descarga |
| `/api/download_status?id=task_id` | Consultar estado: `starting`, `downloading`, `processing`, `compressing` (aligerando para compartir), `completed`, `error` o `cancelled` |
| `/api/download_file?id=task_id` | Descargar archivo completado (`&inline=1` lo sirve para reproducir en vez de bajar; soporta Range/206 para adelantar) |
| `/api/download?url=...&filename=...` | Descarga directa legacy |
| `/admin/cookies` | Panel para adjuntar los `.txt` de cookies de cualquier red o pegar la de Instagram (requiere ADMIN_SECRET) |

### POST Endpoints

| Endpoint | Descripción |
|----------|-------------|
| `/api/validate` | Validar formato de URL |
| `/api/extract` | Extraer información de video |
| `/api/admin/cookies` | Guardar cookies: `files` = [{name, content}] con el nombre del export, y/o `cookies` (texto de Instagram). Requiere `secret` = ADMIN_SECRET |

### Ejemplo de Respuesta (extract)

```json
{
  "success": true,
  "title": "Video Title",
  "uploader": "Channel Name",
  "thumbnail": "https://...",
  "preview_url": "https://...mp4",
  "download_target": {
    "url": "https://www.youtube.com/watch?v=...",
    "mode": "source"
  },
  "video_url": "https://...mp4",
  "video_quality": "1080p",
  "duration": 120,
  "filesize": "50.5 MB",
  "platform": "YouTube"
}
```

**`preview_url` vs `download_target` (importante):** son dos cosas distintas a
propósito. `preview_url` es la rendición del CDN que se usa para *previsualizar*
en la tarjeta; `download_target` es lo que se *descarga*. Confundirlos es lo que
producía videos mudos: si se descargaba la rendición del CDN tal cual, en las
plataformas que sirven video y audio como pistas separadas el archivo salía sin
sonido.

| `mode` | Qué hace | Cuándo |
|--------|----------|--------|
| `source` | Pasa la URL original a yt-dlp: si hay pistas separadas las fusiona con FFmpeg; si ya viene muxeado lo deja intacto | YouTube, TikTok, Twitch, Facebook (cuando yt-dlp resuelve) |
| `direct` | Descarga progresiva directa del CDN/servicio externo | Fallbacks manuales, fdown, getmyfb, CDN ya muxeado |
| `gallery` | Lista de URLs empaquetada en ZIP | LinkedIn/Pinterest con galerías de imágenes |

El frontend normaliza siempre vía `normalizeDownloadTarget()` /
`getDownloadTarget()` en `src/common/card.js`, que además acepta el formato
viejo (`original_url` suelto) para no romper respuestas previas.

---

## 🛡️ Seguridad

| Protección | Descripción |
|------------|-------------|
| **SSRF Protection** | Validación de protocolo (solo http/https) |
| **Navegador restringido** | Las historias de Facebook y Threads solo se abren con Playwright si el host real de la URL es de esa red (`src/common/url_guard.py`) |
| **Path Traversal** | Validación de rutas con `commonpath` |
| **Hostname Blocklist** | Bloqueo de IPs privadas locales |
| **CORS** | Headers configurables por origen |

---

## 💾 Instalación y Uso Local

### 1. Prerrequisitos

* **Python 3.11+**: Asegúrate de tener Python instalado y agregado al PATH.
* **FFmpeg**: Necesario para unir video y audio en alta calidad.
  * *Windows*: Descargar de [ffmpeg.org](https://ffmpeg.org/download.html) y agregar `bin` al PATH.

### 2. Configuración Inicial

```powershell
# Clonar/Descargar el repositorio
cd c:\www\video-redes

# Crear entorno virtual
python -m venv .venv

# Activar entorno (PowerShell)
.venv\Scripts\Activate.ps1

# Instalar dependencias
pip install -r requirements.txt

# Instalar el hook que estampa la versión en cada commit
copy scripts\hooks\pre-commit .git\hooks\pre-commit
```

> **El hook hay que instalarlo en cada clon.** Git nunca versiona `.git/hooks/`,
> así que un clon nuevo arranca sin él y los commits salen con la versión vieja
> sin avisar. Por eso el fuente vive en `scripts/hooks/` y se copia a mano.
>
> **Ojo con la zona horaria si lo tocás:** el hook usa `date` a secas porque el
> reloj de la máquina ya está en hora argentina. **No** le pongas
> `TZ='America/Argentina/Buenos_Aires'`: Git Bash en Windows no trae tzdata, cae a
> UTC en silencio y estampa 3 horas adelantado.

### 3. Ejecutar el Servidor

**Opción A: Solo local (sin backend residencial)**
```powershell
.\p.ps1
```

**Opción B: Como backend residencial de Railway (recomendado)**
```powershell
.\tunnel.bat
```
Esto levanta la app local **y** abre el túnel: la conexión de tu PC con Railway.
Con esto andando en tu PC, el contenido con login (Instagram/Facebook)
y Threads funciona desde la URL pública de Railway (celular incluido).
Requiere la variable `ADMIN_SECRET` (la misma clave del panel admin de Railway) en un archivo
`.env` en la raíz del proyecto (no se versiona):
```
ADMIN_SECRET=tu_clave
```
Si falta, la ventana del túnel la pide al arrancar. La app local queda en el
puerto **8001** para no chocar con otros proyectos que usan el 8000; para usar
otro, definir `PORT` antes de ejecutar `tunnel.bat`, `tunnel-status.bat` y
`tunnel-off.bat`.

**Encender, consultar y apagar:**

| Archivo | Qué hace |
|---|---|
| `tunnel.bat` | Enciende la app local y el túnel, y muestra un ícono junto al reloj |
| `tunnel-status.bat` | Muestra si están andando |
| `tunnel-off.bat` | Apaga los dos sin tocar otros programas |

**Ícono junto al reloj:** aparece al abrir `tunnel.bat` y se queda aunque apagues el
túnel. Las opciones están en el clic derecho:

| Ícono | Estado | Opciones |
|---|---|---|
| Rojo | Túnel abierto | **Apagar túnel** (cierra también la app) |
| Gris | Túnel apagado, también si se cerró desde otro lado | **Encender túnel** o **Quitar ícono** |

Mientras se conecta, el ícono también está gris; tarda unos segundos. Si no se pone rojo, el
motivo está en la ventana "Video-Redes Tunnel". Windows suele guardar los íconos nuevos en la
flecha **^**; para verlo siempre, arrástralo desde ahí hasta la barra.
Después de reiniciar la PC, vuelve a aparecer cuando abres `tunnel.bat`.

`tunnel-off.bat` termina con **"Listo"** cuando comprobó que no quedó nada abierto.
Si dice **"ATENCION"**, no pudo confirmarlo y el túnel puede seguir abierto:
ejecútalo como administrador o reinicia la PC.

**Accesos directos en el escritorio (opcional):** crea uno a `tunnel.bat` con el
ícono `video-redes.ico` y otro a `tunnel-off.bat` con `video-redes-off.ico`
(clic derecho → Propiedades → Cambiar icono).

### 4. Usar la Aplicación

1. Abre tu navegador en `http://localhost:8000` (`http://localhost:8001` si usaste `tunnel.bat`) o en la URL de Railway
2. Pega el enlace de la red social
3. El sistema detecta la plataforma y muestra la vista previa
4. Haz clic en la tarjeta para reproducir el video ahí mismo
5. Usa **Descargar** para bajar la mejor calidad, o **Compartir** para enviar una versión liviana

### Cookies (para contenido con login)

- Exportá tus cookies con la extensión **"Get cookies.txt LOCALLY"** desde tu
  Chrome logueado en Instagram/Facebook/Threads.
- Soltá los archivos tal cual (`www.instagram.com_cookies.txt`,
  `www.facebook.com_cookies.txt`, `www.threads.com_cookies.txt`) en la carpeta
  `cookies/`. La app **combina todos los `.txt`** en uno solo automáticamente
  (`src/common/cookies_util.py`); ante duplicados gana el archivo más nuevo.
- La carpeta `cookies/` está en `.gitignore` — nunca se sube a GitHub.

**LinkedIn (posts de grupos):** sin sesión LinkedIn responde 404. Igual que
Instagram: logueado en LinkedIn, exportá con "Get cookies.txt LOCALLY" y dejá
el `.txt` en `cookies/` (se toma la cookie `li_at`). Sirve el formato Netscape
o "Header String" (todo en una línea): este último se convierte usando el
dominio del nombre del archivo (`www.linkedin.com_cookies.txt`). Alternativa: pegar solo el
valor de `li_at` (F12 → Application → Cookies → `https://www.linkedin.com`) en
el `.env` de la raíz de tu PC, que tiene prioridad sobre `cookies/`:

```
LINKEDIN_LI_AT=AQEDA...
```

`server.py` lee el `.env` al arrancar (`.env` está en `.gitignore`). No la
cargues en Railway: sin cookie, Railway reenvía estos posts a tu PC por el
túnel. Solo se bajan posts de grupos donde tu cuenta es miembro. Si vuelve el
error "requiere iniciar sesión", la cookie venció: copiala de nuevo.

---

## ☁️ Despliegue en la Nube (Railway/Heroku)

El proyecto está configurado para desplegarse fácilmente ("Deploy Ready").

**Archivos Clave:**
- `Procfile`: `web: python src/server.py`
- `runtime.txt`: `python-3.11`
- `requirements.txt`: Lista de librerías necesarias
- Railway usa **Railpack** como builder. Con solo `Procfile` + `requirements.txt` + `runtime.txt` alcanza; no requiere config de build extra.

**Pasos para Railway:**
1. Sube tu código a GitHub
2. Crea nuevo proyecto en Railway desde GitHub
3. Railway detectará el `Procfile` y desplegará automáticamente

**Instagram en Railway:** el servidor no tiene navegador ni filesystem persistente, así que el contenido que exige login necesita una cookie compartida (una sola sesión de Instagram usada para todos los visitantes — nadie inicia sesión con su propia cuenta).

**Configuración inicial (una vez):**
1. Codificar el archivo local en Base64 (PowerShell):
   ```powershell
   [Convert]::ToBase64String([IO.File]::ReadAllBytes("cookies\www.instagram.com_cookies.txt")) | Set-Clipboard
   ```
2. En Railway → tu proyecto → **Variables** → crear `INSTAGRAM_COOKIES_B64` y pegar el valor (queda en el portapapeles).
3. Al arrancar, `server.py` decodifica esa variable a un archivo temporal y configura `INSTAGRAM_COOKIES_FILE` automáticamente.

**Panel admin para renovarla sin volver a tocar Railway:**
- Configurar la variable `ADMIN_SECRET` (una contraseña elegida por vos) en Railway.
- Entrar a `https://tu-app.up.railway.app/admin/cookies`, poner la clave y adjuntar los `.txt` tal como los guarda la extensión (`www.instagram.com_cookies.txt`, `www.linkedin.com_cookies.txt`, ...), o pegar el contenido de la cookie de Instagram. Se actualiza al instante, sin reiniciar el server. Ojo: el disco de Railway no es persistente, así que un redeploy borra lo subido (la variable `INSTAGRAM_COOKIES_B64` sí sobrevive).
- Sin `ADMIN_SECRET` configurada, el panel queda deshabilitado (403) — no expone nada si no lo activás.

**Refresco automático:** el servidor usa la cookie compartida cada 6 horas en segundo plano para extender su vigencia. Esto no la hace eterna — Instagram igual la vence eventualmente — pero reduce cuánto hay que estar pendiente de renovarla a mano.

Sin cookie configurada, en Railway solo funcionan los reels públicos (vía proxy de embeds); el resto necesita la cookie compartida.

> **Nota sobre login automático (descartado):** se probó un login en vivo con Playwright (navegador automatizado en el server) para refrescar la cookie sin exportar/pegar a mano. No funciona: Instagram/Facebook detectan el navegador automatizado (reCAPTCHA con loop infinito de captchas) y además desconfían de la IP de datacenter de Railway. La única vía confiable es cargar una cookie nacida en un navegador real y logueado (IP residencial) vía la extensión "Get cookies.txt LOCALLY" y pegarla en `/admin/cookies`.

---

## ▶️ Reproductor inline (clic en la tarjeta)

Hacer clic en la preview **reproduce el video dentro de la propia tarjeta**.
Descargar es responsabilidad exclusiva del botón de descarga.

**Por qué se descarga al temporal antes de reproducir** (y no se apunta el
`<video>` directo al `preview_url`, que sería instantáneo):

> El `preview_url` es la rendición del CDN, y en las plataformas que sirven video
> y audio como pistas separadas **puede venir sin audio** — el mismo motivo por el
> que las descargas salían mudas. Reproducirlo directo mostraría el video en
> silencio sin que nadie se entere. El archivo temporal ya pasó por yt-dlp+FFmpeg,
> así que tiene audio garantizado.

A diferencia de la descarga, la reproducción **no abre modal de progreso**: solo
un spinner discreto sobre la miniatura mientras se prepara el archivo.

**Detalles que hacen que funcione de verdad:**

- `/api/download_file` acepta `&inline=1` → responde `Content-Disposition: inline`
  en vez de `attachment`, para que el navegador reproduzca en lugar de bajar.
- El endpoint soporta **Range requests** (`206 Partial Content` + `Accept-Ranges`).
  Sin esto no se puede arrastrar la barra de tiempo, y Safari/iOS directamente se
  niega a reproducir. Rango simple únicamente; fuera de rango responde `416`.
- El `<video>` usa `object-fit: contain` (no `cover` como la miniatura): la tarjeta
  es 9:16 y un video horizontal quedaría recortado a los costados.
- Las galerías no son reproducibles → el clic cae a la descarga ZIP de siempre.

> **Limitación conocida:** yt-dlp puede devolver el video en **AV1**. Chrome y Edge
> lo reproducen sin problema; Safari viejo y algunos iOS no. En esos casos el
> archivo se descarga bien igual, pero el reproductor inline puede quedar en negro.

---

## 📤 Compartir en redes

**Descargar** y **Compartir** entregan archivos distintos:

| | Descargar | Compartir |
|---|---|---|
| Calidad | La mejor disponible | Hasta 720p, unos 1000 kb/s |
| Formato | El que entregue la red | MP4 H.264 + AAC |
| Peso de un reel de 2:34 | 56,5 MB | 20,2 MB |

**Por qué hace falta otra versión:** Chrome rechaza compartir archivos de más de
50 MB, y varias apps no reproducen AV1, un formato que Facebook usa en parte de sus
videos.

**Cómo decide el servidor** (`src/common/share_video.py`):

- Si el video ya es liviano y compatible, lo entrega sin convertir.
- Convierte hasta dos videos a la vez. Si uno espera su turno más de 3 minutos, o si
  la conversión pasa 60 segundos sin avanzar, entrega el original.
- En videos largos baja el bitrate para no pasar de 50 MB. A partir de unos 13
  minutos se vería muy mal, así que entrega el original.
- Si el archivo final supera los 50 MB, la web lo descarga y explica el motivo.
- Cancelar detiene la conversión, o la espera, y borra los archivos temporales.

---

## 📱 App Android (APK)

La app de Android **no es una copia de la web**: es una **cáscara delgada**
(Capacitor) que carga el sitio vivo de Railway. En `mobile/capacitor.config.json`:

```json
"server": { "url": "https://redes-download.up.railway.app" }
```

El `mobile/www/index.html` es solo un placeholder que dice "Cargando…" mientras
levanta la URL real.

**La consecuencia práctica (y la que más confunde):**

| Qué cambiaste | ¿Hay que recompilar el APK? |
|---|---|
| HTML / CSS / JS del frontend | ❌ No — la app lo toma de Railway al abrirse |
| Extractores, `server.py`, backend | ❌ No — corre en Railway, no en el teléfono |
| Plugins de Capacitor, permisos, `capacitor.config.json` | ✅ Sí |
| Ícono, nombre, versión nativa, `AndroidManifest` | ✅ Sí |

O sea: **pusheás a Railway y el APK ya instalado se actualiza solo.** No hay que
redistribuir el APK por cada arreglo de la web.

**Construir el APK:**

```powershell
cd mobile
.\build-apk.bat
```

Deja el resultado en `mobile/RedesDownloader-debug.apk` (versionado en el repo
como respaldo distribuible).

> **Gotcha del JDK:** `mobile/android/gradle.properties` fija
> `org.gradle.java.home` porque el `JAVA_HOME` de la máquina apunta a **JDK 17** y
> este proyecto necesita **21**. Apunta a `C:/Program Files/Java/latest/jdk-21`,
> que es un enlace que mantiene el instalador de Oracle — **no** a una ruta con
> patch fijo tipo `jdk-21.0.11`. Java se auto-actualiza de patch y una ruta fija
> deja el build roto con `Java home supplied is invalid`.

---

## 🔧 Detalles Técnicos de los Extractores

### YouTube Extractor
- Detecta YouTube Shorts automáticamente
- Prioriza formatos progresivos (video+audio)
- Detecta calidad máxima DASH
- Calcula tamaño estimado

### Instagram Extractor
Cadena de extracción (de más rápido a más lento):
1. URLs directas de CDN (cdninstagram.com) — sin extracción
2. yt-dlp anónimo
3. Archivo de cookies `cookies/www.instagram.com_cookies.txt` (recomendado — Instagram exige login para la mayoría de los reels desde 2026)
4. Proxy de embeds (kkinstagram, estilo InstaFix) — resuelve reels públicos sin login, redirige al mp4 del CDN oficial
5. Cookies del navegador Chrome/Edge/Firefox (último recurso; falla si el navegador está abierto, y Chrome moderno usa App-Bound Encryption que yt-dlp no puede desencriptar)

Detecta los errores de autenticación modernos ("empty media response", "login required", "rate-limit").

### LinkedIn Extractor
- Enlaces cortos `lnkd.in/p/...` (se expanden a la URL de linkedin.com en el servidor)
- Posts con login (grupos) con la cookie `li_at` de `cookies/` o `LINKEDIN_LI_AT`; descarga directa del CDN
- Videos (yt-dlp)
- Galerías de imágenes (JSON-LD parsing)
- Documentos PDFs (native document config)

### Facebook Extractor
Historias (`/stories/...`, o un `share/...` que redirige a una): yt-dlp no las soporta, así que se detectan antes de la cadena (se leen las redirecciones del `share/`, hasta tres y sin salir de Facebook) y se abren con Playwright + cookie de Facebook, leyendo `progressive_urls` (MP4 con audio, HD primero). Sin Playwright (Railway) devuelve `needs_remote` y se reenvía a la PC de casa. Duran 24 h.

Cadena de extracción (resto de los enlaces, sin cambios):
1. yt-dlp (web, luego reintenta con ID de reel y modo móvil si falla)
2. yt-dlp con la cookie compartida (`cookies/www.instagram.com_cookies.txt`) — resuelve reels/videos que exigen login, incluidos `facebook.com/reel/...`
3. Scraping manual: og:video + playable_url (web y móvil)
4. Servicio externo fdown.net
5. Servicio externo getmyfb.com (endpoint `/process`) — resuelve enlaces `share/v/` que exigen login y devuelve el título real del video

### TikTok Extractor
- yt-dlp con formato bestvideo+bestaudio

### X/Twitter Extractor
- yt-dlp con merge_output_format=mp4
- Selección de mejor calidad por resolución

### Pinterest Extractor
- Soporte para pins de video e imagen

### Twitch Extractor
- Clips y VODs via yt-dlp

### Threads Extractor
- yt-dlp NO soporta Threads y el video no está en el HTML (lo carga por GraphQL autenticado).
- Se abre el post en un **Chromium headless** (Playwright) con la cookie de Meta y se **intercepta la respuesta de red** buscando `browser_native_hd_url` / `browser_native_sd_url` / `video_versions` (la URL `.mp4` del CDN).
- Playwright se importa perezosamente: en Railway (sin Playwright) devuelve `needs_remote=True` y el servidor reenvía al backend residencial (tu PC), que sí lo tiene. Por eso Threads **siempre corre en tu PC**.
- Solo se aceptan links de `threads.com` y `threads.net` (con o sin `www`); cualquier otro host se rechaza antes de abrir el navegador.
- Es la red más lenta (~10-15 s por video: abrir navegador + cargar + capturar).

---

## 🆘 Solución de Problemas Comunes

### Mensaje: "Servidor apagado"
- **Causa**: Ese contenido (Threads, historias, o Instagram/Facebook con login) lo resuelve la PC de casa, y el túnel no está abierto.
- **Solución**: En esa PC, abrir `tunnel.bat` y dejar abiertas sus ventanas. El resto de las redes funciona sin la PC.

### Mensaje: "Video muy pesado para compartir"
- **Causa**: El archivo supera los 50 MB que admite el navegador. Pasa con videos de más de unos 13 minutos, o si el servidor no pudo aligerarlo.
- **Solución**: El video ya quedó en la carpeta de Descargas; se puede enviar desde ahí.

### Error: "Instagram exige iniciar sesión" / "empty media response"
- **Causa**: Instagram exige login para la mayoría de los reels (comportamiento desde 2026). No es un bug de la app.
- **Solución recomendada (permanente)**: Exportar cookies con la extensión "Get cookies.txt LOCALLY" en Chrome (logueado en Instagram) y guardarlas como `cookies/www.instagram.com_cookies.txt`. Funciona local y en Railway.
- **Alternativa**: Cerrar completamente Chrome/Edge para que yt-dlp lea las cookies del navegador. *Nota*: Chrome moderno (v127+) cifra las cookies con App-Bound Encryption y yt-dlp puede fallar con "Failed to decrypt with DPAPI" — en ese caso la extensión es la única vía.
- Las cookies caducan: si el error reaparece tras semanas, re-exportar el archivo.

### Error: Facebook "No se pudo extraer la URL del video"
- **Causa**: Los enlaces `facebook.com/share/v/...` suelen exigir login.
- **Solución**: Ya está cubierto — el extractor cae automáticamente en getmyfb.com como último recurso. Si aun así falla, el video puede ser privado o de un grupo cerrado.

### Error: "403 Forbidden" en X/Twitter
- **Solución**: Ya está parchado internamente. El sistema usa `twimg.com` para evitar el bloqueo.

### Error: "FFmpeg not found"
- **Solución**: Instala FFmpeg y agrégalo a tus variables de entorno.

### La descarga es lenta en local
- **Causa**: El video se descarga primero a tu carpeta temporal y luego se te envía.
- **Normalidad**: Es el comportamiento esperado para garantizar que el archivo final esté limpio.

---

## ⚠️ Aviso Legal

Esta herramienta ha sido creada con fines educativos y de uso personal.
- Respeta los derechos de autor y la propiedad intelectual.
- No descargues ni redistribuyas contenido privado sin consentimiento.
- El usuario es responsable del uso que le dé a esta herramienta.

---

## 📋 Novedades v.33 (Julio 2026)

- **yt-dlp actualizado** a 2026.6.9 (corrige el aviso "version older than 90 days") junto con todas las dependencias. `pydub` eliminada (sin uso e incompatible con Python 3.13+).
- **Instagram**: nueva cadena de fallbacks — archivo de cookies (`cookies/instagram.txt`) + proxy de embeds (kkinstagram) para reels públicos sin login. Detección de los errores de autenticación modernos.
- **Facebook**: nuevo fallback getmyfb.com para enlaces `share/v/` que exigen login.
- **Nombres de archivo unificados**: `plataforma_titulo_fecha.ext` en las 8 plataformas (helper `buildFilename()` compartido).
- **Resolución robusta de yt-dlp**: `src/common/ytdlp_cmd.py` localiza el ejecutable (venv → PATH → módulo Python); los extractores ya no dependen del PATH.
- **server.py**: lógica de reintentos de Instagram unificada en `download_with_instagram_auth()` (archivo de cookies → Chrome → Edge → Firefox).
- **p.bat** ahora activa el entorno virtual antes de arrancar (igual que p.ps1).
- **server.log** fuera del control de versiones (queda solo local).

---

## 📋 Novedades v.38 (Julio 2026)

- **Panel admin** (`/admin/cookies`, protegido por `ADMIN_SECRET`) para actualizar la cookie compartida sin tocar Railway/terminal.
- **Refresco automático de sesión**: la cookie compartida se usa cada 6 horas en segundo plano para extender su vigencia.
- **Cookies compartidas vía `INSTAGRAM_COOKIES_B64`**: soporte para pasar el archivo de cookies como variable de entorno Base64 en despliegues sin filesystem persistente (Railway).
- **Facebook**: nuevo reintento con la cookie compartida antes de rendirse, arregla `facebook.com/reel/...` que exigen login.

---

## 📋 Novedades v.58 (Julio 2026)

- **Arquitectura híbrida (Railway + backend residencial):** Railway reenvía el contenido con login (Instagram/Facebook) y Threads a tu PC vía Cloudflare Tunnel, porque Meta bloquea las IPs de datacenter (HTTP 400 aun con cookie válida). Tu PC lo resuelve con IP residencial. Una sola URL pública para todos. Ver sección "Arquitectura híbrida".
- **Threads:** soporte nuevo vía navegador headless (Playwright) que intercepta el GraphQL de Meta. Corre solo en tu PC (Playwright no está en Railway). Logo agregado.
- **Cookies multi-archivo:** la app combina TODOS los `.txt` de `cookies/` (soporta los per-dominio de la extensión: `www.instagram.com_cookies.txt`, etc.). Ante duplicados gana el más nuevo.
- **Reparación de cookies pegadas:** `/admin/cookies` arregla tabs→espacios (causa de "empty media response" falsos).
- **`home_tunnel.py` + `tunnel.bat`:** un clic levanta la app + túnel y la registra en Railway (re-registra cuando la URL del quick tunnel cambia).
- **Playwright eliminado de Railway:** el login-en-vivo automatizado se descartó (Instagram/Facebook lo bloquean con reCAPTCHA); la carga de cookies es por pegado/archivo.

---

## 📋 Novedades v.26.0807 (Agosto 2026)

- **Audio arreglado en todas las plataformas:** se separó `preview_url` (lo que se
  previsualiza) de `download_target {url, mode}` (lo que se descarga). Antes, las
  plataformas que sirven video y audio como **pistas separadas** se descargaban
  copiando la rendición del CDN tal cual → el archivo salía **mudo**. Ahora el modo
  `source` pasa la URL original a yt-dlp, que fusiona las pistas con FFmpeg y deja
  intacto lo que ya viene muxeado. Los fallbacks directos (fdown, getmyfb, CDN) y
  el ZIP de galerías siguen igual.
- **Facebook:** reintento de descarga con la cookie combinada.
- **Tests:** `tests/routing_checks.py` cubre el enrutado de los tres modos.
- **Nuevo esquema de versión:** el header pasó de un contador (`v.4`, `v.58`) a un
  **timestamp** `v.YY.MMDD build(HH.MM)` en hora argentina, en dos líneas (nombre
  grande arriba, versión abajo). Así se ve de un vistazo **cuándo** se cortó el
  build que está vivo en Railway, no solo que cambió.
- **Hook `pre-commit`:** estampa la versión y re-stagea `index.html` en cada commit,
  para que el sello viaje dentro de ese mismo commit. El fuente versionado está en
  `scripts/hooks/pre-commit`; se instala copiándolo a `.git/hooks/` (ver "Instalación").
- **`.codegraph/` ignorado:** índice local por máquina, nunca se comparte entre checkouts.
- **YouTube: se dejó de ocultar el motivo del fallo.** El fallback de formato básico
  capturaba el `stderr` de yt-dlp, lo imprimía y lo **descartaba**, devolviendo el
  mismo texto genérico para todo: bloqueo por IP de datacenter, video privado,
  rate-limit o timeout se veían idénticos. Peor: `_looks_login_gated()` decide si
  reenviar al backend residencial **leyendo ese error**, así que nunca reconocía los
  fallos de YouTube y el reenvío —que ya existía y funcionaba— jamás se activaba.
  Ahora el `stderr` crudo viaja en `detail` y la causa reconocida se anexa al `error`.
- **Build de Android arreglado:** `gradle.properties` apuntaba a `jdk-21.0.11`, que
  dejó de existir cuando Java se auto-actualizó a `21.0.12`. Ver "App Android (APK)".
- **Reproductor en la tarjeta:** el clic sobre la preview ahora **reproduce el video
  ahí mismo** en vez de descargarlo; descargar quedó como responsabilidad exclusiva
  del botón. Ver "Reproductor inline".

> **Sobre el timestamp:** no se puede meter la fecha/hash de un commit *dentro* de
> ese commit — el hash se calcula sobre el contenido, así que escribirlo adentro lo
> cambia. El hook estampa justo antes de crear el commit; la diferencia es de
> segundos y alcanza de sobra para confirmar qué build está desplegado.

---

## 📋 Novedades v.26.1226 (Diciembre 2026)

- **Historias de Facebook:** se descargan los videos de `/stories/...` y de los
  `share/...` que apuntan a una historia, abriéndolos con el navegador de la PC de
  casa. Si la página no llega a cargar, el error lo dice en lugar de sugerir que la
  historia es una foto o ya venció.
- **`tunnel.bat` con un clic:** usa el puerto **8001** (el 8000 lo ocupan otros
  proyectos) y el túnel lee `ADMIN_SECRET` del `.env` local, así no la pide cada vez.
- **Seguridad:** Threads y las historias de Facebook comprueban el host real del link
  antes de abrirlo con el navegador (`src/common/url_guard.py`).
- **Compartir ya no falla con videos pesados:** se comparte una versión liviana de 720p
  (`src/common/share_video.py`). Antes, un video de más de 50 MB se rechazaba con un
  mensaje que culpaba al navegador. Si la conversión se traba o no hay turno, se
  entrega el original en vez de quedar esperando.
- **`tunnel-off.bat` más seguro:** cierra solo el túnel de esta app y avisa si no pudo; antes podía
  cerrar otro programa que hubiera heredado el número de proceso, túneles de otros proyectos o
  todas las ventanas de Windows Terminal.
- **Conexión directa entre tu PC y Railway:** el túnel ya no usa Cloudflare, que demoraba 15 minutos
  o más en activar cada dirección y rechazaba a quien pedía muchas. Ahora tu PC le pregunta a Railway
  si hay links pendientes (`src/common/home_link.py`): conecta en segundos y no queda expuesta con
  una dirección pública.
- **Ícono junto al reloj:** rojo con el túnel abierto y gris con el túnel apagado. Con clic
  derecho se apaga y se vuelve a encender (`scripts/tunnel-tray.ps1`).
- **Tests:** `facebook_story_checks.py`, `threads_checks.py`, `home_tunnel_checks.py`,
  `home_link_checks.py`, `share_video_checks.py`, `stop_tunnel_checks.py` y `tunnel_tray_checks.py`. Cada archivo se ejecuta por
  separado, por ejemplo `python tests/share_video_checks.py`.

---

*Documentación actualizada: Diciembre 2026*  
📧 Contacto: [julio.corbaz@gmail.com](mailto:julio.corbaz@gmail.com)
🌐 **Página Web Oficial**: [https://redes-download.up.railway.app/](https://redes-download.up.railway.app/)
*Versión del proyecto: v.YY.MMDD build(HH.MM) — ver el header de la app*
