import {
  amountPaise, api, button, close, date, empty, escape, formButton, futureInput, go, heading, icon, input,
  istInput, mapLink, modalBody, money, notice, objectUrl, onClose, open, refreshUser,
  state, status, table, titleCase, toInstant, transactionLabel,
} from "./ui.js";

const homeButton = '<a class="btn" href="#browse">Browse rides</a>';
const types = [["", "All rides"], ["scooter", "Scooters"], ["bike", "Bikes"]];
const photos = new Set(["activa", "pulsar", "hunter", "splendor", "shine", "raider", "fzs", "jupiter", "access", "ntorq"]);
const paymentTitle = mode => mode === "razorpay" ? "Razorpay test checkout" : "Simulated payment";

function vehicleCard(v) {
  return `<article class="vehicle-card">
    <div class="vehicle-photo"><img src="/static/img/${photos.has(v.photo) ? v.photo : "activa"}.webp"
      alt="" width="832" height="566" loading="lazy">
      <span class="pill">${escape(titleCase(v.kind))}</span></div>
    <div class="vehicle-body"><h3>${escape(v.name)}</h3>
      <div class="vehicle-place split"><span>${escape(v.location)}</span>${mapLink(v.map_query || v.location)}</div>
      <div class="vehicle-specs"><span class="inline">${icon("gear")}${escape(v.transmission)}</span>
      <span class="inline">${icon("bolt")}${escape(v.fuel)}</span></div>
      <div class="split vehicle-detail"><span class="price">${money(v.rate)} <small>/ hour</small></span>
      ${button("Book now", "book", v.id, "")}</div></div></article>`;
}

let browseRequest = 0;

export async function browse() {
  const request = ++browseRequest;
  const {location, start_at, end_at} = state.search;
  const query = new URLSearchParams();
  if (location) query.set("location", location);
  if (state.filter) query.set("kind", state.filter);
  if (start_at && end_at) {
    query.set("start_at", toInstant(start_at));
    query.set("end_at", toInstant(end_at));
  }
  let error = "";
  let results = [];
  try {
    results = await api(`/vehicles?${query}`);
  } catch (failure) {
    error = failure.message;
  }
  if (request === browseRequest) state.vehicles = results;
  const where = location ? " in " + escape(location) : "";
  const count = `${results.length} ${results.length === 1 ? "ride" : "rides"}`;
  const resultsText = start_at && end_at ? `${count} available for your selected time${where}` : `${count}${where}`;
  return `<section class="hero"><div class="hero-copy">
    <div class="kicker">${icon("bike")} Hourly rentals</div>
    <h1>Book a bike<br>or scooter.</h1>
    <p>Reserve a time slot and collect your ride with a pickup QR and OTP.</p>
    ${button("Explore the fleet", "explore", "", "light")}
  </div></section>
  <form class="search-panel" data-form="search" id="ride-search" aria-label="Search rides">
    ${input("location", "Pickup location", "search", location, 'placeholder="e.g. Bhopal" maxlength="80"')}
    ${input("start_at", "Pickup date & time (IST)", "datetime-local", start_at)}
    ${input("end_at", "Return date & time (IST)", "datetime-local", end_at)}
    <button class="btn" type="submit">${icon("search")} Search rides</button>
    <p class="dialog-error" data-error role="alert" hidden></p>
  </form>
  <section class="section" id="fleet" aria-labelledby="fleet-title">
    <div class="section-head"><div><h2 id="fleet-title">Find your ride</h2><p>${resultsText}</p></div>
      <div class="filters" aria-label="Vehicle types">${types.map(([key, label]) =>
        `<button type="button" data-action="filter" data-value="${key}" aria-pressed="${state.filter === key}">${label}</button>`
      ).join("")}</div>
    </div>
    ${error ? empty("Search needs an update", escape(error), button("Clear search", "clear-search")) :
      results.length ? `<div class="vehicle-grid">${results.map(vehicleCard).join("")}</div>` :
      empty("No rides found", "Try another time, location, or vehicle type.", button("Clear search", "clear-search"))}
  </section>`;
}

