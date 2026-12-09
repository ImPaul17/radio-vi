# Radio VI

Selector web con 24 emisoras en **Radio**, The Sniper of La Perle en **Bajo Demanda**, y Los Diozes FM, Huelintown FM, Boom-Bap Rap, Palmeo FM, Hybrid.2000 y FU Soundz en **Extra Radio**. Las listas de todas las emisoras mantienen el orden del catálogo. Usa HTML, CSS y JavaScript, sin paso de compilación.

## Abrir en local

Desde la carpeta del proyecto, ejecuta `python serve.py` y abre [Radio VI](http://127.0.0.1:4174/). El servidor permite que el navegador lea por tramos las emisiones largas y retome la reproducción donde la dejaste.

- Cambia de emisora con ← y →, el stick izquierdo hacia los lados, L1 y R1, las flechas visibles o un gesto horizontal.
- Arrastra hacia arriba para acceder a **Extra Radio** y una vez más para abrir **Mis emisoras**. Baja desde **Radio** para escuchar The Sniper of La Perle en **Bajo Demanda**. También puedes usar ↑ y ↓ o el stick derecho. El selector siempre muestra tres secciones.
- En **Ajustes → Mis emisoras** puedes buscar y añadir emisoras de cualquier sección. Arrastra la selección o usa sus flechas para ordenarla y pulsa **Guardar**. El orden se guarda en tu cuenta.
- En **Ajustes → Mi cuenta** puedes consultar el usuario activo y elegir **Cambiar PIN** o **Cerrar sesión**. Al cambiar el PIN, la sesión actual sigue activa y las demás sesiones deben volver a identificarse.
- En **Extra Radio** y **Mis emisoras**, el selector recorre la sección en bucle a partir de seis emisoras. Al intentar sintonizar un hueco vacío en una sección sin bucle, el carrusel vuelve al centro y suena el efecto de sintonía.
- Selecciona una emisora para escucharla. Las flechas y L1/R1 también reproducen el efecto de sintonía.
- La radio arranca apagada. Pulsa **Encender**, espacio o ✕ en el mando para empezar a escuchar. Las tres secciones comparten el encendido y cada emisora conserva su posición.
- La barra L1/R1 indica la posición y permite saltar a cualquier entrada.
- La barra inferior muestra el tiempo transcurrido y la duración, y permite buscar dentro de la pista. Pulsa L2 o R2 para cambiar de canción con el efecto de sintonía, y △ o **LISTAS** para abrir los temas de la emisora con el sonido del menú.
- En móvil, el aviso de versión en desarrollo aparece antes de entrar y la lista se ajusta al espacio que queda bajo el selector de radio.
- Pulsa □ o **VOLUMEN** para abrir la barra de la música. La música empieza al 50 %. Selecciónala con ✕, Enter o Espacio. Las flechas ajustan el volumen en pasos de 5 puntos y el stick en pasos de 1 punto. El stick acelera al mantenerlo inclinado. El altavoz silencia la música y recupera el último nivel.
- Abre **AJUSTES** con SELECT u OPTIONS, elige una casilla con el stick o las flechas y cambia su estado con ✕. Con el ratón, pulsa un círculo de la guía o arrastra la R para elegir una opción. Haz clic en la ✕ o en la casilla para cambiarla. **REPRODUCCIÓN ALEATORIA** cambia la secuencia de reproducción y mantiene el orden visual de las listas. **EFECTOS DE SONIDO** activa o silencia los sonidos de la interfaz, que vienen activados por defecto. El navegador recuerda ambas opciones.
- Para usar el teléfono como mando, abre [Radio VI](https://impaul17.github.io/radio-vi/) en el ordenador y entra en **AJUSTES → MANDO MÓVIL**. Escanea el QR con la cámara del teléfono, abre el enlace y úsalo en horizontal. El código vincula un solo móvil a esa pestaña. Puedes desconectarlo en el mismo menú.
- En **LISTAS**, haz clic en un círculo para seleccionar su canción. También puedes arrastrar el icono L o usar el stick izquierdo, las flechas o la rueda. Pulsa ✕, Enter o haz clic en la ✕ a la derecha para reproducir la selección. Un clic en el título reproduce esa canción directamente.
- Pulsa ◯ o **SALIR** para cerrar **LISTAS**, **VOLUMEN** o **AJUSTES**.
- Mantén la cruceta, un stick, L1/R1, L2/R2 o una tecla de dirección para repetir el movimiento mientras esté disponible.

El reproductor carga `media/radio-local/manifest.json`. Reproduce las emisiones continuas y avanza entre los cortes en las demás emisoras. En el selector se muestra el título del corte cuando el catálogo de audio lo identifica. Guarda el PNG de cada emisora a 1500 × 1500 en `media/logos/png/` y su WebP para la interfaz en `assets/covers/`. `media/` está excluida de Git. Las fotografías de fondo están acreditadas en `assets/`.

En **FU Soundz**, la lista separa las pistas por evento y muestra la fecha de los estrenos pendientes. El servidor comprueba el canal oficial de FU Movement mientras está encendido e incorpora el audio de cada batalla a su posición cuando el vídeo está disponible. Para importar estos audios usa yt-dlp y FFmpeg.

La reproducción usa los archivos locales del juego. Las descripciones de GTA 6 Radio y los [créditos oficiales](https://www.rockstargames.com/VI/credits) sirven para identificar canciones e intérpretes. En las emisiones continuas el título cambia al llegar a una marca del audio local. Los capítulos pendientes de identificar se muestran por número. Cuando hay créditos de composición, se pueden consultar al pasar el puntero sobre el nombre del intérprete.

## Acceso privado y servidor

[GitHub Pages](https://impaul17.github.io/radio-vi/) aloja la interfaz. El servidor del PC, en el origen HTTPS indicado en `RADIO_MEDIA_URL`, exige una sesión para leer el catálogo y obtener acceso al audio. También conecta la pestaña de Radio VI con el móvil emparejado. La sesión se conserva en el navegador hasta que caduque o la cierres. Cuando toca volver a entrar, se abre el teclado de la última cuenta. Pulsa **Atrás** para usar otra.

En Windows, abre **Radio VI.exe** desde `dist/`. Pulsa **Usuarios**, escribe el nombre y un PIN de cuatro cifras, y pulsa **Crear usuario**. Desde el mismo panel puedes cambiar un PIN o retirar el acceso. Los PIN se guardan como hashes. Si alguien olvida el suyo, selecciona su cuenta y usa **Recuperar por correo**. Introduce la dirección que te haya indicado, revisa el borrador y envíalo desde tu aplicación de correo. El enlace caduca en una hora y sirve una sola vez. Las cuentas y las selecciones se guardan en `%LOCALAPPDATA%/Radio VI/accounts.sqlite3`.

Para entrar en la web, escribe tu usuario e introduce tu PIN con el teclado numérico de la pantalla o con el teclado físico. En el mando, usa la cruceta o el stick izquierdo para moverte, ✕ para pulsar la tecla marcada y ◯ para volver. Pulsa el botón ✕ del teclado para confirmar cada paso. Con el teclado físico puedes pulsar Enter. Si inicias sesión con un PIN anterior, tendrás que elegir uno de cuatro cifras antes de abrir la radio. **Ajustes → Mi cuenta → Cambiar PIN** usa el mismo teclado.

Usa **Encender** y **Apagar** para controlar el servidor y el túnel de Cloudflare. El lanzador actualiza `RADIO_MEDIA_URL` con la sesión de Git cuando cambia el túnel. También puedes arrancarlo con `python "Lanzar Radio VI.py"`.

## Gestionar emisoras

Abre **Gestionar emisoras** en el lanzador. **Publicadas** muestra las emisoras agrupadas en Radio, Extra Radio y Bajo Demanda. En **Nueva emisora**, elige una sección y una portada cuadrada de 1500 × 1500. Al publicar, se guarda un PNG numerado en `media/logos/png/` y un WebP de 384 × 384 en `assets/covers/`. La emisora y su lista aparecen en las pestañas abiertas de Radio VI mediante el catálogo del servidor. El aviso incluye una acción para sintonizarla.

Puedes importar canciones, álbumes y listas públicas de Spotify, vídeos y listas de YouTube o archivos de audio locales. **Importar con audio** lee todas las filas visibles de una playlist de Spotify y conserva su orden. Para listas largas, abre la vista pública en segundo plano con Microsoft Edge o Chrome. También puedes abrir un CSV exportado con las columnas `Track URI`, `Track Name`, `Artist Name(s)` y `Duration (ms)`.

El lanzador busca las grabaciones en YouTube Music y YouTube, comprueba título, intérprete, versión y duración, y descarga las coincidencias con yt-dlp y FFmpeg. Selecciona una pista sin audio para ver el motivo. **Reintentar pendientes** conserva los archivos ya descargados. El catálogo administrado se guarda en `media/radio-local/managed-stations.sqlite3`.

Para trasladar el servidor al portátil, copia el proyecto, `media/` y la base de cuentas a sus ubicaciones equivalentes con el servidor apagado. Incluye las portadas administradas de `assets/covers/` junto con el catálogo y el audio de `media/`. El portátil necesita Python, Git con acceso al repositorio y Cloudflare Tunnel.

## Tipografía

La interfaz principal y el mando móvil usan **GTA Art Deco Condensed Bold**. La fuente se carga desde la instalación local del dispositivo o desde `media/fonts/GTAArtDeco-Condensed-Bold.ttf` en el servidor de Radio VI.
