# LanSpeak

Voz, chat, video y archivos **en red local, sin servidor**. Abres la app y ves
al instante a todos los colegas de tu red que también la tengan abierta.

- Escritorio: Windows, macOS, Linux
- Python 3.12+ · PySide6/QML · asyncio · zeroconf · PyNaCl

## Ejecutar

```bash
uv sync
uv run lanspeak                 # o: uv run python -m app
```

Probar con varias instancias en la misma máquina (cada perfil = otra identidad):

```bash
uv run lanspeak --profile ana --nick Ana
uv run lanspeak --profile beto --nick Beto
```

Opciones: `--port N` (puerto TCP fijo, útil para el firewall), `--debug`.

## Tests

```bash
uv run pytest
```

## Cómo funciona (fase 1)

1. **Identidad**: cada usuario tiene un par de claves Ed25519 (se guarda en la
   carpeta de datos del perfil). La huella `XXXX-XXXX-XXXX-XXXX` permite verificar
   a un colega.
2. **Descubrimiento**: mDNS (`_lanspeak._tcp.local.`) + broadcast UDP firmado
   en el puerto 45454 como respaldo. El anuncio también se envía directamente a
   quien acaba de aparecer y a las últimas IP conocidas de los colegas (redes que
   filtran broadcast y multicast).
3. **Conexión**: TCP con handshake de desafío firmado; inicia la conexión el peer
   con ID menor y, si a los 6 s no lo ha hecho, el otro. Ping/pong cada 5 s para
   latencia y detección de caídas.
4. **Reconexión**: si la conexión se cae se reintenta sola (1, 2, 4… hasta 30 s
   entre intentos) mientras el colega siga a la vista. Si cambia la red del equipo
   (se arrancó sin wifi, otra red, vuelta de suspensión) se rehace el
   descubrimiento y se reintenta al momento.
5. **Colegas de mis colegas**: cada uno cuenta a los demás con quién está
   conectado, así que dos equipos que no se descubren entre sí se encuentran si
   comparten un tercero.
6. Si el descubrimiento está bloqueado, se puede conectar a mano con `IP:puerto`.

## Chat (fase 2)

- **Cifrado de extremo a extremo**: en el handshake se intercambian claves X25519
  efímeras firmadas con la identidad; cada frame va cifrado con XSalsa20-Poly1305,
  con claves distintas por dirección y contador anti-repetición. Las claves de
  sesión se descartan al desconectar (secreto hacia adelante).
- Estados: ⏱ pendiente · ✓ enviado · ✓✓ entregado · ✓✓ azul leído.
- Si el colega no está, el mensaje se guarda y se envía solo cuando vuelva.
- Historial en SQLite local; los colegas con historial siguen en la lista aunque
  estén desconectados.
- "escribiendo…", contador de no leídos, aviso emergente y rebote del icono.
- Enter envía, Shift+Enter salto de línea, Esc cierra la conversación.

## Voz (fase 3)

- Llamadas 1:1 con **Opus** (48 kHz, 20 ms, ~32 kbps) sobre **UDP cifrado**
  (XSalsa20-Poly1305, clave de llamada enviada por el canal TCP cifrado).
- Búfer de jitter (reordena, absorbe variaciones, oculta pérdidas).
- **Activación por voz** con umbral ajustable y medidor en vivo, o
  **pulsar para hablar** (Ctrl mantenido con la ventana activa).
- Silenciar micro (Ctrl+Shift+M), ensordecer (Ctrl+Shift+D), volumen por colega
  (0–200 %), indicador de quién habla, selección de micro/altavoz.
- Llamada entrante con aceptar/rechazar; "ocupado" si ya estás en otra;
  cuelgue automático si el colega se desconecta; 30 s sin respuesta = no contesta.
- En **Linux** hace falta PortAudio: `sudo apt install libportaudio2`.
- En **macOS** la primera vez pedirá permiso de micrófono para la terminal/app.

## Salas (fase 4)

- **Árbol de salas estilo TeamSpeak** con subsalas y los usuarios dentro de cada
  una. Doble clic para entrar; clic derecho para el menú (crear subsala, editar,
  eliminar, expulsar, vetar, nombrar admin…).
- **Sin servidor**: cada cambio es una operación firmada; todos los clientes
  sincronizan las operaciones y calculan el mismo estado en orden determinista
  (Lamport), validando permisos. Los recién llegados reciben todo al conectar.
- **Roles**: 👑 dueño (quien la crea, manda también en las subsalas) › ⭐ admin › miembro.
- **Contraseña real**: el chat y la voz de la sala se cifran con una clave
  derivada de la contraseña (Argon2id). Sin ella no se lee ni se oye nada.