function quoteWindow(data) {
  if (!data.start_at || !data.end_at) throw new Error("Choose a pickup and a return time.");
  const from = new Date(toInstant(data.start_at));
  const until = new Date(toInstant(data.end_at));
  if (from <= new Date()) throw new Error("Choose a future pickup time.");
  if (!Number.isFinite(until - from) || until <= from || (until - from) > 7 * 24 * 3600_000) {
    throw new Error("Choose a return after pickup and within seven days.");
  }
  return {start_at: from.toISOString(), end_at: until.toISOString()};
}

export async function bookDialog(id, login) {
  const v = state.vehicles.find(item => item.id === Number(id));
  if (!v) throw new Error("Search for the vehicle again.");
  if (!state.user) {
    state.afterLogin = id;
    login();
    return;
  }
  if (state.user.verification?.status !== "approved") {
    open("Identity verification required",
      `<div class="stack"><p>Get your driving licence and face clip reviewed before booking this ride.</p>
      <a class="btn" href="#verification" data-action="close">Go to verification</a></div>`);
    return;
  }
  const start = state.search.start_at || futureInput();
  const end = state.search.end_at || istInput(Date.parse(toInstant(start)) + 3600_000);
  const wallet = await api("/wallet");
  open(`Book ${v.name}`, `<form data-form="reserve" data-id="${v.id}" class="stack">
    <div class="split"><p>${escape(v.location)}</p>${mapLink(v.map_query || v.location, true)}</div>
    <div class="grid-2">${input("start_at", "Pickup (IST)", "datetime-local", start, "required")}
    ${input("end_at", "Return (IST)", "datetime-local", end, "required")}</div>
    <p class="muted" role="status" data-availability></p>
    <div class="banner stack tight" aria-label="Booking price breakdown">
      <div class="split"><span>Rental charge</span><strong data-rental>—</strong></div>
      <div class="split"><span>Refundable security deposit</span><strong data-deposit>—</strong></div>
      <div class="split"><strong>Total due now</strong><strong data-quote>—</strong></div>
    </div>
    <p class="muted">The deposit goes back to your wallet after return or eligible cancellation.</p>
    <div class="split muted"><span>Wallet balance ${money(wallet.balance)}</span>
    <a href="#wallet" data-action="close">Add funds</a></div>
    ${formButton("Pay with wallet & book")}
    </form>`);
  const form = modalBody.querySelector("form");
  const message = form.querySelector("[data-availability]");
  const submit = form.querySelector('button[type="submit"]');
  const showQuote = (rental, deposit, total) => {
    form.querySelector("[data-rental]").textContent = rental;
    form.querySelector("[data-deposit]").textContent = deposit;
    form.querySelector("[data-quote]").textContent = total;
  };
  let request = 0;
  form.updateQuote = async () => {
    const revision = ++request;
    form.quote = null;
    submit.disabled = true;
    showQuote("—", "—", "—");
    message.textContent = "Checking availability…";
    try {
      const window = quoteWindow(Object.fromEntries(new FormData(form)));
      const quote = await api(`/vehicles/${v.id}/quote?${new URLSearchParams(window)}`);
      if (revision !== request || !form.isConnected) return;
      showQuote(money(quote.rental), money(quote.deposit), money(quote.total_due));
      if (quote.total_due > wallet.balance) {
        message.textContent = "This slot is available. Add funds to cover the rental and deposit.";
        return;
      }
      message.textContent = "Available for this time slot.";
      form.quote = {rate: quote.rate, deposit: quote.deposit, ...window};
      submit.disabled = false;
    } catch (error) {
      if (revision === request && form.isConnected) message.textContent = error.message;
    }
  };
  form.addEventListener("input", form.updateQuote);
  void form.updateQuote();
}

function findBooking(id) {
  const booking = state.bookings.find(item => item.id === Number(id));
  if (!booking) throw new Error("Open My bookings and try again.");
  return booking;
}

