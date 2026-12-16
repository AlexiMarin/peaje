# Peaje: backend

Boleto con QR → página con tiempo y tarifa → botón **Pagar** → link de pago de pey → webhook marca el pago → la pluma abre.

## Dos piezas separadas

| | **core** | **pagos** (todo lo de pey) |
|---|---|---|
| Qué hace | Emite boletos firmados y decide si abre la pluma | Página del QR, links de pago de pey, webhooks |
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
2. **Escaneo** `GET pagos/t/{token}` → tiempo, tarifa y botón **Pagar**.
3. **Pagar** `POST pagos/t/{token}/pay` → vuelve a cotizar, crea el payment link de pey (`clientReferenceId` = ticketId) y redirige (303). Reutiliza el link si el monto no cambió en 10 min.
4. **Webhook** `POST pagos/webhooks/pey` → firma Standard Webhooks (5 min de tolerancia), idempotente por `webhook-id`; marca pagado. Un segundo pago queda registrado como `ticket paid twice, refund needed`.
5. **Salida** `POST core/exit {qr}` → abre si está en minutos gratis, o pagado y dentro de la gracia. Un solo uso por boleto. Responde `{open, reason}`: `free`, `paid`, `not_paid`, `grace_expired`, `already_used`, `invalid_ticket` o `pagos_unavailable`.

## Tarifa

Por defecto: 15 min gratis; luego $20 por hora o fracción contando desde el minuto 0; máximo $200 por cada 24 h. Configurable con variables de Terraform o en `.env`.

## Uso

```sh
make demo                        # demo estática del flujo completo en http://127.0.0.1:8000 (ver demo/README.md)
make install && make test        # pruebas con DynamoDB (moto) y SQLite

# Red local
cp deploy/local/.env.example deploy/local/.env   # llaves: openssl rand -hex 24
make local-up                    # construye peaje-core y peaje-pagos y los levanta

# AWS
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
make tf-init && make apply
make secrets                     # API key y webhook secret de pey → SSM
make outputs                     # pey_webhook_url → portal.pey.mx
make ticket                      # simula la entrada
make exit QR=<url>               # simula la salida
```

## Pendiente

- Firmware ESP32 de entrada (impresora por UART) y salida (lector QR por UART + relé).
- Pase de salida firmado para abrir sin internet en la salida.
- Conciliación contra `GET /payment-link/{id}` de pey.
- Si se pasa la gracia, cobrar la diferencia en la página.
