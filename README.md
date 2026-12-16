# Peaje: paga tu estacionamiento con CoDi®

**En México hay [18,724 estacionamientos y pensiones para vehículos](https://www.economia.gob.mx/datamexico/es/profile/industry/parking-lots-and-pensions-for-motor-vehicles)**
(DENUE 2026, INEGI, vía Data México). Peaje les permite cobrar con CoDi, sin comisión y sin cambiar la pluma que ya tienen.

Escaneas el QR de tu boleto, pagas con CoDi desde la app de tu banco y la pluma de la salida se abre. Puedes pedir la
solicitud de cobro a tu celular o escanear un QR de CoDi. Sin descargar una app, sin registrar una tarjeta y sin comisión para el estacionamiento.

**La tarifa es dinámica:** el QR no lleva un precio. El monto se calcula según el tiempo que llevas dentro, al abrir la
página y otra vez al pagar, y con ese monto se crea el cobro en la [API de pey](https://docs.pey.mx).

**[Demo en el navegador (simulación)](https://hackaton-peaje.aleximarin.com)** ·
**[Prueba un boleto real](#prueba-un-boleto-real)** · **[Pagos reales](#pagos-reales)** · **[Video (2 min)](https://youtu.be/sMNXIJ7Q8LA)**

## Por qué es distinto

| | Cajero del estacionamiento | Apps de estacionamiento | **Peaje** |
|---|---|---|---|
| Descargar una app | No | Sí | **No**: la cámara del celular |
| Crear cuenta | No | Sí | **No** |
| Tarjeta | A veces no la aceptan | Hay que registrarla | **No**: CoDi desde la app de tu banco |
| Comisión para el estacionamiento | Si cobra con tarjeta | Sí | **No** |

## Se integra con la pluma que ya existe

Peaje no es una pluma: es la capa de cobro. `POST /exit` responde si se abre y por qué, y eso lo puede usar cualquier
equipo. Está pensado para tres casos:

- **Estacionamiento con equipo instalado:** un relé en la entrada de apertura de la pluma actual.
- **Proveedor o concesionario de plumas:** su controlador o su software llama a la API y sigue operando su equipo.
- **Alianza con un operador:** Peaje agrega el pago con CoDi al servicio que ya da.

El ESP32 de [`esp32-poc`](esp32-poc/pluma/pluma.ino) es firmware de ejemplo para la maqueta.
**[Guía de integración →](INTEGRACION.md)**

## Prueba un boleto real

1. Abre la **[demo](https://hackaton-peaje.aleximarin.com)** y presiona **Llega un carro**: sale un boleto real.
2. Mueve **Tiempo dentro** para que pase el tiempo y suba la tarifa.
3. Escanea el QR con tu celular, escribe el número que tienes registrado en CoDi y presiona **Pagar**. Si no sabes cuál
   es, presiona **Pagar con QR de CoDi** y escanéalo con la app de un banco.
4. Acepta el cobro en la app de tu banco. No hay comisión.
5. La página detecta el pago sola. Presiona **Insertar boleto en la salida** y la pluma abre.

La tarifa que se ve es representativa y se cobra mil veces menos: **$20.00 se cobran como $0.02** y $80.00 como $0.08.
Los pagos son reales. También se puede simular el pago sin cobrar nada.

## Pagos reales

Cobrados con CoDi desde la app de un banco, con una API key de producción de pey (pey no tiene sandbox). Hora de Tijuana.

| Fecha | Cómo | Tarifa | Cobrado | Resultado | Transacción de pey |
|---|---|---|---|---|---|
| 15 dic 2026, 17:21 | QR de la demo, solicitud al celular | $60.00 | $0.06 | Pagado; confirmado por el webhook firmado de pey | `01M9Y7…YCWZT` |
| 15 dic 2026, 17:36 | QR de la demo, solicitud al celular | $60.00 | $0.06 | Pagado; confirmado por el webhook firmado de pey | `01M9Y7…QBRAC` |
| 15 dic 2026, 18:01 | Boleto de la estación, solicitud al celular; abrió la pluma con el ESP32 | $20.00 | $0.02 | Pagado; confirmado por el webhook firmado de pey | `01M9Y9…PZVD1` |
| 15 dic 2026, 18:42 | QR de la demo, **QR de CoDi** | $60.00 | $0.06 | Pagado; confirmado por el webhook firmado de pey | `01M9YB…42HYZE` |

## Dos piezas separadas

| | **core** | **pagos** (todo lo de pey) |
|---|---|---|
| Qué hace | Emite boletos firmados y decide si abre la pluma | Página del QR, cobros CoDi con pey, webhooks |
| Dónde vive en producción | **Red local** del estacionamiento (Docker en una mini PC) | Internet (nube, o el mismo servidor con túnel) |
| ¿Necesita internet? | No para emitir boletos. Solo en la salida, para preguntar a pagos si se pagó | Sí: la abren los celulares y la llama pey |
| Imagen Docker | `peaje-core` (no contiene código de pey) | `peaje-pagos` |
| En AWS (demo) | Lambda + API, tag `Component=core` | Lambda + API, tag `Component=pey` |

El mismo código corre en los dos lugares. En AWS lo invoca API Gateway y guarda en DynamoDB. En la red local lo sirve un servidor HTTP de la librería estándar que arma el mismo evento, y guarda en SQLite. Sin dependencias externas.

### Boleto firmado

El QR lleva `https://<pagos>/t/<token>`. El token (44 caracteres) contiene el id del boleto y la hora de entrada, firmados con HMAC-SHA256 (`TICKET_SIGNING_KEY`, compartida por core y pagos).

- core emite el boleto sin salir de la red local.
- pagos confía en la hora de entrada sin consultar la base de datos del estacionamiento.
- Nadie puede falsificar un boleto ni cambiarle la hora sin la llave.

## Arquitectura en producción (red local)

```
        RED LOCAL DEL ESTACIONAMIENTO                         INTERNET
 ┌───────────────────────────────────────────┐
 │ [ESP32 entrada] ─┐                        │
 │  + impresora     │   ┌─────────────┐      │       ┌──────────────┐        ┌──────┐
 │                  ├──►│ peaje-core  │──────┼──────►│ peaje-pagos  │◄──────►│ pey  │
 │ [ESP32 salida] ──┘   │ (SQLite)    │ ¿pagado?     │ (SQLite)     │webhook └──────┘
 │  + lector QR + relé  └─────────────┘      │       └──────▲───────┘
 └───────────────────────────────────────────┘              │ escanea el QR
                                                        [celular del cliente]
```

`deploy/local/docker-compose.yml` levanta core y pagos en el mismo servidor. El perfil `tunnel` publica pagos con Cloudflare Tunnel (sin IP pública ni puertos abiertos).

## Demo del hackatón (AWS)

Todo en AWS para el video: la laptop hace de estación de entrada y salida contra `core_url`.

- Cada recurso lleva el tag `Component` (`pey`, `core` o `shared`).
- Terraform crea un **Resource Group** por componente: en la consola, `peaje-dev-pey` muestra solo lo de pey (Lambda, API, tabla, parámetros, dominio).

## Flujo

1. **Entrada** `POST core/tickets` → `{ticketId, qr}`. La impresora imprime `qr` con su comando QR nativo.
2. **Escaneo** `GET pagos/t/{token}` → página con tiempo, tarifa y las dos formas de pagar. Si ya está pagado o no debe nada, lo dice.
3. **Pagar** calcula la tarifa otra vez y crea el cobro en pey, con el ticketId en `metadata`. La página espera y cambia sola a pagado; si el webhook no llega, consulta el pago a pey.
   - **Solicitud al celular** `POST pagos/t/{token}/pay` → `POST /codi/pn`: el cobro llega a la app del banco. Máximo 3 solicitudes por número cada 10 minutos, y el número no se guarda ni se escribe en los logs.
   - **QR de CoDi** `POST pagos/t/{token}/qr` → `POST /codi/qr`: un QR con el monto, que se escanea con la app de cualquier banco con CoDi. No pide ningún dato. Máximo 5 por boleto cada 10 minutos.
4. **Webhook** `POST pagos/webhooks/pey` → firma Standard Webhooks (5 min de tolerancia), idempotente por `webhook-id`; marca pagado con `codi.pn.payment_received` o `codi.qr.payment_received`. Un segundo pago queda registrado como `ticket paid twice, refund needed`.
5. **Salida** `POST core/exit {qr}` → abre si está en minutos gratis, o pagado y dentro de la gracia. Un solo uso por boleto. Responde `{open, reason}`: `free`, `paid`, `not_paid`, `grace_expired`, `already_used`, `invalid_ticket` o `pagos_unavailable`.

## Tarifa dinámica

El boleto solo lleva su id y la hora de entrada, firmados. `pagos` calcula el monto con la hora actual cada vez que se abre la
página y de nuevo al presionar **Pagar**, así que el mismo QR cobra más si pasa más tiempo. Un cobro ya creado
conserva su monto mientras está vigente, para que nadie pague dos veces.

Por defecto: 15 min gratis; luego $20 por hora o fracción contando desde el minuto 0; máximo $200 por cada 24 h. Configurable con variables de Terraform o en `.env`.

Para demos, `CHARGE_DIVISOR=1000` muestra la tarifa completa y cobra mil veces menos. `DEMO_ENABLED=1` deja que la landing
emita boletos con tiempo simulado. Los dos vienen apagados y **no deben usarse en un estacionamiento real**: con la demo
encendida, cualquiera puede obtener un boleto válido.

## Uso

```sh
make demo                        # demo estática del flujo completo en http://127.0.0.1:8000 (ver demo/README.md)
make install && make test        # pruebas con DynamoDB (moto) y SQLite

# Red local
cp deploy/local/.env.example deploy/local/.env   # llaves: openssl rand -hex 24
make local-up                    # construye peaje-core y peaje-pagos y los levanta

# AWS
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
echo 'PROFILE = tu-perfil' > config.local.mk
make tf-init && make apply
make secrets                     # API key y webhook secret de pey → SSM
make outputs                     # pey_webhook_url → portal.pey.mx
make ticket                      # simula la entrada
make exit QR=<url>               # simula la salida

# Estación con pluma (laptop + ESP32 por USB)
make pluma PUERTO=/dev/cu.usbserial-0001   # carga el firmware
make entrada                     # emite un boleto y abre la página para imprimirlo
make salida                      # lee el QR con la cámara y abre la pluma o la rechaza
make salida ARGS='--pluma-url http://<controlador>/abrir'   # pluma con controlador en red

# Landing (web_domain en terraform.tfvars y CLOUDFLARE_API_TOKEN en config.local.mk)
make apply && make web
```

## Pendiente

- Adaptadores para controladores comerciales concretos, y probar con una pluma real (hoy solo con la maqueta).
- Boletos que ya imprime otro proveedor: hoy el boleto tiene que emitirlo `POST /tickets`.
- Pase de salida firmado para abrir sin internet en la salida.
- Conciliación en segundo plano: hoy se consulta `GET /transaction/{id}` de pey solo mientras la página está abierta.
- Si se pasa la gracia, cobrar la diferencia en la página.
