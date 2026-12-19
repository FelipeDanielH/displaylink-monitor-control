# DisplayLink Monitor Control 1.0.0

Control físico de brillo y contraste (VCP 0x10 y 0x12) en Ubuntu GNOME/Wayland. El mapa numerado sigue la disposición de GNOME y permite seleccionar una pantalla para ver sus dos deslizadores.

## Compatibilidad

Probado con Ubuntu 26.04.1, GNOME 50, DisplayLinkManager 6.4 y EVDI 1.14.15, usando el StarTech USB3DOCKHDPC (DL-5900, USB 17e9:4307), dos Master-G MGME2430 y un Philips PHL 247E9Q conectado al HDMI de NVIDIA. Los destinos se validan antes de operar. Otros modelos no están homologados.

La aplicación utiliza DDC/CI sobre los buses I²C del controlador activo. Para el Philips, comprueba que el EDID de la conexión NVIDIA coincide con el del conector DRM. No requiere cambios de firmware, kernel, Secure Boot o controlador gráfico.

## Instalación

Descarga el paquete de la release y ejecuta desde su carpeta.

```bash
sudo apt install ./displaylink-monitor-control_1.0.0_all.deb
```

Abre **Monitores** en GNOME. La aplicación se ejecuta con el usuario de escritorio. El paquete incluye una regla udev limitada a los adaptadores EVDI del modelo de dock y concede acceso a la sesión local activa. Es necesario que DisplayLink y sus controladores funcionen previamente. Al instalar, el paquete recarga las reglas y solicita un evento de cambio solo a los adaptadores DisplayLink I²C existentes. El Philips usa los permisos de I²C gráfico de la distribución.

## Uso

- Selecciona una pantalla en el mapa. Los números siguen el orden de GNOME y sus posiciones se actualizan al cambiar la configuración del escritorio. La barra superior del rectángulo identifica la pantalla principal.
- Ajusta brillo o contraste. Espera la confirmación física. El mapa es de selección y la disposición se modifica desde Configuración de GNOME.
- Guarda el perfil de una salida con el icono de guardar. Se recupera por petición del usuario. Los perfiles instalados se guardan bajo `$XDG_CONFIG_HOME/displaylink-monitor-control/` o `~/.config/displaylink-monitor-control/`; al ejecutar desde el código fuente se usa un archivo privado en el proyecto.
- La aplicación detecta las reconexiones y revalida las salidas. Cuando falta un Master-G, los perfiles del dock se ocultan porque los dos monitores comparten EDID y pueden cambiar de conector lógico.

## Compilar y probar

En Ubuntu con Python, PyGObject, GTK 4 y libadwaita instalados:

```bash
python3 -B -m unittest -q
python3 -IB monitores.py --comprobar
./build-deb.sh
```

El paquete y su suma SHA-256 quedan en `dist/`. La construcción no instala paquetes ni modifica controladores. La comprobación de GTK lee hardware; las pruebas unitarias no realizan transacciones físicas.

```bash
python3 -IBS monitor.py list
python3 -IBS monitor.py probe
```

El segundo comando lee los VCP de los monitores compatibles activos.

## Retirada

Cierra la aplicación y ejecuta `sudo apt remove displaylink-monitor-control`. Los perfiles y los valores físicos del OSD se conservan. Si se instaló previamente una regla udev manual en /etc, se debe revisar aparte. Los permisos de nodos existentes se actualizan en eventos posteriores. El controlador DisplayLink permanece instalado.

## Referencias

- [API EVDI](https://displaylink.github.io/evdi/quickstart/)
- [EVDI 1.14.15](https://github.com/DisplayLink/evdi/tree/v1.14.15)
- [Corrección de detección de adaptadores EVDI en ddcutil](https://github.com/rockowitz/ddcutil/pull/619)
- [Numeración de pantallas de GNOME Settings](https://github.com/GNOME/gnome-control-center/blob/50.3/panels/display/cc-display-config.c)
