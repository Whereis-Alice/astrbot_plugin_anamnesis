import { esc } from "./utils.js";

const skins = ["archive", "studio", "pink", "macos", "lightstudio", "paper", "terminal", "ink"];
const accents = ["default", "#1878ed", "#a650df", "#dc327d", "#e44338", "#ef8e12", "#e4b709", "#26a75c", "#858a94"];
const choices = {
  mode: ["system", "light", "dark"],
  wallpaper: ["default", "aurora", "dusk", "forest", "graphite", "none", "image"],
  radius: ["default", "sharp", "round"],
  density: ["default", "compact", "spacious"],
  font: ["default", "serif", "mono"],
};
const label = key => esc(window.t("theme." + key));
const color = value => typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value);
const button = (key, value, html, attributes = "") =>
  `<button type="button" data-appearance="${key}" data-value="${value}" ${attributes}>${html}</button>`;
const segment = key => `<div class="appearance-segment">${choices[key].map(value => button(key, value, label(value))).join("")}</div>`;
const row = key => `<div class="appearance-line"><span>${label(key)}</span>${segment(key)}</div>`;

export function cleanAppearance(raw = {}) {
  const clean = {};
  for (const [key, values] of Object.entries(choices)) {
    clean[key] = values.includes(raw?.[key]) ? raw[key] : values[0];
  }
  clean.skin = skins.includes(raw?.skin) ? raw.skin : "archive";
  clean.accent = color(raw?.accent) ? raw.accent.toLowerCase() : "default";
  clean.glass = Number.isFinite(raw?.glass) ? Math.round(Math.max(0, Math.min(100, raw.glass))) : null;
  clean.css = typeof raw?.css === "string" ? raw.css.slice(0, 32768) : "";
  return clean;
}

function foreground(hex) {
  const channels = hex.slice(1).match(/../g).map(pair => {
    const c = parseInt(pair, 16) / 255;
    return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
  });
  const light = channels[0] * .2126 + channels[1] * .7152 + channels[2] * .0722;
  return light > .179 ? "#070c16" : "#ffffff";
}