- **Voz de grupo** en malla P2P: cada uno envía su audio solo mientras habla; en
  LAN aguanta ~50 personas. Anillo verde en quien habla, iconos de mute.
- **Moderación**: expulsar, vetar (los vetos los aplica cada receptor, ignorando
  su voz y chat), límite de personas, eliminar salas.
- La sala de voz y la llamada privada se excluyen (un único flujo de audio).

## Archivos (fase 5)

- Botón 📎 o **arrastrar y soltar** en un chat privado o en una sala.
- Oferta por el canal cifrado (con token de un solo uso por receptor); los datos
  van por una **conexión aparte** para no bloquear chat ni voz.
- Cifrado XChaCha20-Poly1305 por bloques de 1 MiB, **en paralelo en varios hilos**
  (~120 MB/s en un portátil: satura un cable gigabit).
- **Reanudar**: si se corta (o se cierra la app), sigue desde el último bloque al
  reconectar. Verificación **SHA-256** del archivo completo al terminar.
- Las imágenes pequeñas (≤10 MB) se aceptan solas y se ven en el chat.
- Se guardan en `~/Downloads/LanSpeak`. Abrir / Mostrar en carpeta desde el chat.
- En salas, cada miembro descarga directamente de quien lo comparte.

## Video y compartir pantalla (fase 6)

- 📷 cámara y 🖥 pantalla en **llamadas privadas** y en **salas**
  (botones del panel de llamada / de la sala, o `Ctrl+Shift+V` para la cámara).
- En salas, como mucho **6 videos a la vez** (cámaras + pantallas), para que la
  malla P2P aguante; el botón avisa de cuántos huecos quedan.
- VP8 en tiempo real (cámara 640×360 a 20 fps), por UDP cifrado y **solo a quien
  está mirando** (suscripción): si nadie mira, ni se codifica. Pérdidas → se pide
  lo que falta, o un keyframe, y se recupera solo.
- **Pantalla compartida** en tres calidades (⚙️ › Ajustes): *Fluida* hasta
  1280×720 a 30 fps, *Equilibrada* hasta 1920×1080 a 15 fps (por defecto) y
  *Nítida* hasta 2560×1440 a 8 fps. Son topes, no promesas:
  - **Se adapta al equipo.** Capturar y codificar tienen un presupuesto de CPU
    (una cuarta parte del equipo). Si no alcanza, se envían menos fotogramas y,
    si ni así, menos resolución; cuando vuelve a sobrar, se recupera.
  - **Texto nítido.** Tras un cambio VP8 manda primero una versión borrosa: la
    imagen quieta se sigue afinando (≈ medio segundo) y luego deja de enviarse.
  - **Quieta no cuesta.** Se compara cada captura con la anterior antes de
    convertir nada; con la pantalla parada se captura menos y no se codifica.
  - **Se ve el puntero** (en Windows se dibuja una flecha; en macOS y Linux lo
    añade la propia captura). En macOS la captura la hace el sistema
    (AVFoundation), unas diez veces más barata que copiar la pantalla.
  - **Se adapta a la red y a quien mira.** El bitrate se reparte entre los
    espectadores y baja si se pierden paquetes; cada espectador recibe la imagen
    ya reducida al tamaño al que la está viendo, fuera del hilo de la interfaz.
- Consumo medido: enviar cámara ≈ 11 % de un núcleo; recibir 6 cámaras ≈ 16 %.
- Cámara y pantalla se eligen en ⚙️ › Ajustes de voz y video.
- macOS pide permiso de **Cámara** y de **Grabación de pantalla** la primera vez
  (Ajustes del Sistema › Privacidad y seguridad).
- Sin cámara, para probar: `LANSPEAK_FAKE_VIDEO=1 uv run lanspeak` envía un patrón animado.

## Salas grandes: supernodo de voz (fase 7)

- Con **8 o más personas** con voz en una sala, uno de los equipos pasa a ser el
  **supernodo**: todos le envían su voz solo a él, la mezcla y devuelve **una
  pista** a cada uno (a quien habla, sin su propia voz). Por debajo de 8 se usa
  la malla directa, que tiene menos latencia.
- Se elige solo y sin negociar (el identificador más bajo); si el supernodo se
  va, otro toma el relevo al instante. La cabecera de la sala dice quién mezcla.
- Medido con 50 personas y 3 hablando a la vez: el supernodo gasta ≈ 11 % de un
  núcleo y ≈ 2 Mbit/s de subida; el resto sube un solo flujo (32 kbit/s).