export async function bookings() {
  const [bookings, penalties] = await Promise.all([api("/bookings"), api("/penalties")]);
  state.bookings = bookings;
  const cards = bookings.map(b => {
    const confirmed = b.status === "confirmed" && Date.parse(b.end_at) > Date.now();
    const cancel = confirmed && Date.parse(b.start_at) > Date.now();
    const actions = [
      confirmed ? button(`${icon("qr")} Pickup QR`, "qr", b.id, "small") : "",
      cancel ? button("Cancel booking", "cancel", b.id, "secondary small") : "",
      b.status === "active" ? button("Extend return", "extend", b.id, "small") : "",
    ].join("");
    const displayStatus = b.status === "confirmed" && !confirmed ? "missed" : b.status;
    return `<article class="card booking-card"><div class="split"><h3>${escape(b.vehicle)}</h3>${status(displayStatus)}</div>
    <div class="split"><p>${escape(b.location)} · Booking #${b.id}</p>${mapLink(b.map_query, true)}</div>
    <p class="muted">Pickup ${date(b.start_at)} IST<br>Return ${date(b.end_at)} IST</p>
    <div class="split"><div><strong>${money(b.total)} rental</strong>
    ${b.deposit ? `<p class="muted">Deposit ${money(b.deposit)} · ${["cancelled", "completed"].includes(b.status) ? "refunded" : "held"}</p>` : ""}
    </div><div class="actions">${actions}</div></div></article>`;
  }).join("");
  const penaltyRows = penalties.map(p => [
    `<strong>${escape(p.reason)}</strong><small>${escape(p.vehicle)} · #${p.booking_id}</small>`,
    money(p.amount), status(p.status),
    p.status === "pending" ? button("Pay from wallet", "pay-penalty", p.id, "small") : date(p.paid_at),
  ]);
  return heading("My bookings", "Pickup times, extensions, cancellations, and charges.", homeButton)
    + (cards ? `<div class="booking-list">${cards}</div>` : empty("No bookings yet", "Your rentals will appear here.", homeButton))
    + `<section class="section"><div class="section-head"><h2>Penalties</h2></div>
    ${penaltyRows.length ? table(["Charge", "Amount", "Status", ""], penaltyRows, "Booking penalties") :
    empty("No penalties", "Any late-return or other shop charges will appear here.")}</section>`;
}

export async function wallet() {
  const data = await api("/wallet");
  state.wallet = data;
  const list = data.transactions.map(row => [
    `<strong>${escape(transactionLabel(row.kind))}</strong>${row.booking_id ? `<small>Booking #${row.booking_id}</small>` : ""}`,
    date(row.created_at), `<span class="${row.amount > 0 ? "money-plus" : ""}">
    ${row.amount > 0 ? "+" : "−"}${money(Math.abs(row.amount))}</span>`,
  ]);
  const pending = data.pending.map(p => [
    money(p.amount), date(p.created_at), button("Check status", "recheck", p.id, "small secondary"),
  ]);
  return heading("Wallet", "Use your balance for rentals, extensions, and penalties.")
    + `<article class="card"><div class="split"><div><p>Available balance</p><div class="price">${money(data.balance)}</div>
      </div>${data.mode === "off" ? "" : button(`${icon("plus")} Add funds`, "topup", "", "")}</div>
      ${data.mode === "off" ? "" : `<p class="muted">${paymentTitle(data.mode)} · no real money moves</p>`}</article>`
    + (pending.length ? `<section class="section"><div class="section-head"><h2>Pending top-ups</h2></div>
       ${table(["Amount", "Created", ""], pending, "Pending top-ups")}</section>` : "")
    + `<section class="section"><div class="section-head"><h2>Transaction history</h2></div>
      ${list.length ? table(["Transaction", "Date (IST)", "Amount"], list, "Wallet history") :
        empty("No transactions yet", "Payments and refunds will appear here.")}</section>`;
}

