// SPDX-License-Identifier: AGPL-3.0-only
"use strict";

(() => {
  const POLL_MS = 15000;
  const STALE_MS = 35000;
  const MODELS = {
    "ad5m": "Adventurer 5M",
    "ad5m-pro": "Adventurer 5M Pro",
    "ad5x": "AD5X",
    "c5": "Creator 5",
    "c5-pro": "Creator 5 Pro",
  };
  const STATES = {
    standby: "Idle",
    printing: "Printing",
    paused: "Paused",
    complete: "Complete",
    cancelled: "Cancelled",
    error: "Error",
    demo: "Demo data",
  };
  const PHASES = {
    pending: ["Waiting for review", "step-review", "Check the filament below before you send this file."],
    unconfirmed: ["Unconfirmed", "step-sent", "The transfer was not confirmed. Check the printer file list before any retry. To try again, clear this job and send it from Bambu Studio."],
    uploaded: ["Sent", "step-sent", "The printer accepted the file. No print was started. Clear this job to receive the next one."],
  };
  const UNCONFIRMED = "Upload unconfirmed. Check the printer file list before any retry.";

  const $ = (id) => document.getElementById(id);

  let data = null;
  let fresh = false;
  let fetchedAt = 0;
  let pending = null;
  let busy = false;
  let locked = false;
  let reviewKey = "";
  let jobId = "";

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function say(text) {
    $("message").textContent = text;
    $("message").hidden = !text;
  }

  async function request(path, { method = "GET", headers = {}, timeout = 20000 } = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(path, {
        method,
        headers,
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: controller.signal,
      });
      let body = null;
      try {
        body = await response.json();
      } catch {
        body = null;
      }
      return { status: response.status, body };
    } finally {
      clearTimeout(timer);
    }
  }

  function valid(d) {
    if (!d || !d.layout || !["single", "ifs", "heads"].includes(d.layout.kind)) return false;
    if (!Number.isInteger(d.layout.count) || typeof d.upload !== "boolean") return false;
    if (!Array.isArray(d.issues)) return false;
    const p = d.printer;
    if (p !== null && !(p && typeof p.state === "string" && Array.isArray(p.slots) && Array.isArray(p.temperatures))) {
      return false;
    }
    const j = d.job;
    return j === null || Boolean(
      j && typeof j.id === "string" && /^[0-9a-f]+$/.test(j.id) && Object.hasOwn(PHASES, j.phase) &&
      Array.isArray(j.tools) && Array.isArray(j.materials) && Array.isArray(j.colors)
    );
  }

  function refresh() {
    if (pending) return pending;
    pending = (async () => {
      try {
        const { status, body } = await request("/status", { headers: { "X-Studio": "1" } });
        if (status === 401) {
          lock();
          return;
        }
        if (status !== 200 || !valid(body)) throw new Error("status");
        locked = false;
        data = body;
        fresh = true;
        fetchedAt = Date.now();
      } catch {
        fresh = false;
      } finally {
        pending = null;
      }
      render();
    })();
    return pending;
  }

  function lock() {
    locked = true;
    data = null;
    fresh = false;
    reviewKey = "";
    jobId = "";
    $("reviewed").checked = false;
    for (const id of ["temps", "inputs", "tools", "issues"]) $(id).replaceChildren();
    $("job-name").textContent = "";
    $("job-meta").textContent = "";
    $("dashboard").hidden = true;
    $("login").hidden = false;
    $("banner").hidden = true;
  }

  function isFresh() {
    return fresh && Date.now() - fetchedAt < STALE_MS;
  }

  // Everything required to send, apart from the person's own confirmation.
  function eligible() {
    return Boolean(
      !locked && isFresh() && data.upload && data.job && data.job.phase === "pending" &&
      data.printer && data.printer.ready === true && data.issues.length === 0
    );
  }

  function swatch(color) {
    const node = element("span", undefined, "swatch");
    node.setAttribute("aria-hidden", "true");
    if (typeof color === "string" && /^#(?:[0-9a-f]{6}|[0-9a-f]{8})$/i.test(color)) {
      node.style.backgroundColor = color;
    } else {
      node.classList.add("unknown");
    }
    return node;
  }

  function inputName(kind, index) {
    if (kind === "single") return "Manual spool";
    return (kind === "heads" ? "Head " : "Input ") + (index + 1);
  }

  function filamentRow(color, title, detail, note, className) {
    const row = element("li", undefined, className);
    const words = element("div");
    words.append(element("strong", title), element("span", detail));
    if (note) words.append(element("span", note, "fine"));
    row.append(swatch(color), words);
    return row;
  }

  function renderInputs() {
    const { layout, printer, job } = data;
    if (!printer) {
      $("inputs").replaceChildren(element("li", "Filament inputs are unavailable.", "none"));
      return;
    }
    if (layout.kind === "single") {
      $("inputs").replaceChildren(filamentRow(
        "", "Manual spool", "Z-Mod does not report this spool", "Check it by hand", "inactive"
      ));
      return;
    }
    $("inputs").replaceChildren(...printer.slots.map((slot, index) => {
      const used = Boolean(job && job.tools.includes(index));
      const loaded = slot.loaded === true;
      const detail = loaded
        ? `${slot.material || "Unknown material"} · ${slot.color || "Unknown color"}`
        : "No confirmed filament";
      const note = (loaded ? "Loaded" : "Empty or unconfirmed") + (used ? " · Used by this job" : "");
      return filamentRow(loaded ? slot.color : "", inputName(layout.kind, index), detail, note, used ? "used" : "");
    }));
  }

  function temperatureName(name) {
    if (name === "heater_bed" || name === "Bed") return "Bed";
    if (name === "heater_generic chamber_heater") return "Chamber";
    const match = /^extruder(\d*)$/.exec(name);
    if (!match) return name;
    return data.layout.kind === "heads" ? `Head ${Number(match[1] || 0) + 1}` : "Nozzle";
  }

  function renderPrinter() {
    const printer = data.printer;
    let label = "Unavailable";
    if (printer) {
      label = STATES[printer.state] || "Unknown";
      if (printer.storage_only) label += " · Storage only";
      else if (!printer.ready && !["printing", "paused"].includes(printer.state)) label += " · Not ready";
    }
    if (!isFresh()) label = "Out of date";
    $("state").textContent = label;
    $("state").classList.toggle("good", Boolean(isFresh() && printer && printer.ready));

    $("temps").replaceChildren(...(printer ? printer.temperatures : []).map(([name, value]) => {
      const box = element("div");
      box.append(
        element("dt", temperatureName(name)),
        element("dd", Number.isFinite(value) ? `${value.toFixed(1)} °C` : "Unknown")
      );
      return box;
    }));

    const moving = Boolean(printer && ["printing", "paused"].includes(printer.state));
    $("progress-row").hidden = !moving;
    if (moving) {
      const value = Math.min(1, Math.max(0, Number(printer.progress) || 0));
      $("progress").value = value;
      $("progress-text").textContent = `${Math.round(value * 100)}% complete`;
    }
    renderInputs();
  }

  function renderJob() {
    const { job, layout, upload, issues } = data;
    $("empty").hidden = Boolean(job);
    $("job").hidden = !job;
    $("phase").hidden = !job;
    if (!job) return;

    const [label, step, note] = PHASES[job.phase];
    $("phase").textContent = busy ? "Working" : label;
    $("phase-note").textContent = note;
    for (const id of ["step-received", "step-review", "step-sent"]) {
      if (id === step) $(id).setAttribute("aria-current", "step");
      else $(id).removeAttribute("aria-current");
    }
    // An unconfirmed transfer must not look like a finished one.
    $("step-sent").textContent = job.phase === "unconfirmed" ? "Unconfirmed" : "On printer";

    $("job-name").textContent = String(job.name);
    const size = Number(job.size) || 0;
    const sizeText = size < 1048576 ? `${Math.ceil(size / 1024)} KB` : `${(size / 1048576).toFixed(1)} MB`;
    $("job-meta").textContent = `${sizeText} · Checksum ${String(job.sha256).slice(0, 12)}`;

    $("tools").replaceChildren(...job.tools.map((tool) => {
      const material = String(job.materials[tool] || "Unknown material");
      const color = String(job.colors[tool] || "");
      const place = layout.kind === "single" ? "Manual spool" : inputName(layout.kind, tool);
      return filamentRow(color, `T${tool} · ${place}`, `${material} · ${color || "Unknown color"}`, "", "");
    }));

    const showIssues = job.phase === "pending" && issues.length > 0;
    $("blocked").hidden = !showIssues;
    $("issues").replaceChildren(...(showIssues ? issues : []).map((issue) => element("li", String(issue))));

    $("preview").hidden = upload || job.phase !== "pending";
    $("approval").hidden = !upload || job.phase !== "pending";
    $("reviewed-text").textContent = layout.kind === "single"
      ? "I loaded the right spool by hand, checked its material and color, and the plate is clear."
      : "I checked each input, material and color, and the plate is clear.";
  }

  function renderControls() {
    const can = eligible() && !busy;
    const box = $("reviewed");
    if (!can) box.checked = false;
    box.disabled = !can;
    $("send").disabled = !(can && box.checked);
    $("discard").disabled = busy || !data || !data.job;
    $("refresh").disabled = busy;
  }

  function render() {
    if (locked) return;
    $("login").hidden = true;
    $("dashboard").hidden = !data;
    const current = isFresh();
    $("banner").hidden = current;
    if (!current) {
      $("banner").textContent = data
        ? "Z-Mod Studio is not answering. This page may be out of date. Sending is turned off."
        : "Cannot reach Z-Mod Studio. Check that it is running.";
    }
    if (!data) return;

    const id = data.job ? data.job.id : "";
    if (id !== jobId) {
      if (id) say("");
      jobId = id;
    }
    // Any change to what was reviewed clears the confirmation.
    const p = data.printer;
    const key = JSON.stringify([
      data.job, data.layout, data.upload, data.issues, p && [p.ready, p.state, p.slots],
    ]);
    if (key !== reviewKey || !current) $("reviewed").checked = false;
    reviewKey = key;

    $("dashboard").classList.toggle("stale", !current);
    $("model").textContent = MODELS[document.body.dataset.model] || document.body.dataset.model;
    $("updated").textContent = `Last updated at ${new Date(fetchedAt).toLocaleTimeString()}`;
    renderPrinter();
    renderJob();
    renderControls();
  }

  async function send() {
    if (busy || !eligible() || !$("reviewed").checked) return;
    const id = data.job.id;
    const key = reviewKey;
    const question = `Send ${data.job.name} to the printer?\n\nThis copies the file. It does not start a print.`;
    if (!window.confirm(question)) {
      $("reviewed").checked = false;
      renderControls();
      return;
    }
    busy = true;
    say("Checking the printer again.");
    render();
    try {
      // Wait out any older request, then read the printer once more.
      if (pending) await pending;
      await refresh();
      if (!eligible() || data.job.id !== id || reviewKey !== key) {
        say("Something changed. Nothing was sent. Review the job again.");
        return;
      }
      say("Sending the file. Keep this page open.");
      let result;
      try {
        result = await request(`/jobs/${id}/upload`, {
          method: "POST", headers: { "X-Studio": "1" }, timeout: 150000,
        });
      } catch {
        say(UNCONFIRMED);
        return;
      }
      if (result.status === 200 && result.body && result.body.ok === true) {
        say("File sent. No print was started.");
      } else if (result.status === 401) {
        say("Pair this browser again. Check the printer file list before any retry.");
        lock();
      } else if (result.body && typeof result.body.error === "string") {
        say(result.body.error);
      } else {
        say(UNCONFIRMED);
      }
    } finally {
      busy = false;
      $("reviewed").checked = false;
      if (pending) await pending;
      await refresh();
      render();
    }
  }

  async function discard() {
    if (busy || !data || !data.job) return;
    const id = data.job.id;
    const warning = data.job.phase === "unconfirmed"
      ? "Check the printer file list first. Clear this job from the inbox?"
      : "Clear this job from the inbox?";
    if (!window.confirm(`${warning}\n\nFiles on the printer stay there.`)) return;
    busy = true;
    render();
    try {
      const { status, body } = await request(`/jobs/${id}/discard`, {
        method: "POST", headers: { "X-Studio": "1" },
      });
      if (status === 200 && body && body.ok === true) say("Job cleared from the inbox.");
      else if (status === 401) lock();
      else say(body && typeof body.error === "string" ? body.error : "The job may still be in the inbox. Refresh to check.");
    } catch {
      say("The job may still be in the inbox. Refresh to check.");
    } finally {
      busy = false;
      if (pending) await pending;
      await refresh();
      render();
    }
  }

  async function pair(event) {
    event.preventDefault();
    const field = $("key");
    const key = field.value.trim();
    field.value = "";
    if (!/^[\x20-\x7e]+$/.test(key)) {
      say("That key was not accepted.");
      return;
    }
    $("pair").disabled = true;
    try {
      const { status, body } = await request("/login", { method: "POST", headers: { "X-Api-Key": key } });
      if (status === 200 && body && body.ok === true) {
        say("");
        if (pending) await pending;
        locked = false;
        await refresh();
      } else {
        say(status === 401 ? "That key was not accepted." : "Pairing failed. Try again.");
      }
    } catch {
      say("Cannot reach Z-Mod Studio. Check that it is running.");
    } finally {
      $("pair").disabled = false;
    }
  }

  $("login-form").addEventListener("submit", pair);
  $("reviewed").addEventListener("change", renderControls);
  $("send").addEventListener("click", send);
  $("discard").addEventListener("click", discard);
  $("refresh").addEventListener("click", () => refresh());

  setInterval(() => {
    if (!busy && !locked) refresh();
  }, POLL_MS);
  // Turns the page stale even when no request has finished.
  setInterval(() => {
    if (!busy && data && fresh && !isFresh()) render();
  }, 2000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !busy && !locked) refresh();
  });

  refresh();
})();