- Todo sigue cifrado con la clave de la sala.
- Con supernodo el volumen por colega no aplica (llega una sola mezcla) y se
  añaden ~60 ms de latencia.

## Calidad de audio y atajos globales (fase 8)

- Procesado de voz de **WebRTC** (el mismo de los navegadores), en local:
  - **Supresión de ruido**: ≈ −15 dB de ruido de fondo.
  - **Cancelación de eco**: ≈ −60 dB de eco; se pueden usar altavoces sin auriculares.
  - **Ganancia automática** opcional y filtro de graves.
  - Coste: < 2 % de un núcleo. Se activa/desactiva en ⚙️ › Ajustes.
- **Atajos globales** (funcionan con LanSpeak en segundo plano): pulsar para
  hablar, silenciar y ensordecer, cada uno en la tecla que elijas (F8, Ctrl
  derecho, …). Con una tecla global de PTT, el Ctrl de la ventana se desactiva.
  - macOS: permiso de **Monitorización de entrada** (Ajustes del Sistema ›
    Privacidad y seguridad); la app lo pide y enlaza al ajuste.
  - Linux: requiere sesión X11 (Wayland no permite atajos globales).

### Firewall

Permite en el firewall: UDP 5353 (mDNS), UDP 45454 (broadcast) y el puerto
TCP de la app (fíjalo con `--port`).

## Instaladores (fase 9)

```bash
uv run --group build python packaging/build.py
```

Genera el instalador **del sistema en el que se ejecuta** (PyInstaller no
compila de un sistema a otro):