export async function verification() {
  await refreshUser();
  const current = state.user.verification;
  const approved = current.status === "approved";
  const pending = current.status === "pending";
  const message = {
    approved: "Your licence and face verification have been approved. You can book a ride.",
    pending: "An administrator will review your licence image and face challenge. Check back here for the decision.",
    rejected: "Your submission needs another review. Submit a new licence image and face clip.",
    unverified: "Upload a licence image and record a short live camera challenge.",
  }[current.status];
  return heading("Identity verification", "Verification is required before your first rental.")
    + `<section class="card stack"><div class="split"><h2>Driving licence &amp; face check</h2>${status(current.status)}</div>
      <p>${message}</p>${current.notes ? `<div class="banner">${escape(current.notes)}</div>` : ""}
      ${current.licence_hint ? `<p class="muted">Licence ending in ${escape(current.licence_hint)}</p>` : ""}
      <div class="actions">${approved ? homeButton : pending ? button("Refresh status", "refresh") :
      button("Start verification", "verify", "", "")}</div></section>`;
}

async function startVerification() {
  const challenge = await api("/verification/challenge", {method: "POST"});
  open("Verify your identity", `<form class="stack" data-form="verification">
    ${input("licence_number", "Driving licence number", "text", "", 'required maxlength="32" autocomplete="off"')}
    ${input("licence", "Licence photo (JPG or PNG, up to 4 MB)", "file", "", 'accept="image/jpeg,image/png" required')}
    <div class="banner">Look into the camera and say these digits aloud.
    <div class="challenge">${escape(challenge.phrase)}</div>
    <small>Challenge expires at ${date(challenge.expires_at)} IST.</small></div>
    <video class="camera" playsinline muted hidden></video>
    <div class="actions"><button class="btn secondary" type="button" data-record>Start camera &amp; record</button>
    <span class="muted" role="status" data-camera-status></span></div>
    <label class="check"><input name="consent" type="checkbox" required>
      I consent to an administrator reviewing these files to check my identity. Use sample proof when demonstrating this project.</label>
    ${formButton("Submit for review")}</form>`);
  const form = modalBody.querySelector("form");
  const preview = form.querySelector("video");
  const recordButton = form.querySelector("[data-record]");
  const note = form.querySelector("[data-camera-status]");
  form.challenge = challenge.token;
  let stream;
  let timer;
  let alive = true;
  onClose(() => {
    alive = false;
    clearTimeout(timer);
    stream?.getTracks().forEach(track => track.stop());
  });
  recordButton.onclick = async () => {
    recordButton.disabled = true;
    form.clip = null;
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
        throw new Error("Webcam recording needs a supported browser on localhost or HTTPS.");
      }
      stream = await navigator.mediaDevices.getUserMedia({
        video: {width: {ideal: 640}, height: {ideal: 480}, facingMode: "user"}, audio: true,
      });
      if (!alive) { stream.getTracks().forEach(track => track.stop()); return; }
      preview.srcObject = stream;
      preview.hidden = false;
      await preview.play();
      if (!alive) return;
      const type = ["video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
        .find(value => MediaRecorder.isTypeSupported(value));
      if (!type) throw new Error("This browser cannot record WebM or MP4.");
      const recorder = new MediaRecorder(stream, {mimeType: type, videoBitsPerSecond: 800_000});
      const chunks = [];
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      recorder.onstop = () => {
        stream.getTracks().forEach(track => track.stop());
        preview.srcObject = null;
        if (!alive) return;
        const mime = recorder.mimeType.split(";")[0];
        form.clip = new Blob(chunks, {type: mime});
        preview.src = objectUrl(form.clip);
        preview.controls = true;
        preview.muted = false;
        note.textContent = "Clip captured. Review it before submitting.";
        recordButton.textContent = "Record again";
        recordButton.disabled = false;
      };
      preview.controls = false;
      preview.muted = true;
      recorder.start();
      note.textContent = "Recording for seven seconds. Say the digits now.";
      timer = setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, 7000);
    } catch (error) {
      stream?.getTracks().forEach(track => track.stop());
      if (alive) {
        note.textContent = error.message;
        recordButton.disabled = false;
      }
    }
  };
}

