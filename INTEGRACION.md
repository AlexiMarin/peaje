# Integrar Peaje con una pluma

Peaje decide y cobra; el equipo del estacionamiento imprime, lee y abre. Entre los dos hay dos peticiones HTTP, sin
librerías ni firmware propio.

| Momento | Petición a `core` | Respuesta |
|---|---|---|
| Entrada | `POST /tickets` `{"stationId": "entrada-1"}` | `{"ticketId", "enteredAt", "stationId", "qr"}`: se imprime `qr` como código QR |
| Salida | `POST /exit` `{"qr": "<texto leído>", "stationId": "salida-1"}` | `{"open": true, "reason": "paid", "ticketId"}` |

Las dos llevan `Authorization: Bearer <STATION_KEY>`. `core` puede correr en la red local del estacionamiento (ver
`deploy/local`), así que el equipo no tiene que salir a internet.

```sh
curl -X POST "$CORE_URL/exit" -H "Authorization: Bearer $STATION_KEY" \
  -d '{"qr": "https://.../t/AZeQ...", "stationId": "salida-1"}'
```

**Regla única:** abrir solo si `open` es `true`. Con un error, una respuesta distinta de 200 o sin respuesta, no abrir.
Con `open: true` el boleto queda usado, así que hay que preguntar una sola vez por lectura.

| `reason` | `open` | Qué mostrar |
|---|---|---|
| `free` | sí | Dentro de los minutos gratis |
| `paid` | sí | Pagado |
| `not_paid` | no | Falta pagar; `amountCents` trae el monto |
| `grace_expired` | no | Pagó, pero se le pasó el tiempo para salir |
| `already_used` | no | El boleto ya se usó |
| `invalid_ticket` | no | No es un boleto válido |
| `pagos_unavailable` | no | No se pudo confirmar el pago; reintentar |

## Tres formas de integrarse

### 1. Equipo instalado que no se puede programar

Un relé cierra el contacto de apertura de la pluma, como lo haría un botón. Revisa en el manual de la pluma cuál es esa
entrada y cuánto debe durar el pulso. Los sensores que evitan bajar la pluma sobre un coche siguen a cargo de la pluma:
Peaje solo pide abrir.

### 2. Proveedor o concesionario con su propio controlador

Su software hace las dos peticiones de arriba y mueve la pluma como siempre. Si el controlador recibe órdenes por red,
la estación de referencia le avisa con un `POST` a su URL, solo cuando debe abrir:

```sh
make salida ARGS='--pluma-url http://<controlador>/abrir'
```

### 3. Alianza con un operador

El operador conserva su equipo y su trato con el estacionamiento, y Peaje agrega el pago con CoDi. Cada estacionamiento
puede tener su propia instalación de `core` y `pagos`, con su tarifa y su cuenta de pey.

## Código de ejemplo

- [`estacion/estacion.py`](estacion/estacion.py): estación completa en una laptop. Para otro equipo, basta una clase con
  el método `apply(result)`, como `SerialBarrier` o `HttpBarrier`.
- [`esp32-poc/pluma`](esp32-poc/pluma/pluma.ino): firmware de la maqueta. Recibe `OPEN` y `DENY` por USB.

## Qué falta

- Solo se ha construido la maqueta con ESP32; no hay pruebas con plumas comerciales ni adaptadores por marca.
- El boleto lo emite Peaje. Cobrar boletos que ya imprime otro sistema requiere un adaptador para validar los suyos.