| Sistema | Resultado | Notas |
|---|---|---|
| macOS | `dist/LanSpeak-<ver>-macos-<arch>.dmg` | Firma ad-hoc: la primera vez, clic derecho › **Abrir** |
| Windows | `dist/LanSpeak-<ver>-windows-x64-setup.exe` | Con [Inno Setup 6](https://jrsoftware.org/isinfo.php); sin él, `.zip` portable. Añade regla de firewall (solo red local) |
| Linux | `dist/LanSpeak-<ver>-linux-x86_64.AppImage` + `.tar.gz` | Lleva PortAudio dentro; requiere glibc ≥ 2.35 si se construye en Ubuntu 22.04 |

Los tres a la vez: sube el proyecto a GitHub y `.github/workflows/build.yml`
los construye en cada push (artefactos). Con una etiqueta `v*` crea una Release
con todos los instaladores.

Antes de empaquetar, el build arranca el ejecutable con
`LanSpeak --selftest`, que comprueba cada librería nativa (Opus, VP8, WebRTC,
PortAudio, cifrado, zeroconf, atajos y que todo el QML compila). La app
empaquetada guarda su log en la carpeta de datos (`lanspeak.log`).

Iconos de la interfaz: [Lucide](https://lucide.dev) (licencia ISC, en
`app/ui/assets/icons`). El icono de la app se regenera con
`uv run python packaging/make_icons.py`.

## Toques y notificaciones

- **Dar un toque** (campana en la cabecera del chat o clic derecho sobre un
  colega): un mensaje corto que al otro le sale **en el centro de la pantalla,
  con sonido**, aunque tenga LanSpeak minimizado. Se confirma la entrega y se
  ignoran los toques de un mismo colega a menos de 3 s (antispam). Ensordecido
  = sin sonido.
- Los toques quedan en el chat con la etiqueta **Toque**.
- **Sonidos**: tono de llamada (y de espera al llamar), al conectar y colgar,
  mensajes, toques, colegas que entran o salen de tu sala y micro on/off. Todos
  sintetizados, sin archivos. Volumen y categorías en Ajustes › Sonidos.
- **Silenciar a un colega** (clic derecho › Silenciar llamadas y mensajes): sus
  llamadas salen sin tono ni notificación, sus mensajes no suenan y sus toques
  quedan en el chat sin saltar en pantalla.
- **Notificaciones del sistema** para llamadas, mensajes y toques con la app en
  segundo plano (Centro de notificaciones en macOS, bandeja en Windows,
  `notify-send` en Linux). En «Ocupado» solo avisan las llamadas y los toques.
  Diagnóstico: `LanSpeak --notify-test`.

## Mensajes, avatares y uso diario

- **Vaciar chat**: borra todos los mensajes de una conversación privada o de una
  sala, solo en tu equipo (los demás conservan su copia). Está en la cabecera del
  chat y en el menú del colega o de la sala; pide confirmación.
- **Responder y reaccionar** a mensajes (privados y de sala), con selector de
  emojis en la barra de escritura. Pegar archivos o capturas con Ctrl/Cmd+V.
- **Mensajes de voz**: mantén pulsado el micrófono de la barra (o púlsalo una
  vez). Opus en `.ogg`, onda, y velocidad 1× / 1,5× / 2×.
- **Info de un mensaje propio**: quién lo recibió, quién lo vio y quién
  descargó el archivo, con la hora. Las confirmaciones de lectura se pueden
  desactivar (Ajustes › Privacidad).
- **Avatares**: inicial, emoji o icono sobre un color, o una foto (se envía una
  vez por su hash y se guarda en caché).
- **Iconos de sala**: al crear o editar una sala se le puede poner un emoji, un
  icono o una foto (lo cambian sus admins). La Sala general lleva uno fijo.
- **Modo compacto** en llamada o sala: ventana pequeña siempre encima con quién
  habla y los controles de voz; sale sola al minimizar durante una llamada.
- **Vídeos mientras se descargan**: «Reproducir» abre el vídeo en VLC (o el
  navegador) a través de un servidor local con rangos; el índice de los MP4 se
  pide primero aunque esté al final.
- Seguir en segundo plano al cerrar la ventana, abrir al iniciar sesión, barra
  lateral plegable, «últ. vez» de los colegas, pausar y reanudar descargas y
  vídeo en una ventana aparte.

## Actualizaciones

La app avisa sola cuando hay una versión nueva (al abrirse y cada 6 h, o con
**Ajustes › Buscar**), la descarga y se reinicia actualizada con un clic.

**Publicar una versión:**

```bash
# 1. sube la versión en app/__init__.py (p. ej. 0.11.0) y haz commit
# --cleanup=verbatim: si no, git borra las líneas que empiezan por # (los títulos)
git tag -a v0.11.0 --cleanup=verbatim -m "## Novedades
- Lo que cambia (Markdown: lo verán tus colegas en la app)"
git push && git push --tags
# 2. CI construye Windows y Linux, firma el manifiesto y publica la Release
# 3. (opcional) el .dmg de macOS, desde tu Mac:
uv run --group build python packaging/build.py
uv run python packaging/release_manifest.py add v0.11.0 dist/LanSpeak-0.11.0-macos-x86_64.dmg
```

**Cómo funciona:**
- Cada Release lleva `manifest.json` (nombre, tamaño y SHA-256 de cada
  instalador) firmado con Ed25519. La clave pública va dentro de la app
  (`app/core/update_key.py`); la privada está en el secreto
  `UPDATE_SIGNING_KEY` de GitHub y en `~/.config/lanspeak/update-signing.key`.
  **Guarda una copia de esa clave**: sin ella las apps instaladas no aceptarán
  nuevas versiones (habría que reinstalar a mano).
- **Por la red local:** al conectarse, los colegas se cuentan qué versión
  conocen y qué instaladores guardan. Un equipo sin internet se descarga la
  actualización de un compañero (cada uno comparte el instalador de su sistema).
  Venga de donde venga, se comprueba la firma y el SHA-256; si no cuadra, se
  borra y se intenta con GitHub.
- **Instalación:** Windows ejecuta el instalador en modo silencioso (pide
  permiso de administrador) y reabre la app; macOS sustituye `LanSpeak.app`
  (si está en una carpeta sin permisos, abre el `.dmg`); Linux sustituye el
  AppImage. Desde el código fuente o el `.tar.gz` solo avisa.
- Si la versión nueva cambia `PROTOCOL_VERSION`, el aviso se marca como
  necesario (no se entendería con quien ya la tenga).

## Hoja de ruta

| Fase | Estado |
|---|---|
| 0. Base (UI QML, identidad, SQLite) | ✅ |
| 1. Descubrimiento + conexiones autenticadas | ✅ |
| 2. Chat privado y cifrado E2E | ✅ |
| 3. Voz 1:1 (PTT, VAD) | ✅ |
| 4. Salas (árbol, voz de grupo, roles) | ✅ |
| 5. Transferencia de archivos | ✅ |
| 6. Video y compartir pantalla | ✅ |
| 7. Supernodo de audio para salas grandes (~50) | ✅ |
| 8. Calidad de audio (ruido, eco, atajos globales) | ✅ |
| 9. Empaquetado (instaladores, iconos) | ✅ |
| 10. Actualizaciones (GitHub + red local, firmadas) | ✅ |
| 11. Mensajes de voz, reacciones, avatares, modo compacto, confirmaciones, vídeo en streaming | ✅ |