let checkoutScript;
function loadCheckout() {
  if (window.Razorpay) return Promise.resolve();
  if (!checkoutScript) {
    checkoutScript = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://checkout.razorpay.com/v1/checkout.js";
      script.onload = resolve;
      script.onerror = () => { checkoutScript = null; script.remove(); reject(new Error("Couldn't load Razorpay test checkout.")); };
      document.head.append(script);
    });
  }
  return checkoutScript;
}

export const actions = {
  explore: () => document.querySelector("#ride-search")?.scrollIntoView({behavior: "smooth", block: "start"}),
  filter: async (value, ctx) => {
    state.filter = value;
    const form = document.querySelector("#ride-search");
    if (form) state.search = Object.fromEntries(new FormData(form));
    await ctx.draw();
    document.querySelector(`[data-action="filter"][data-value="${state.filter}"]`)?.focus({preventScroll: true});
  },
  "clear-search": async (_value, ctx) => {
    state.search = {location: "", start_at: "", end_at: ""};
    state.filter = "";
    await ctx.draw();
  },
  book: (id, ctx) => bookDialog(id, ctx.login),
  qr: async (id) => {
    const b = findBooking(id);
    const image = await api(`/bookings/${id}/pickup-qr`, {blob: true});
    open(`Pickup QR · Booking #${id}`, `<div class="stack"><p>Show this QR to the shopkeeper. Share the pickup OTP after they scan.</p>
      <img class="qr-image" data-qr alt="Booking pickup QR code">
      <div class="banner"><strong>Pickup OTP</strong><div data-otp role="status">Waiting for the shopkeeper to scan.</div></div>
      <p class="muted">Fallback QR code</p><code class="code">${escape(b.pickup_code)}</code></div>`);
    modalBody.querySelector("[data-qr]").src = objectUrl(image);
    const result = modalBody.querySelector("[data-otp]");
    let active = true;
    let timer;
    onClose(() => { active = false; clearTimeout(timer); });
    const poll = async () => {
      let message;
      let keepPolling = true;
      try {
        const data = await api(`/bookings/${id}/pickup-otp`);
        result.classList.toggle("pickup-otp", data.status === "ready");
        message = {
          ready: data.otp,
          waiting: "Waiting for the shopkeeper to scan.",
          expired: "The code expired or ran out of attempts. Ask the shopkeeper to rescan once it expires.",
          unavailable: "The pickup code is no longer active.",
        }[data.status];
        keepPolling = data.status !== "unavailable";
      } catch (error) {
        result.classList.remove("pickup-otp");
        message = error.message;
        keepPolling = error.status !== 401 && error.status !== 404;
      }
      if (!active) return;
      if (result.textContent !== message) result.textContent = message;
      if (keepPolling) timer = setTimeout(poll, 2000);
    };
    void poll();
  },
  cancel: (id) => {
    const b = findBooking(id);
    open("Cancel booking?", `<form class="stack" data-form="cancel" data-id="${id}">
      <p>${money(b.total + b.deposit)} will be returned to your MotoLane wallet
      ${b.deposit ? `(${money(b.total)} rental and ${money(b.deposit)} security deposit)` : ""}.</p>
      ${formButton("Cancel & refund", "danger")}</form>`);
  },
  extend: (id) => {
    const b = findBooking(id);
    const next = Math.max(Date.parse(b.end_at) + 3600_000, Date.now() + 3600_000);
    open("Extend return time", `<form class="stack" data-form="extend" data-id="${id}">
      <p>Current return ${date(b.end_at)} IST. Extra rental time is paid from your wallet.</p>
      ${input("end_at", "New return time (IST)", "datetime-local", istInput(next), "required")}
      ${formButton("Confirm extension")}</form>`);
  },
  "pay-penalty": (id) => open("Pay penalty", `<form data-form="pay-penalty" data-id="${id}" class="stack">
    <p>The amount will be debited from your wallet.</p>${formButton("Confirm payment")}</form>`),
  topup: () => open("Add wallet funds", `<form class="stack" data-form="topup">
    <div class="banner">${paymentTitle(state.wallet.mode)}. Use demo funds for this project.</div>
    ${input("amount", "Amount in ₹", "number", "200", 'min="1" max="5000" step=".01" required')}
    ${formButton(state.wallet.mode === "demo" ? "Add demo funds" : "Open Razorpay test checkout")}</form>`),
  recheck: async (id, ctx) => {
    const result = await api(`/wallet/topups/${id}/recheck`, {method: "POST"});
    notice(result.status === "paid" ? "Payment credited." : "This payment is still pending.");
    await ctx.draw();
  },
  verify: startVerification,
};

