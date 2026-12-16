// Peaje demo: simulates core, pagos, pey and the ESP32 stations in the browser.
// On the public site the ticket is real (pagos/demo.py): its QR charges with pey, scaled down, and the page follows the
// payment. Without that server (local copy) everything is simulated.
// The rules mirror the backend: tariff (common/tariff.py), signed ticket (common/ticket_token.py),
// payment page (pagos/handler.py) and exit decision (core/handler.py).
(function () {
  "use strict";

  const { hmacSha256, equal } = window.PeajeCrypto;
  const { encode: encodeQr, toSvg } = window.PeajeQR;

  const CONFIG = {
    pagosUrl: "https://pagos.peaje.demo",
    timezone: "America/Tijuana",
    freeMinutes: 15,
    fractionMinutes: 60,
    fractionCents: 2000,
    dailyMaxCents: 20000,
    graceMinutes: 15,
  };

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, reduceMotion ? Math.min(ms, 160) : ms));
  const $ = (id) => document.getElementById(id);
  const escapeHtml = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

  // --- Tariff (common/tariff.py) -----------------------------------------------------------

  const MINUTES_PER_DAY = 24 * 60;
  const elapsedMinutes = (enteredAt, now) => Math.max(0, Math.ceil((now - enteredAt) / 60));

  function periodCents(minutes) {
    let cents = Math.ceil(minutes / CONFIG.fractionMinutes) * CONFIG.fractionCents;
    if (CONFIG.dailyMaxCents) cents = Math.min(cents, CONFIG.dailyMaxCents);
    return cents;
  }

  function amountCents(minutes) {
    if (minutes <= CONFIG.freeMinutes) return 0;
    const days = Math.floor(minutes / MINUTES_PER_DAY);
    const rest = minutes % MINUTES_PER_DAY;
    return days * periodCents(MINUTES_PER_DAY) + (rest ? periodCents(rest) : 0);
  }

  const money = new Intl.NumberFormat("es-MX", { style: "currency", currency: "MXN" });
  const formatCents = (cents) => money.format(cents / 100).replace("MX", "");

  function formatDuration(minutes) {
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return hours ? `${hours} h ${String(rest).padStart(2, "0")} min` : `${rest} min`;
  }

  function formatter(options) {
    try {
      return new Intl.DateTimeFormat("es-MX", { ...options, timeZone: CONFIG.timezone });
    } catch {
      return new Intl.DateTimeFormat("es-MX", options);
    }
  }
  const timeFormat = formatter({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const formatTime = (epoch) => timeFormat.format(new Date(epoch * 1000));

  // --- Signed ticket (common/ticket_token.py) ----------------------------------------------
  // Token = base64url( version (1) | ticket id (12) | entered at uint32 (4) | HMAC-SHA256 truncated (16) ).

  const TICKET_SIGNING_KEY = crypto.getRandomValues(new Uint8Array(24));
  const DOMAIN = new TextEncoder().encode("peaje-ticket");
  const LAYOUT_BYTES = 17;
  const TOKEN_BYTES = LAYOUT_BYTES + 16;

  const toHex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");

  function mac(data) {
    const message = new Uint8Array(DOMAIN.length + data.length);
    message.set(DOMAIN);
    message.set(data, DOMAIN.length);
    return hmacSha256(TICKET_SIGNING_KEY, message).slice(0, 16);
  }

  function toBase64Url(bytes) {
    return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function fromBase64Url(text) {
    if (!/^[A-Za-z0-9_-]*$/.test(text)) return null;
    try {
      const binary = atob(text.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((text.length + 3) % 4));
      return Uint8Array.from(binary, (c) => c.charCodeAt(0));
    } catch {
      return null;
    }
  }

  function packTicket(rawId, enteredAt) {
    const data = new Uint8Array(LAYOUT_BYTES);
    data[0] = 1;
    data.set(rawId, 1);
    new DataView(data.buffer).setUint32(13, enteredAt);
    return data;
  }

  function issueTicket(enteredAt) {
    const rawId = crypto.getRandomValues(new Uint8Array(12));
    const data = packTicket(rawId, enteredAt);
    const token = toBase64Url([...data, ...mac(data)]);
    return { ticketId: toHex(rawId), enteredAt, token };
  }

  function verifyTicket(token) {
    // The signing key of a real ticket lives in the server; the page only recognizes the exact token it received.
    if (live && token === live.token) return { ticketId: live.ticketId, enteredAt: live.enteredAt, token };
    if (!token || token.length > 64) return null;
    const raw = fromBase64Url(token);
    if (!raw || raw.length !== TOKEN_BYTES || raw[0] !== 1) return null;
    const data = raw.slice(0, LAYOUT_BYTES);
    if (!equal(raw.slice(LAYOUT_BYTES), mac(data))) return null;
    return { ticketId: toHex(data.slice(1, 13)), enteredAt: new DataView(data.buffer).getUint32(13), token };
  }

  // Same ticket id and signature, different entry time: what someone would try to pay less.
  function forgeEntryTime(token, enteredAt) {
    const raw = fromBase64Url(token);
    new DataView(raw.buffer).setUint32(13, enteredAt);
    return toBase64Url(raw);
  }

  const qrUrl = (token) => `${live ? location.origin : CONFIG.pagosUrl}/t/${token}`;
  const tokenFromQr = (qr) => String(qr).split("/t/").pop().split(/[?#]/)[0];
  const shortId = (id) => `${id.slice(0, 8)}…`;

  // --- Real ticket (pagos/demo.py) ----------------------------------------------------------

  const POLL_MS = 2500;
  const POLL_LIMIT_MS = 20 * 60 * 1000;
  let live = null; // {ticketId, token, enteredAt, chargeDivisor}
  let minutesTimer = 0;
  let pollTimer = 0;

  async function api(path, body) {
    const options = { signal: AbortSignal.timeout(6000), cache: "no-store" };
    if (body) {
      options.method = "POST";
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(body);
    }
    const answer = await fetch(path, options);
    if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
    return answer.json();
  }

  async function requestLiveTicket() {
    if (!location.protocol.startsWith("http")) return null;
    try {
      const ticket = await api("/demo/tickets", {});
      return ticket.token ? ticket : null;
    } catch {
      return null;
    }
  }

  // The server charges for the time of the slider, so it has to know it before the QR is scanned.
  function sendMinutes() {
    clearTimeout(minutesTimer);
    const ticket = live;
    if (!ticket) return;
    minutesTimer = setTimeout(async () => {
      try {
        await api(`/demo/tickets/${ticket.token}`, { minutes: Number(slider.value) });
      } catch {
        if (live === ticket) minutesTimer = setTimeout(sendMinutes, 1500);
      }
    }, 200);
  }

  function followPayment() {
    clearTimeout(pollTimer);
    const ticket = live;
    const until = Date.now() + POLL_LIMIT_MS;
    const poll = async () => {
      if (live !== ticket || pagos.records.has(ticket.ticketId) || Date.now() > until) return;
      if (!document.hidden) {
        try {
          const answer = await api(`/demo/tickets/${ticket.token}`);
          if (live === ticket && answer.status === "paid" && !pagos.records.has(ticket.ticketId)) {
            markPaid(ticket.ticketId, amountCents(Number(slider.value)), answer.paidAmountCents);
            return;
          }
        } catch { /* try again */ }
      }
      pollTimer = setTimeout(poll, POLL_MS);
    };
    poll();
  }

  function stopLive() {
    live = null;
    clearTimeout(minutesTimer);
    clearTimeout(pollTimer);
  }

  const chargeCents = (fee) => Math.max(1, Math.round(fee / live.chargeDivisor));

  // --- Services ----------------------------------------------------------------------------

  const core = { used: new Map() };   // ticketId -> exit time (core's SQLite)
  const pagos = { records: new Map() }; // ticketId -> {status, paidAt, amountCents} (pagos' SQLite)

  function coreExit(qr) {
    const ticket = verifyTicket(tokenFromQr(qr));
    if (!ticket) return { open: false, reason: "invalid_ticket" };
    const now = Math.floor(state.now);
    const due = amountCents(elapsedMinutes(ticket.enteredAt, now));
    let reason = "free";
    if (due > 0) {
      const payment = pagos.records.get(ticket.ticketId);
      if (!payment || payment.status !== "paid") {
        return { open: false, reason: "not_paid", ticketId: ticket.ticketId, amountCents: due };
      }
      if (now > payment.paidAt + CONFIG.graceMinutes * 60) {
        return { open: false, reason: "grace_expired", ticketId: ticket.ticketId };
      }
      reason = "paid";
    }
    if (core.used.has(ticket.ticketId)) return { open: false, reason: "already_used", ticketId: ticket.ticketId };
    core.used.set(ticket.ticketId, now);
    return { open: true, reason, ticketId: ticket.ticketId };
  }

  // What pagos would show for GET /t/{token}.
  function pagosView(token) {
    const ticket = verifyTicket(token);
    if (!ticket) return { kind: "not_found" };
    const now = Math.floor(state.now);
    const minutes = elapsedMinutes(ticket.enteredAt, now);
    const record = pagos.records.get(ticket.ticketId);
    if (record && record.status === "paid") {
      const exitUntil = record.paidAt + CONFIG.graceMinutes * 60;
      return { kind: "paid", ticket, record, exitUntil, expired: now > exitUntil };
    }
    const amount = amountCents(minutes);
    if (amount <= 0) return { kind: "free", ticket, minutes, freeLeft: CONFIG.freeMinutes - minutes };
    return { kind: "pending", ticket, minutes, amount };
  }

  // --- State -------------------------------------------------------------------------------
  // The clock is the "Tiempo dentro" slider: now = entry time + slider minutes.

  const state = {
    now: Math.floor(Date.now() / 1000),
    car: "away",           // away | entry | parked | exit | gone
    ticket: null,          // {ticketId, enteredAt, token, forgedToken, forgedAt}
    phone: { screen: "page" },
    lastExit: null,
    busy: false,
  };

  const currentToken = () => (state.ticket ? state.ticket.forgedToken || state.ticket.token : "");
  const slider = $("time");

  // --- Log ---------------------------------------------------------------------------------

  function log(source, message, detail, tone) {
    const item = document.createElement("li");
    if (tone) item.className = tone;
    const time = document.createElement("time");
    time.textContent = formatTime(state.now);
    const src = document.createElement("span");
    src.className = "src";
    src.textContent = source;
    const msg = document.createElement("span");
    msg.className = "msg";
    msg.textContent = message;
    item.append(time, src, msg);
    if (detail !== undefined) {
      const code = document.createElement("code");
      code.textContent = typeof detail === "string" ? detail : JSON.stringify(detail);
      item.append(code);
    }
    const list = $("log");
    list.prepend(item);
    while (list.children.length > 80) list.lastElementChild.remove();
  }

  // --- Scene -------------------------------------------------------------------------------

  function placeCar(at, { instant = false } = {}) {
    const car = $("car");
    if (instant) car.classList.add("teleport");
    car.dataset.at = at;
    state.car = at;
    if (instant) {
      void car.offsetWidth;
      car.classList.remove("teleport");
    }
  }

  async function drive(at, ms = 1650) {
    placeCar(at);
    await sleep(ms);
  }

  function kiosk(which, text, tone) {
    const screen = $(`${which}-screen`);
    screen.textContent = text;
    screen.classList.toggle("bad", tone === "bad");
    screen.classList.toggle("busy", tone === "busy");
  }

  function gate(which, open) {
    $(`${which}-arm`).classList.toggle("open", open);
    $(`${which}-light`).classList.toggle("green", open);
  }

  const SCENE_WIDTH = 900;
  const sceneFit = $("scene-fit");
  new ResizeObserver(() => {
    sceneFit.style.setProperty("--scale", String(sceneFit.clientWidth / SCENE_WIDTH));
  }).observe(sceneFit);

  // --- Flows -------------------------------------------------------------------------------

  async function arrive() {
    if (state.busy) return;
    state.busy = true;
    stopLive();
    const liveTicket = requestLiveTicket();
    state.ticket = null;
    state.lastExit = null;
    state.phone = { screen: "page" };
    state.now = Math.floor(Date.now() / 60000) * 60;
    slider.min = "0";
    slider.value = "0";
    renderAll();

    placeCar("away", { instant: true });
    kiosk("entry", "Bienvenido");
    await sleep(80);
    await drive("entry");

    kiosk("entry", "Imprimiendo\nboleto", "busy");
    [live] = await Promise.all([liveTicket, sleep(700)]);
    const ticket = live || issueTicket(state.now);
    state.now = ticket.enteredAt;
    if (live) followPayment();
    state.ticket = { ...ticket, forgedToken: "", forgedAt: 0 };
    log("esp32", "Entrada: botón presionado", "POST core/tickets {\"stationId\":\"entrada-1\"}");
    log("core", "Boleto emitido y firmado", { ticketId: ticket.ticketId, enteredAt: ticket.enteredAt, qr: qrUrl(ticket.token) });
    renderAll();
    kiosk("entry", "Tome su boleto");
    await sleep(1000);

    kiosk("entry", "Adelante");
    gate("entry", true);
    await sleep(950);
    await drive("parked");
    gate("entry", false);
    kiosk("entry", "Bienvenido");
    state.busy = false;
    renderAll();
  }

  function startPayment() {
    const view = pagosView(currentToken());
    if (view.kind !== "pending") return;
    // pagos quotes at this moment and sends the CoDi request; its amount is fixed from here on.
    state.phone = { screen: "checkout", amount: view.amount, ticketId: view.ticket.ticketId };
    log("pagos", "Calcula la tarifa y pide a pey la solicitud CoDi (POST /codi/pn)", {
      amount: view.amount / 100, metadata: { ticketId: view.ticket.ticketId },
    });
    renderAll();
  }

  async function confirmPayment() {
    const { amount, ticketId } = state.phone;
    if (pagos.records.has(ticketId)) return;
    state.phone = { screen: "processing", amount, ticketId };
    renderAll();
    await sleep(1200);
    if (state.ticket?.ticketId === ticketId && !pagos.records.has(ticketId)) markPaid(ticketId, amount);
  }

  // chargedCents: what pey really charged, only when the visitor paid with the QR.
  function markPaid(ticketId, amount, chargedCents) {
    const paidAt = Math.floor(state.now);
    log("pey", "Webhook: pago confirmado", { type: "codi.pn.payment_received", metadata: { ticketId } });
    pagos.records.set(ticketId, { status: "paid", paidAt, amountCents: amount, chargedCents });
    log("pagos", `Boleto pagado; puede salir hasta las ${formatTime(paidAt + CONFIG.graceMinutes * 60)}`);
    // Time can't go back before the payment.
    slider.min = slider.value;
    state.phone = { screen: "page" };
    renderAll();
  }

  async function exit() {
    if (state.busy || !state.ticket) return;
    state.busy = true;
    renderAll();
    if (state.car === "parked") await drive("exit");

    kiosk("exit", "Leyendo\nboleto", "busy");
    await sleep(800);
    const qr = qrUrl(currentToken());
    log("esp32", "Salida: boleto leído", `POST core/exit {"qr":"${qr}","stationId":"salida-1"}`);
    const result = coreExit(qr);
    state.lastExit = result;
    log("core", `${result.open ? "Abre" : "No abre"}: ${result.reason}`, result, result.open ? "" : "bad");
    const screens = {
      free: "Sin costo\nBuen viaje",
      paid: "Pagado\nBuen viaje",
      not_paid: `Pendiente\n${formatCents(result.amountCents || 0)}`,
      grace_expired: "Tiempo para salir\nvencido",
      already_used: "Boleto ya\nutilizado",
      invalid_ticket: "Boleto\ninválido",
    };
    kiosk("exit", screens[result.reason], result.open ? "" : "bad");
    renderAll();

    if (result.open) {
      gate("exit", true);
      await sleep(950);
      if (state.car === "exit") await drive("gone", 1900);
      gate("exit", false);
      kiosk("exit", "Inserte su boleto");
    }
    state.busy = false;
    renderAll();
  }

  function toggleForgery(event) {
    event.preventDefault();
    const ticket = state.ticket;
    if (!ticket || core.used.has(ticket.ticketId)) return;
    if (ticket.forgedToken) {
      ticket.forgedToken = "";
      ticket.forgedAt = 0;
    } else {
      ticket.forgedAt = Math.floor(state.now) - 5 * 60;
      ticket.forgedToken = forgeEntryTime(ticket.token, ticket.forgedAt);
      log("demo", `Boleto alterado: entrada cambiada a las ${formatTime(ticket.forgedAt)}`, undefined, "bad");
    }
    if (state.phone.screen !== "processing") state.phone = { screen: "page" };
    renderAll();
    $("fig-lot").scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth" });
  }

  function reset() {
    stopLive();
    state.busy = false;
    state.ticket = null;
    state.lastExit = null;
    state.phone = { screen: "page" };
    state.now = Math.floor(Date.now() / 1000);
    slider.min = "0";
    slider.value = "0";
    placeCar("away", { instant: true });
    gate("entry", false);
    gate("exit", false);
    kiosk("entry", "Bienvenido");
    kiosk("exit", "Inserte su boleto");
    $("log").replaceChildren();
    renderAll();
  }

  // --- Rendering ---------------------------------------------------------------------------

  let renderedQrToken = "";

  function renderTicket() {
    const ticket = state.ticket;
    $("ticket").hidden = !ticket;
    $("ticket-empty").hidden = Boolean(ticket);
    $("ticket-note").hidden = !ticket;
    $("ticket-note").textContent = live
      ? "Este QR es real: escanéalo con la cámara de tu celular."
      : "QR de ejemplo: sin conexión con el servidor de pagos, aquí solo se puede simular el pago.";
    if (!ticket) {
      renderedQrToken = "";
      return;
    }
    const token = currentToken();
    $("t-id").textContent = shortId(ticket.ticketId);
    $("t-entry").textContent = formatTime(ticket.forgedAt || ticket.enteredAt);
    if (token !== renderedQrToken) {
      $("t-qr").innerHTML = toSvg(encodeQr(qrUrl(token)), "QR del boleto");
      renderedQrToken = token;
    }
    const used = core.used.has(ticket.ticketId);
    const stamp = used ? "used" : ticket.forgedToken ? "forged" : pagos.records.has(ticket.ticketId) ? "paid" : "";
    $("t-stamp").hidden = !stamp;
    $("t-stamp").className = `stamp ${stamp}`;
    $("t-stamp").textContent = { paid: "PAGADO", used: "USADO", forged: "ALTERADO" }[stamp] || "";
    $("link-forge").textContent = ticket.forgedToken ? "restaurar el boleto original" : "cambiar la hora de entrada";
  }

  function pageHtml() {
    const phone = state.phone;
    if (!state.ticket) return `<p class="center">Aquí aparecerá el celular del cliente.</p>`;
    const token = currentToken();
    const url = `<p class="url">${escapeHtml(CONFIG.pagosUrl.replace("https://", ""))}/t/${escapeHtml(token)}</p>`;
    if (phone.screen === "checkout") {
      return `<p class="url">app de tu banco (simulada)</p><p class="provider">Solicitud de cobro CoDi</p>
        <div class="line"><span>Estacionamiento</span><span>${escapeHtml(shortId(phone.ticketId))}</span></div>
        <div class="line"><span>Comisión</span><span>$0.00</span></div>
        <div class="line"><span>Total</span><b>${escapeHtml(formatCents(phone.amount))}</b></div>
        <button type="button" class="pay" data-action="confirm">Aceptar el cobro</button>
        <button type="button" class="cancel" data-action="cancel">Rechazar</button>`;
    }
    if (phone.screen === "processing") return `<p class="url">app de tu banco (simulada)</p><p class="center">Procesando el pago…</p>`;

    const view = pagosView(token);
    const head = `${url}<h3>Pago de estacionamiento</h3>`;
    const details = (enteredAt, minutes) =>
      `<dl><dt>Entrada</dt><dd>${formatTime(enteredAt)}</dd><dt>Tiempo</dt><dd>${formatDuration(minutes)}</dd></dl>`;
    switch (view.kind) {
      case "not_found":
        return `${head}<p class="error">No reconocemos este boleto. Revisa que el QR sea el de tu boleto.</p>`;
      case "free":
        return `${head}<p class="amount ok">$0.00</p>${details(view.ticket.enteredAt, view.minutes)}
          <p class="note">Sin costo todavía: puedes salir sin pagar.</p>`;
      case "pending":
        if (phone.screen !== "back") {
          const total = `<h3>Pago de estacionamiento</h3><p class="note">Total a pagar</p>
            <p class="amount">${escapeHtml(formatCents(view.amount))}</p>`;
          if (!live) {
            return `${total}<p class="note">El cliente escanea el QR, escribe su celular y acepta el cobro en la app de su banco.</p>
              <button type="button" class="pay" data-action="pay">Simular el pago</button>`;
          }
          const charge = escapeHtml(formatCents(chargeCents(view.amount)));
          return `${total}<p>En esta demo se cobran <b>${charge}</b> reales.</p>
            <p class="note">Escanea el QR, escribe tu celular y acepta el cobro en la app de tu banco. Sin comisión.</p>
            <a class="pay" href="${escapeHtml(qrUrl(token))}" target="_blank" rel="noopener">Pagar ${charge} con CoDi</a>
            <button type="button" class="second" data-action="pay">Solo simular el pago</button>`;
        }
        return `${head}<p class="note">Total a pagar</p><p class="amount">${escapeHtml(formatCents(view.amount))}</p>
          ${details(view.ticket.enteredAt, view.minutes)}
          <p class="note">No se cobró nada.</p>
          <button type="button" class="pay" data-action="pay">Enviar otra solicitud</button>`;
      case "paid":
        return `${head}<p class="amount ok">Pagado</p>
          <dl><dt>Entrada</dt><dd>${formatTime(view.ticket.enteredAt)}</dd>
          <dt>Pago</dt><dd>${formatTime(view.record.paidAt)}</dd>
          <dt>Monto</dt><dd>${escapeHtml(formatCents(view.record.amountCents))}</dd></dl>
          ${view.record.chargedCents ? `<p class="ok">pey confirmó tu pago real de <b>${escapeHtml(formatCents(view.record.chargedCents))}</b>.</p>` : ""}
          <p>Tienes hasta las <strong>${formatTime(view.exitUntil)}</strong> para salir.</p>`;
      default:
        return "";
    }
  }

  // Only rebuilds the page when its content changes, so a click is never lost mid-render.
  let renderedPage = "";
  function renderPage() {
    const html = pageHtml();
    if (html === renderedPage) return;
    $("phone-screen").innerHTML = html;
    renderedPage = html;
  }

  function renderTime() {
    const ticket = state.ticket;
    const out = $("time-out");
    const caption = $("fig-lot-caption");
    if (!ticket) {
      out.textContent = "—";
      caption.innerHTML = "Presiona <b>Llega un carro</b>. Después mueve el control para que pase el tiempo.";
      return;
    }
    const minutes = Number(slider.value);
    state.now = ticket.enteredAt + minutes * 60;
    out.textContent = formatDuration(minutes);
    const due = amountCents(minutes);
    const record = pagos.records.get(ticket.ticketId);
    let status = `A pagar ahora: <b>${escapeHtml(formatCents(due))}</b>.`;
    if (core.used.has(ticket.ticketId)) status = "El carro ya salió.";
    else if (record) status = `Pagado; puede salir hasta las <b>${formatTime(record.paidAt + CONFIG.graceMinutes * 60)}</b>.`;
    caption.innerHTML = `Son las <b>${formatTime(state.now)}</b>. ${status}`;
  }

  const EXIT_TEXT = {
    free: () => `La pluma abre sin cobrar: sigue dentro de los ${CONFIG.freeMinutes} minutos gratis.`,
    paid: () => "La pluma abre: el boleto está pagado y sigue a tiempo para salir.",
    not_paid: (r) => `La pluma no abre: debe ${formatCents(r.amountCents)}. Paga desde el celular y vuelve a insertar el boleto.`,
    grace_expired: () => `La pluma no abre: pasaron más de ${CONFIG.graceMinutes} minutos desde el pago.`,
    already_used: () => "La pluma no abre: este boleto ya se usó para salir.",
    invalid_ticket: () => "La pluma no abre: la firma del boleto no coincide con sus datos.",
  };

  function renderExit() {
    const result = state.lastExit;
    const element = $("exit-result");
    element.hidden = !result;
    element.className = `result ${result ? (result.open ? "ok" : "bad") : ""}`;
    element.textContent = result ? EXIT_TEXT[result.reason](result) : "";
    document.querySelectorAll("#reasons tr").forEach((row) => {
      row.classList.toggle("current", Boolean(result) && row.dataset.reason === result.reason);
    });
  }

  function renderButtons() {
    const hasTicket = Boolean(state.ticket);
    const used = hasTicket && core.used.has(state.ticket.ticketId);
    $("btn-arrive").disabled = state.busy || !(state.car === "away" || state.car === "gone");
    $("btn-arrive").textContent = state.car === "gone" ? "Llega otro carro" : "Llega un carro";
    $("btn-exit").disabled = state.busy || !hasTicket || !["parked", "exit", "gone"].includes(state.car);
    $("btn-exit").textContent = state.car === "gone" ? "Insertar el mismo boleto otra vez" : "Insertar boleto en la salida";
    slider.disabled = !hasTicket || used;
  }

  function renderAll() {
    renderTime();
    renderTicket();
    renderPage();
    renderExit();
    renderButtons();
  }

  // --- Wiring ------------------------------------------------------------------------------

  $("btn-arrive").addEventListener("click", arrive);
  $("btn-exit").addEventListener("click", exit);
  $("btn-reset").addEventListener("click", reset);
  $("link-forge").addEventListener("click", toggleForgery);
  slider.addEventListener("input", () => {
    renderAll();
    sendMinutes();
  });
  $("phone-screen").addEventListener("click", (event) => {
    const action = event.target.closest("[data-action]")?.dataset.action;
    if (action === "pay") startPayment();
    if (action === "confirm") confirmPayment();
    if (action === "cancel") {
      state.phone = { screen: "back" };
      renderAll();
    }
  });

  $("grace-minutes").textContent = String(CONFIG.graceMinutes);
  $("tariff-text").textContent =
    `Los primeros ${CONFIG.freeMinutes} minutos son gratis. Después se cobran ${formatCents(CONFIG.fractionCents)} ` +
    `por cada ${CONFIG.fractionMinutes === 60 ? "hora" : `${CONFIG.fractionMinutes} minutos`} o fracción, contando ` +
    `desde el minuto cero, con un máximo de ${formatCents(CONFIG.dailyMaxCents)} por cada 24 horas. ` +
    "Así, 16 minutos cuestan lo mismo que una hora, y una noche entera cuesta el máximo.";

  reset();
})();
