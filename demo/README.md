# Demo

Publicada en <https://hackaton-peaje.aleximarin.com>. Ahí el boleto es real: `POST /demo/tickets` lo emite, el QR cobra con
pey (mil veces menos que la tarifa) y la página consulta el estado hasta que se paga. En una copia local no hay servidor de
pagos, así que todo se simula, incluido el pago.

Simula todo el flujo en el navegador: llega el carro, la entrada imprime el boleto con QR, el celular lo escanea y paga, y la salida abre la pluma o no.

```sh
make demo        # http://127.0.0.1:8000
```

También funciona abriendo `index.html` directamente.

## Qué simula

- **ESP32 de entrada y salida**: botón, impresión del boleto y lectura del QR.
- **core**: emite el boleto firmado y decide la salida con las mismas razones que `POST /exit` (`free`, `paid`, `not_paid`, `grace_expired`, `already_used` e `invalid_ticket`).
- **pagos**: la página del QR (por pagar, gratis o pagado) y el registro del pago.
- **pey**: la solicitud de cobro CoDi, la app del banco simulada y el webhook `codi.pn.payment_received`.

La tarifa, el tiempo de gracia y el formato del boleto (token de 44 caracteres, firmado con HMAC-SHA256) son los mismos que en `backend/`. La llave de firma se genera al azar en cada carga de la página.

La página es un artículo de una sola columna con figuras interactivas. El tiempo se controla con un deslizador («Tiempo dentro») en vez de un reloj real, para ver cómo cambia la tarifa. El enlace **cambiar la hora de entrada** altera el boleto sin la llave: la página de pago lo rechaza y la salida responde `invalid_ticket`. Las peticiones entre servicios quedan en una sección plegable al final.

## Sin dependencias

HTML, CSS y JavaScript sin paquetes, frameworks, CDN ni fuentes externas. No hay nada que instalar ni auditar fuera de esta carpeta.

- `js/qr.js`: generador de QR propio (modo byte, nivel M, versiones 1 a 10).
- `js/hmac.js`: SHA-256 y HMAC-SHA256 propios, síncronos.
- `index.html` declara una Content-Security-Policy que solo permite scripts y estilos de la propia carpeta, y conexiones a su propio servidor.

No usa cookies ni `localStorage`.