export const forms = {
  search: async (data, _form, ctx) => {
    if (data.start_at || data.end_at) quoteWindow(data);
    state.search = data;
    await ctx.draw();
  },
  reserve: async (data, form, ctx) => {
    const slot = quoteWindow(data);
    const quote = form.quote;
    if (!quote || quote.start_at !== slot.start_at || quote.end_at !== slot.end_at) {
      throw new Error("Wait for an available quote before booking.");
    }
    let result;
    try {
      result = await api("/bookings", {method: "POST", data: {
        ...slot, vehicle_id: Number(form.dataset.id), expected_rate: quote.rate, expected_deposit: quote.deposit,
      }});
    } catch (error) {
      if (error.status === 409) {
        form.quote = null;
        setTimeout(() => { if (form.isConnected) void form.updateQuote(); }, 0);
      }
      throw error;
    }
    close();
    go("bookings");
    notice(`Booking #${result.id} confirmed.`);
  },
  cancel: async (_data, form, ctx) => {
    await api(`/bookings/${form.dataset.id}/cancel`, {method: "POST"});
    await ctx.finish("Booking cancelled and wallet refunded.");
  },
  extend: async (data, form, ctx) => {
    await api(`/bookings/${form.dataset.id}/extend`, {method: "POST", data: {end_at: toInstant(data.end_at)}});
    await ctx.finish("Return time extended.");
  },
  "pay-penalty": async (_data, form, ctx) => {
    await api(`/penalties/${form.dataset.id}/pay`, {method: "POST"});
    await ctx.finish("Penalty paid.");
  },
  topup: async (data, form, ctx) => {
    if (form.lastAmount !== data.amount) {
      form.lastAmount = data.amount;
      form.paymentKey = crypto.randomUUID();
    }
    if (state.wallet.mode === "razorpay") await loadCheckout();
    const result = await api("/wallet/topups", {
      method: "POST", data: {amount: amountPaise(data.amount)}, headers: {"Idempotency-Key": form.paymentKey},
    });
    if (result.status === "paid") {
      await ctx.finish("Funds added to your wallet.");
      return;
    }
    close();
    await ctx.draw();
    const checkout = new window.Razorpay({
      key: result.key, order_id: result.order, amount: result.amount,
      currency: "INR", name: "MotoLane", description: "Test wallet top-up",
      handler: async details => {
        try {
          await api(`/wallet/topups/${result.id}/confirm`, {method: "POST", data: details});
          await ctx.finish("Test payment credited.");
        } catch (error) {
          notice(`${error.message} Use Check status in the Wallet to retry.`, true);
        }
      },
    });
    checkout.on("payment.failed", () => notice("The test payment failed. You can try another top-up.", true));
    checkout.open();
  },
  verification: async (_data, form, ctx) => {
    if (!form.clip) throw new Error("Record the face challenge first.");
    const data = new FormData(form);
    data.set("consent", "true");
    data.set("challenge_token", form.challenge);
    data.set("face", form.clip, form.clip.type === "video/mp4" ? "face.mp4" : "face.webm");
    await api("/verification", {method: "POST", data});
    await ctx.finish("Verification sent for review.");
  },
};