async function downscale(file) {
  if (!["image/webp", "image/jpeg", "image/png"].includes(file.type) || file.size > 16 * 1024 ** 2) throw Error();
  const bitmap = await createImageBitmap(file);
  try {
    const scale = Math.min(1, 1920 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", .8);
  } finally { bitmap.close(); }
}

export class Appearance {
  constructor(storage) {
    this.media = window.matchMedia?.("(prefers-color-scheme: dark)");
    this.root = document.documentElement;
    this.keys = {
      skin: storage.key("skin"), theme: storage.key("theme"),
      appearance: storage.key("appearance"), wallpaper: storage.key("wallpaper"),
    };
    this.customStyle = document.createElement("style");
    document.head.append(this.customStyle);
    const get = key => {
      try { return localStorage.getItem(this.keys[key]); } catch { return null; }
    };
    let saved;
    try { saved = JSON.parse(get("appearance")); } catch { /* Use defaults. */ }
    this.prefs = cleanAppearance({ ...saved, skin: get("skin"), mode: get("theme") });
    const image = get("wallpaper");
    this.wallpaper = /^data:image\/jpeg;base64,[a-z0-9+/=]+$/i.test(image) ? image : "";
    if (!this.wallpaper && this.prefs.wallpaper === "image") this.prefs.wallpaper = "default";
    this.ticket = 0;
  }

  init(closeSidebar) {
    this.select = document.getElementById("skin-select");
    this.dialog = document.getElementById("theme-dialog");
    this.select.innerHTML = skins.map(s => `<option value="${s}" data-i18n="skin.${s}">${esc(window.t("skin." + s))}</option>`).join("");
    this.select.addEventListener("change", () => this.change({ skin: this.select.value }));
    document.getElementById("theme-toggle").addEventListener("click", () => {
      const mode = this.root.dataset.theme === "dark" ? "light" : "dark";
      this.change({ mode });
      window.lmShowToast?.(window.t("theme." + mode + "Toast"));
    });
    document.getElementById("theme-customize").addEventListener("click", () => {
      closeSidebar();
      this.render();
      this.dialog.showModal();
    });
    this.media?.addEventListener?.("change", () => this.apply());
    this.dialog.addEventListener("click", event => this.click(event));
    this.dialog.addEventListener("change", event => {
      const input = event.target;
      if (input.files?.[0]) this.importFile(input);
    });
    this.dialog.addEventListener("input", ({ target }) => {
      if (target.id === "theme-accent-custom") this.change({ accent: target.value });
      if (target.id === "theme-glass") this.change({ glass: Number(target.value) });
    });
    this.apply();
  }

  setContext(ctx) {
    if (typeof ctx?.isDark === "boolean") this.hostDark = ctx.isDark;
    this.apply();
  }

  save(key, value) {
    try {
      if (value === null) localStorage.removeItem(this.keys[key]);
      else localStorage.setItem(this.keys[key], value);
    } catch {
      this.status("sessionOnly");
    }
  }

  change(patch) {
    this.prefs = cleanAppearance({ ...this.prefs, ...patch });
    const { skin, mode, ...custom } = this.prefs;
    this.save("skin", skin);
    this.save("theme", mode);
    this.save("appearance", JSON.stringify(custom));
    this.apply();
  }

  apply() {
    const { root, prefs: p } = this;
    const dark = p.mode === "system" ? this.hostDark ?? this.media?.matches : p.mode === "dark";
    root.dataset.theme = dark ? "dark" : "light";
    root.style.colorScheme = root.dataset.theme;
    for (const key of ["skin", "font", "density", "radius", "wallpaper"]) root.dataset[key] = p[key];
    document.getElementById("theme-icon-dark")?.classList.toggle("hidden", !dark);
    document.getElementById("theme-icon-light")?.classList.toggle("hidden", Boolean(dark));
    const set = (key, value) => value ? root.style.setProperty("--" + key, value) : root.style.removeProperty("--" + key);
    const custom = color(p.accent);
    set("action", custom && p.accent);
    set("action-hover", custom && "color-mix(in srgb,var(--action),var(--text-primary) 15%)");
    set("action-text", custom && foreground(p.accent));
    set("accent", custom && "color-mix(in srgb,var(--action),var(--text-primary) 32%)");
    set("accent-light", custom && "color-mix(in srgb,var(--action) 14%,var(--bg-card))");
    set("local-wallpaper", p.wallpaper === "image" && this.wallpaper && `url("${this.wallpaper}")`);
    const glass = p.glass ?? (p.skin === "macos" ? 65 : 0);
    root.toggleAttribute("data-glass", glass > 0);
    set("glass-alpha", (100 - glass * .38) + "%");
    set("glass-blur", Math.round(glass * .24) + "px");
    if (this.customStyle.textContent !== p.css) this.customStyle.textContent = p.css;
    if (this.select) this.select.value = p.skin;
    if (this.dialog?.childElementCount) {
      this.dialog.querySelectorAll("[data-appearance]").forEach(el => {
        el.setAttribute("aria-pressed", String(p[el.dataset.appearance] === el.dataset.value));
      });
      this.dialog.querySelector("#theme-glass").value = glass;
      this.dialog.querySelector("#theme-strength").textContent = glass + "%";
      this.dialog.querySelector("#theme-accent-custom").value = custom ? p.accent : "#537fe0";
      this.dialog.querySelector("[data-value=image]").hidden = !this.wallpaper;
    }
    window.Graph2D?.animator?.wake();
  }

  render() {
    const swatches = skins.map(key =>
      button("skin", key, `<span class="theme-swatch" aria-hidden="true"><i></i><i></i><i></i><i></i></span>${esc(window.t("skin." + key))}`)
    ).join("");
    const dots = accents.map(value => button("accent", value, "",
      `aria-label="${value === "default" ? label("default") : value}" style="--dot:${value === "default" ? "transparent" : value}"`)).join("");
    const wallpapers = choices.wallpaper.map(key =>
      button("wallpaper", key, "", `title="${label(key)}" aria-label="${label(key)}"`)).join("");
    this.dialog.innerHTML = `<header>
      <h2 id="theme-title">${label("title")}</h2>
      <div class="appearance-segment"><button data-tab="basic" aria-pressed="true">${label("basic")}</button><button data-tab="extra" aria-pressed="false">${label("extra")}</button></div>
      <form method="dialog"><button class="btn btn-primary btn-sm">${esc(window.t("common.close"))}</button></form>
    </header>
    <p role="status" id="theme-status" hidden></p>
    <div class="appearance-content" id="theme-basic">
      <fieldset><legend>${label("style")}</legend><div class="theme-presets">${swatches}</div></fieldset>
      <fieldset><legend>${label("mode")}</legend>${segment("mode")}</fieldset>
      <fieldset><legend>${label("accent")}</legend><div class="theme-colors">${dots}
        <label class="theme-spectrum" title="${label("customColor")}"><input type="color" id="theme-accent-custom" aria-label="${label("customColor")}"></label>
      </div></fieldset>
      <fieldset><legend>${label("wallpaper")}</legend><div class="theme-wallpapers">${wallpapers}
        <button type="button" class="btn btn-secondary btn-sm" data-action="image"><i data-lucide="upload" aria-hidden="true"></i>${label("image")}</button>
        <input type="file" id="theme-image" accept="image/jpeg,image/png,image/webp" hidden>
      </div></fieldset>
      <div class="appearance-lines"><label class="appearance-line">${label("glass")}<span><output id="theme-strength"></output><input type="range" id="theme-glass" min="0" max="100" step="1"></span></label>
        ${row("radius")}${row("density")}${row("font")}
      </div>
    </div>
    <div class="appearance-content" id="theme-extra" hidden>
      <label for="theme-css">${label("css")}</label>
      <textarea id="theme-css" class="input textarea" rows="9" maxlength="32768" spellcheck="false" placeholder=":root { --accent: #8764cc; }">${esc(this.prefs.css)}</textarea>
      <button class="btn btn-secondary" data-action="applyCss">${label("applyCss")}</button>
      <p>${label("local")}</p>
      <div class="theme-file-actions">
        <input type="file" id="theme-import" accept=".json,application/json" hidden>
        ${["import","export","reset"].map(key => `<button class="btn btn-secondary" data-action="${key}">${label(key)}</button>`).join("")}
      </div>
    </div>`;
    this.apply();
    window.lmHydrateIcons?.();
  }

  status(key) {
    const status = this.dialog.querySelector("#theme-status");
    if (!status) return;
    status.textContent = key ? window.t("theme." + key) : "";
    status.hidden = !key;
  }

  click(event) {
    const target = event.target.closest("button");
    if (!target) return;
    const { appearance, value, tab, action } = target.dataset;
    if (tab) {
      for (const el of this.dialog.querySelectorAll("[data-tab]")) {
        const active = el.dataset.tab === tab;
        el.setAttribute("aria-pressed", String(active));
        this.dialog.querySelector("#theme-" + el.dataset.tab).hidden = !active;
      }
    }
    if (appearance) this.change({ [appearance]: value });
    if (action === "image" || action === "import") this.dialog.querySelector("#theme-" + action).click();
    if (action === "applyCss") this.change({ css: this.dialog.querySelector("#theme-css").value });
    if (action === "reset") {
      ++this.ticket;
      this.wallpaper = "";
      this.save("wallpaper", null);
      this.change(cleanAppearance());
      this.dialog.querySelector("#theme-css").value = "";
    }
    if (action === "export") {
      const { skin, mode, css, ...custom } = this.prefs;
      if (custom.wallpaper === "image") custom.wallpaper = "default";
      const data = JSON.stringify({ app: "Anamnesis", style: skin, mode, custom, css }, null, 2);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([data], { type: "application/json" }));
      link.download = "anamnesis-theme.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    }
  }

  async importFile(input) {
    const file = input.files[0], ticket = ++this.ticket;
    input.value = "";
    this.status("");
    try {
      if (input.id === "theme-image") {
        const image = await downscale(file);
        if (ticket !== this.ticket) return;
        this.wallpaper = image;
        this.save("wallpaper", image);
        this.change({ wallpaper: "image" });
      } else {
        if (file.size > 256 * 1024) throw Error();
        const data = JSON.parse(await file.text());
        if (ticket !== this.ticket) return;
        if (!skins.includes(data?.style)) throw Error();
        // An imported stylesheet stays in the editor until the user applies it.
        const skin = data.style === "studio" && data.app !== "Anamnesis" ? "lightstudio" : data.style;
        const next = cleanAppearance({ ...data.custom, skin, mode: data.mode, css: this.prefs.css });
        if (next.wallpaper === "image" && !this.wallpaper) next.wallpaper = "default";
        this.change(next);
        this.dialog.querySelector("#theme-css").value = cleanAppearance(data).css;
        this.status("imported");
      }
    } catch { this.status("badFile"); }
  }
}
