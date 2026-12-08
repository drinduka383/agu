(() => {
  const boot = JSON.parse(document.getElementById("agu-bootstrap").textContent);
  const csrf = boot.csrf;
  const schema = boot.schema;
  const state = boot.state;

  const broadKeys = new Set(schema.broad_keys || []);
  const topicLabels = new Map(schema.topics.map((t) => [t.key, t.label]));
  const langLabels = new Map(schema.languages.map((l) => [l.code, l.label]));
  const localCatLabels = new Map(schema.local_categories.map((c) => [c.key, c.label]));
  const resLabels = new Map(schema.research_sources.map((s) => [s.id, s.label]));
  const kagiLabels = new Map(schema.kagi_categories.map((c) => [c.id, c.label]));

  let activeSection = "general";
  let searchQuery = "";
  let isValid = false;
  let lastError = "";
  let lastToml = "";
  let savedResult = null;
  let validateTimer = null;
  let scrollObserver = null;

  let showCustomPace = false;
  let showTopicSuggestions = false;
  let showStarterFeeds = false;
  let showRawConfig = false;
  const editingFeeds = new Set();

  if (!boot.exists && state.edition.timezone === "UTC") {
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      if (tz && tz.includes("/")) state.edition.timezone = tz;
    } catch (_) {}
  }

  // Basecoat dark mode uses class="dark" on <html>
  const rootEl = document.documentElement;
  let darkMode = Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
  rootEl.classList.toggle("dark", darkMode);

  const $ = (id) => document.getElementById(id);
  $("mode-badge").textContent = boot.fresh ? "fresh" : boot.target_name;

  const ICONS = {
    general: '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>',
    interests: '<circle cx="12" cy="12" r="9"/><path d="m12 8 1.2 2.8 2.8 1.2-2.8 1.2L12 16l-1.2-2.8L8 12l2.8-1.2z"/>',
    local: '<path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/>',
    sources: '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/>',
    delivery: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/>',
    config: '<path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><polyline points="14 2 14 8 20 8"/>',
    search: '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
    moon: '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  };

  function iconSvg(name, size = 15) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("width", String(size));
    svg.setAttribute("height", String(size));
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.8");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.innerHTML = ICONS[name] || "";
    return svg;
  }

  function renderThemeButton() {
    const btn = $("theme-btn");
    btn.textContent = "";
    btn.appendChild(iconSvg(darkMode ? "sun" : "moon", 15));
  }
  $("search-icon").appendChild(iconSvg("search", 14));
  renderThemeButton();

  $("theme-btn").addEventListener("click", () => {
    darkMode = !darkMode;
    rootEl.classList.toggle("dark", darkMode);
    renderThemeButton();
  });

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v === true ? "" : String(v));
      }
    }
    for (const c of children) {
      if (c === null || c === undefined || c === false) continue;
      node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    }
    return node;
  }

  function toast(message) {
    const host = $("toast-host");
    const node = el("div", { class: "toast", text: message });
    host.appendChild(node);
    setTimeout(() => { node.remove(); }, 2500);
  }

  function prettyTopic(key) {
    return topicLabels.get(key) || key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function allTopics() {
    const out = [];
    for (const [k, w] of Object.entries(state.profile.broad_interests || {})) out.push({ key: k, weight: Number(w), bucket: "broad" });
    for (const [k, w] of Object.entries(state.profile.specific_interests || {})) out.push({ key: k, weight: Number(w), bucket: "specific" });
    return out;
  }

  function sourceCount() {
    return state.feeds.filter((f) => (f.url || "").trim()).length
      + (state.providers.kagi.enabled ? 1 : 0)
      + (state.providers.research.enabled ? 1 : 0);
  }

  function addTopic(raw) {
    const key = raw.trim().toLowerCase().replace(/\s+/g, "_");
    if (!key || key === "world") return;
    if (broadKeys.has(key)) {
      delete state.profile.specific_interests[key];
      state.profile.broad_interests[key] = state.profile.broad_interests[key] || 2;
    } else {
      delete state.profile.broad_interests[key];
      state.profile.specific_interests[key] = state.profile.specific_interests[key] || 2;
    }
    renderAll();
    scheduleValidate();
  }

  // Native Basecoat Switch (<input type="checkbox" role="switch" class="input">)
  function makeSwitch(checked, onChange, ariaLabel) {
    const inp = el("input", {
      type: "checkbox",
      role: "switch",
      class: "input",
      checked,
      "aria-label": ariaLabel,
    });
    inp.addEventListener("change", () => {
      onChange(inp.checked);
      renderAll();
      scheduleValidate();
    });
    return inp;
  }

  // Native Basecoat Segmented Tabs (<div class="tabs"><div role="tablist">...)
  function makeTabs(options, current, onPick, extraClass = "") {
    const list = el("div", { role: "tablist" },
      ...options.map((opt) => el("button", {
        type: "button",
        role: "tab",
        "aria-selected": opt.value === current ? "true" : "false",
        text: opt.label,
        onclick: () => {
          onPick(opt.value);
          renderAll();
          scheduleValidate();
        },
      }))
    );
    return el("div", { class: "tabs" + (extraClass ? " " + extraClass : "") }, list);
  }

  // Pixel-aligned Basecoat removable badge with SVG X icon
  function makeBadge(label, onRemove) {
    return el("span", { class: "badge" + (onRemove ? " removable" : ""), "data-variant": "secondary" },
      label,
      onRemove ? el("button", {
        type: "button",
        class: "badge-remove",
        "aria-label": "Remove " + label,
        onclick: onRemove,
      }, iconSvg("x", 12)) : null
    );
  }

  function makeSettingRow(title, desc, ctrl, body, keywords = "") {
    return {
      searchText: (title + " " + (desc || "") + " " + keywords).toLowerCase(),
      node: el("div", { class: "setting-row" },
        el("div", { class: "setting-main" },
          el("div", { class: "setting-copy" },
            el("p", { class: "setting-title", text: title }),
            desc ? el("p", { class: "setting-desc", text: desc }) : null
          ),
          ctrl ? el("div", { class: "setting-ctrl" }, ctrl) : null
        ),
        body ? el("div", { class: "setting-body" }, body) : null
      ),
    };
  }

  function miniField(label, inputEl) {
    return el("label", { class: "field-stack" }, label, inputEl);
  }

  function buildSectionModels() {
    // 1. General
    const presets = [
      { value: "brief", label: "7m", min: 6, target: 7, max: 9 },
      { value: "classic", label: "11m", min: 8, target: 11, max: 14 },
      { value: "long", label: "16m", min: 12, target: 16, max: 20 },
    ];
    const matched = presets.find((p) =>
      state.edition.minimum_minutes === p.min
      && state.edition.target_minutes === p.target
      && state.edition.maximum_minutes === p.max
    );
    const paceTabs = makeTabs(presets, matched ? matched.value : "", (val) => {
      const p = presets.find((x) => x.value === val);
      if (!p) return;
      state.edition.minimum_minutes = p.min;
      state.edition.target_minutes = p.target;
      state.edition.maximum_minutes = p.max;
      showCustomPace = false;
    });
    const paceSub = showCustomPace ? el("div", { class: "setting-sub" },
      el("div", { class: "grid-3" },
        miniField("Minimum (min)", el("input", {
          type: "number", class: "input", min: "1", max: "120", value: String(state.edition.minimum_minutes),
          oninput: (e) => { state.edition.minimum_minutes = Number(e.target.value); scheduleValidate(); },
        })),
        miniField("Target (min)", el("input", {
          type: "number", class: "input", min: "1", max: "120", value: String(state.edition.target_minutes),
          oninput: (e) => { state.edition.target_minutes = Number(e.target.value); scheduleValidate(); },
        })),
        miniField("Maximum (min)", el("input", {
          type: "number", class: "input", min: "1", max: "120", value: String(state.edition.maximum_minutes),
          oninput: (e) => { state.edition.maximum_minutes = Number(e.target.value); scheduleValidate(); },
        }))
      )
    ) : null;

    const langs = state.edition.languages || ["en"];
    const langChips = el("div", { class: "chip-list" },
      ...langs.map((code, idx) => makeBadge(
        langLabels.get(code) || code,
        langs.length > 1 ? () => {
          state.edition.languages.splice(idx, 1);
          state.edition.language = state.edition.languages[0];
          renderAll();
          scheduleValidate();
        } : null
      ))
    );
    const langSelect = el("select", {
      class: "select",
      onchange: (e) => {
        const code = e.target.value;
        if (code && !state.edition.languages.includes(code)) {
          state.edition.languages.push(code);
          renderAll();
          scheduleValidate();
        }
        e.target.value = "";
      },
    }, el("option", { value: "", text: "Add language..." }));
    for (const l of schema.languages) {
      if (!langs.includes(l.code)) langSelect.appendChild(el("option", { value: l.code, text: l.label }));
    }
    const customLangIn = el("input", {
      type: "text", class: "input input-fixed", placeholder: "Or code (sv, pl, ar)...",
    });
    customLangIn.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        const code = customLangIn.value.trim();
        if (code && !state.edition.languages.includes(code)) {
          state.edition.languages.push(code);
          customLangIn.value = "";
          renderAll();
          scheduleValidate();
        }
      }
    });

    const generalRows = [
      makeSettingRow(
        "Reading length",
        "Target duration for each morning edition. Underfill is allowed — no filler is added.",
        el("div", { class: "setting-ctrl" },
          paceTabs,
          el("button", {
            type: "button", class: "btn", "data-variant": "ghost", "data-size": "sm",
            text: showCustomPace ? "Done" : "Custom",
            onclick: () => { showCustomPace = !showCustomPace; renderContent(); },
          })
        ),
        paceSub,
        "minutes time duration pace"
      ),
      makeSettingRow(
        "Languages",
        "Stories remain in their original language with matching e-reader hyphenation.",
        null,
        el("div", null, langChips, el("div", { class: "inline-bar" }, langSelect, customLangIn)),
        "multilingual bcp47"
      ),
      makeSettingRow(
        "Edition title",
        "Shown on your cover and title page.",
        el("input", {
          type: "text", class: "input input-fixed", value: state.edition.title || "agu", placeholder: "agu",
          oninput: (e) => { state.edition.title = e.target.value; scheduleValidate(); },
        }),
        null,
        "name publication"
      ),
      makeSettingRow(
        "Timezone",
        "Sets your daily issue date and article freshness window.",
        el("input", {
          type: "text", class: "input input-fixed", value: state.edition.timezone || "UTC", placeholder: "Europe/Berlin",
          oninput: (e) => { state.edition.timezone = e.target.value; scheduleValidate(); },
        }),
        null,
        "clock region iana"
      ),
    ];

    // 2. Interests — reworked as clean priority rows (Light | Regular | Core + Remove icon button)
    const chosen = allTopics();
    const topicListNode = chosen.length ? el("div", { class: "item-list" },
      ...chosen.map((item) => {
        const map = item.bucket === "broad" ? state.profile.broad_interests : state.profile.specific_interests;
        const priTabs = makeTabs(
          [
            { value: 1, label: "Light" },
            { value: 2, label: "Regular" },
            { value: 3, label: "Core" },
          ],
          item.weight,
          (nextWeight) => { map[item.key] = nextWeight; },
          "priority-tabs"
        );
        return el("div", { class: "item-row" },
          el("span", { class: "item-name", text: prettyTopic(item.key) }),
          el("div", { class: "item-actions" },
            priTabs,
            el("button", {
              type: "button",
              class: "btn",
              "data-variant": "ghost",
              "data-size": "icon-xs",
              "aria-label": "Remove " + prettyTopic(item.key),
              onclick: () => { delete map[item.key]; renderAll(); scheduleValidate(); },
            }, iconSvg("x", 13))
          )
        );
      })
    ) : null;

    const topicIn = el("input", {
      type: "text", class: "input input-grow",
      placeholder: "Type a topic and press Enter (e.g. architecture, cinema, biology)",
    });
    const doAddTopic = () => { addTopic(topicIn.value); topicIn.value = ""; };
    topicIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doAddTopic(); } });

    const chosenKeys = new Set(chosen.map((x) => x.key));
    const remainingTopics = schema.topics.filter((t) => !chosenKeys.has(t.key));
    const topicPicker = (showTopicSuggestions && remainingTopics.length) ? el("div", { class: "disclosure-box" },
      ...remainingTopics.map((t) => el("button", {
        type: "button", class: "btn", "data-variant": "outline", "data-size": "xs",
        text: "+ " + t.label,
        onclick: () => addTopic(t.key),
      }))
    ) : null;

    const exList = state.profile.exclusions || [];
    const exChips = exList.length ? el("div", { class: "chip-list" },
      ...exList.map((term, idx) => makeBadge(term, () => {
        state.profile.exclusions.splice(idx, 1);
        renderAll();
        scheduleValidate();
      }))
    ) : null;
    const exIn = el("input", {
      type: "text", class: "input input-grow", placeholder: "Add a word or phrase to block...",
    });
    const doAddEx = () => {
      const v = exIn.value.trim();
      if (!v) return;
      if (!state.profile.exclusions.includes(v)) state.profile.exclusions.push(v);
      exIn.value = "";
      renderAll();
      scheduleValidate();
    };
    exIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doAddEx(); } });

    const interestRows = [
      makeSettingRow(
        "Topics",
        "Add subjects you want to follow and choose how strongly each one should be prioritized.",
        null,
        el("div", null,
          topicListNode,
          el("div", { class: "inline-bar" },
            topicIn,
            el("button", { type: "button", class: "btn", "data-variant": "outline", text: "Add", onclick: doAddTopic }),
            remainingTopics.length ? el("button", {
              type: "button", class: "btn", "data-variant": "ghost",
              text: showTopicSuggestions ? "Hide suggestions" : "Suggestions",
              onclick: () => { showTopicSuggestions = !showTopicSuggestions; renderContent(); },
            }) : null
          ),
          topicPicker
        ),
        "subjects interests broad specific priority core"
      ),
      makeSettingRow(
        "World news",
        "Include major international developments alongside your topics.",
        makeTabs([
          { value: 0, label: "Off" },
          { value: 1, label: "Light" },
          { value: 2, label: "Regular" },
          { value: 3, label: "Core" },
        ], Number(state.profile.world_news_appetite || 0), (v) => { state.profile.world_news_appetite = v; }),
        null,
        "international global appetite"
      ),
      makeSettingRow(
        "Exclusions",
        "Never include stories matching these words or phrases.",
        null,
        el("div", null,
          exChips,
          el("div", { class: "inline-bar" },
            exIn,
            el("button", { type: "button", class: "btn", "data-variant": "outline", text: "Block", onclick: doAddEx })
          )
        ),
        "filter mute hide block"
      ),
    ];

    // 3. Local
    const policy = state.profile.local_information.policy || "none";
    const policySel = el("select", {
      class: "select",
      onchange: (e) => {
        const p = e.target.value;
        state.profile.local_information.policy = p;
        state.profile.local_information.appetite = p === "none" ? 0 : (p === "ordinary" ? 3 : (p === "utility_only" ? 2 : 1));
        renderAll();
        scheduleValidate();
      },
    },
      el("option", { value: "none", text: "Off", selected: policy === "none" }),
      el("option", { value: "utility_only", text: "Practical & civic", selected: policy === "utility_only" }),
      el("option", { value: "ordinary", text: "Full local news", selected: policy === "ordinary" }),
      el("option", { value: "exception_only", text: "Major stories only", selected: policy === "exception_only" })
    );

    const localRows = [
      makeSettingRow(
        "Local news",
        "Include civic updates or everyday reporting from where you live.",
        policySel,
        null,
        "city region country civic"
      ),
    ];
    if (policy !== "none") {
      const selectedCats = state.profile.local_information.useful_categories || [];
      const catChips = selectedCats.length ? el("div", { class: "chip-list" },
        ...selectedCats.map((k, idx) => makeBadge(localCatLabels.get(k) || k, () => {
          state.profile.local_information.useful_categories.splice(idx, 1);
          renderAll();
          scheduleValidate();
        }))
      ) : null;
      const catSel = el("select", {
        class: "select",
        onchange: (e) => {
          const k = e.target.value;
          if (k && !state.profile.local_information.useful_categories.includes(k)) {
            state.profile.local_information.useful_categories.push(k);
            renderAll();
            scheduleValidate();
          }
          e.target.value = "";
        },
      }, el("option", { value: "", text: "Add local category..." }));
      for (const c of schema.local_categories) {
        if (!selectedCats.includes(c.key)) catSel.appendChild(el("option", { value: c.key, text: c.label }));
      }

      localRows.push(
        makeSettingRow(
          "Location",
          "City and country used to recognize local reporting.",
          null,
          el("div", { class: "grid-2" },
            el("input", {
              type: "text", class: "input", placeholder: "City (e.g. Lisbon)", value: state.profile.city || "",
              oninput: (e) => { state.profile.city = e.target.value; scheduleValidate(); },
            }),
            el("input", {
              type: "text", class: "input", placeholder: "Country or region",
              value: state.profile.country_region === "World" ? "" : state.profile.country_region,
              oninput: (e) => { state.profile.country_region = e.target.value.trim() || "World"; scheduleValidate(); },
            })
          ),
          "city country"
        ),
        makeSettingRow(
          "Nearby regions",
          "Optional surrounding area, comma-separated.",
          el("input", {
            type: "text", class: "input input-fixed", placeholder: "e.g. Iberia, Balkans",
            value: (state.profile.nearby_regions || []).join(", "),
            oninput: (e) => {
              state.profile.nearby_regions = e.target.value.split(",").map((s) => s.trim()).filter(Boolean);
              scheduleValidate();
            },
          }),
          null,
          "nearby area"
        ),
        makeSettingRow(
          "Useful categories",
          "Specific local topics to prioritize in your edition.",
          null,
          el("div", null, catChips, catSel),
          "civic education transit events"
        )
      );
    }

    // 4. Sources
    const feedListNode = state.feeds.length ? el("div", { class: "item-list" },
      ...state.feeds.map((feed, idx) => {
        const key = idx + ":" + (feed.url || "");
        const open = editingFeeds.has(key);
        const block = el("div", { class: "feed-block" },
          el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:12px;" },
            el("div", { class: "item-meta" },
              el("strong", { text: feed.name || "Untitled feed" }),
              el("span", { text: (feed.section ? feed.section + " · " : "") + (feed.url || "") })
            ),
            el("div", { class: "item-actions" },
              el("button", {
                type: "button", class: "btn", "data-variant": "ghost", "data-size": "xs",
                text: open ? "Done" : "Edit",
                onclick: () => {
                  if (open) editingFeeds.delete(key);
                  else editingFeeds.add(key);
                  renderContent();
                },
              }),
              el("button", {
                type: "button", class: "btn", "data-variant": "ghost", "data-size": "icon-xs",
                "aria-label": "Remove " + (feed.name || "feed"),
                onclick: () => { state.feeds.splice(idx, 1); renderAll(); scheduleValidate(); },
              }, iconSvg("x", 13))
            )
          )
        );
        if (open) {
          const extBox = el("input", { type: "checkbox", class: "input", checked: Boolean(feed.extract_linked_pages) });
          extBox.addEventListener("change", () => { feed.extract_linked_pages = extBox.checked; scheduleValidate(); });
          block.appendChild(el("div", { class: "feed-editor" },
            miniField("Name", el("input", {
              type: "text", class: "input", value: feed.name || "",
              oninput: (e) => { feed.name = e.target.value; scheduleValidate(); },
            })),
            miniField("Section", el("input", {
              type: "text", class: "input", value: feed.section || "", placeholder: "World, Culture, Local",
              oninput: (e) => { feed.section = e.target.value; scheduleValidate(); },
            })),
            miniField("Language", el("input", {
              type: "text", class: "input", value: feed.language || "", placeholder: "en",
              oninput: (e) => { feed.language = e.target.value; scheduleValidate(); },
            })),
            miniField("Priority (0–3)", el("input", {
              type: "number", class: "input", min: "0", max: "3", value: String(feed.priority ?? 1),
              oninput: (e) => { feed.priority = Number(e.target.value); scheduleValidate(); },
            })),
            el("label", { class: "check-row", style: "grid-column:1 / -1;" }, extBox, "Fetch full linked article page (for teaser-only feeds)")
          ));
        }
        return block;
      })
    ) : null;

    const urlIn = el("input", { type: "url", class: "input input-grow", placeholder: "Paste an RSS or Atom feed URL..." });
    const doAddFeed = () => {
      const u = urlIn.value.trim();
      if (!u) return;
      state.feeds.push({
        id: "",
        name: u.replace(/^https?:\/\//, "").split("/")[0].replace(/^www\./, ""),
        url: u,
        language: state.edition.language || "en",
        section: "",
        topics: [],
        priority: 1,
        extract_linked_pages: false,
        trusted_image_hosts: [],
      });
      urlIn.value = "";
      renderAll();
      scheduleValidate();
    };
    urlIn.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doAddFeed(); } });

    const opmlIn = el("input", { type: "file", accept: ".opml,.xml,text/xml,application/xml", style: "display:none;" });
    opmlIn.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const text = await file.text();
      e.target.value = "";
      const res = await postJson("/api/parse-opml", { opml: text, default_language: state.edition.language || "" });
      if (!res.ok) {
        toast("OPML error: " + (res.error || "invalid file"));
        return;
      }
      const seen = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
      let added = 0;
      for (const f of res.feeds) {
        const k = (f.url || "").trim().toLowerCase();
        if (!k || seen.has(k)) continue;
        seen.add(k);
        state.feeds.push(f);
        added++;
      }
      toast("Imported " + added + " feed" + (added === 1 ? "" : "s"));
      renderAll();
      scheduleValidate();
    });

    const existingUrls = new Set(state.feeds.map((f) => (f.url || "").trim().toLowerCase()));
    const availStarters = schema.starter_feeds.filter((f) => !existingUrls.has(f.url.toLowerCase()));
    const starterBox = (showStarterFeeds && availStarters.length) ? el("div", { class: "disclosure-box" },
      ...availStarters.map((sf) => el("button", {
        type: "button", class: "btn", "data-variant": "outline", "data-size": "xs",
        text: "+ " + sf.name,
        onclick: () => {
          state.feeds.push(Object.assign({}, sf));
          renderAll();
          scheduleValidate();
        },
      }))
    ) : null;

    let kagiSub = null;
    if (state.providers.kagi.enabled) {
      const cats = state.providers.kagi.categories || [];
      const kChips = el("div", { class: "chip-list" },
        ...cats.map((c, idx) => makeBadge(
          kagiLabels.get(c) || c,
          cats.length > 1 ? () => { state.providers.kagi.categories.splice(idx, 1); renderAll(); scheduleValidate(); } : null
        ))
      );
      const kSel = el("select", {
        class: "select",
        onchange: (e) => {
          const c = e.target.value;
          if (c && !state.providers.kagi.categories.includes(c)) {
            state.providers.kagi.categories.push(c);
            renderAll();
            scheduleValidate();
          }
          e.target.value = "";
        },
      }, el("option", { value: "", text: "Add category..." }));
      for (const c of schema.kagi_categories) {
        if (!cats.includes(c.id)) kSel.appendChild(el("option", { value: c.id, text: c.label }));
      }
      const kCustom = el("input", { type: "text", class: "input input-fixed", placeholder: "Or custom (kosovo, japan)..." });
      kCustom.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          const v = kCustom.value.trim().toLowerCase();
          if (v && !state.providers.kagi.categories.includes(v)) {
            state.providers.kagi.categories.push(v);
            kCustom.value = "";
            renderAll();
            scheduleValidate();
          }
        }
      });
      kagiSub = el("div", { class: "setting-sub" }, kChips, el("div", { class: "inline-bar" }, kSel, kCustom));
    }

    let resSub = null;
    if (state.providers.research.enabled) {
      const srcs = state.providers.research.sources || [];
      const rChips = el("div", { class: "chip-list" },
        ...srcs.map((s, idx) => makeBadge(
          resLabels.get(s) || s,
          srcs.length > 1 ? () => { state.providers.research.sources.splice(idx, 1); renderAll(); scheduleValidate(); } : null
        ))
      );
      const rSel = el("select", {
        class: "select",
        onchange: (e) => {
          const s = e.target.value;
          if (s && !state.providers.research.sources.includes(s)) {
            state.providers.research.sources.push(s);
            renderAll();
            scheduleValidate();
          }
          e.target.value = "";
        },
      }, el("option", { value: "", text: "Add archive..." }));
      for (const s of schema.research_sources) {
        if (!srcs.includes(s.id)) rSel.appendChild(el("option", { value: s.id, text: s.label }));
      }
      const winIn = el("input", {
        type: "number", class: "input input-num", min: "1", max: "90",
        value: String(state.providers.research.window_days || 14),
        oninput: (e) => { state.providers.research.window_days = Number(e.target.value); scheduleValidate(); },
      });
      resSub = el("div", { class: "setting-sub" },
        rChips,
        el("div", { class: "inline-bar" },
          rSel,
          el("span", { style: "font-size:12px;color:var(--muted-foreground);margin-left:auto;", text: "Lookback days" }),
          winIn
        )
      );
    }

    const sourceRows = [
      makeSettingRow(
        "Websites & RSS feeds",
        "Continuous feeds fetched right up to morning build time in their original voice.",
        null,
        el("div", null,
          feedListNode,
          el("div", { class: "inline-bar" },
            urlIn,
            el("button", { type: "button", class: "btn", "data-variant": "outline", text: "Add", onclick: doAddFeed }),
            el("label", { class: "btn", "data-variant": "outline", style: "cursor:pointer;" }, "Import OPML", opmlIn),
            availStarters.length ? el("button", {
              type: "button", class: "btn", "data-variant": "ghost",
              text: showStarterFeeds ? "Hide examples" : "Examples",
              onclick: () => { showStarterFeeds = !showStarterFeeds; renderContent(); },
            }) : null
          ),
          starterBox
        ),
        "rss atom opml websites blogs"
      ),
      makeSettingRow(
        "Kagi News briefs",
        "Optional curated multi-source daily summaries. Noncommercial.",
        makeSwitch(Boolean(state.providers.kagi.enabled), (on) => { state.providers.kagi.enabled = on; }, "Kagi News briefs"),
        kagiSub,
        "kagi news summaries"
      ),
      makeSettingRow(
        "Research & publications",
        "Optional academic papers and software releases matched to your interests.",
        makeSwitch(Boolean(state.providers.research.enabled), (on) => { state.providers.research.enabled = on; }, "Research and publications"),
        resSub,
        "arxiv pubmed openalex eric plos github papers"
      ),
    ];

    // 5. Delivery
    const basicCover = state.edition.cover_style === "none";
    const deliveryRows = [
      makeSettingRow(
        "Basic cover",
        'Use a plain centered "agu" title page in Inter instead of the morning poster cover.',
        makeSwitch(basicCover, (on) => { state.edition.cover_style = on ? "none" : "aperture"; }, "Basic cover"),
        null,
        "poster aperture minimal title"
      ),
      makeSettingRow(
        "Article photos",
        "Embed selected images from stories inside your EPUB.",
        makeSwitch(Boolean(state.edition.fetch_images), (on) => { state.edition.fetch_images = on; }, "Article photos"),
        null,
        "images pictures"
      ),
    ];
    if (state.edition.fetch_images) {
      deliveryRows.push(makeSettingRow(
        "Grayscale photos",
        "Convert embedded story images to monochrome for e-ink screens.",
        makeSwitch(Boolean(state.edition.grayscale_images), (on) => { state.edition.grayscale_images = on; }, "Grayscale photos"),
        null,
        "monochrome eink black white"
      ));
    }
    const koboSub = state.kobo.enabled ? el("div", { class: "setting-sub" },
      el("div", { class: "grid-2" },
        miniField("Kobo store folder", el("input", {
          type: "text", class: "input", value: state.kobo.state_dir || "var/kobo",
          oninput: (e) => { state.kobo.state_dir = e.target.value; scheduleValidate(); },
        })),
        miniField("Keep latest unpinned issues", el("input", {
          type: "number", class: "input", min: "1", max: "365", value: String(state.kobo.keep_latest || 14),
          oninput: (e) => { state.kobo.keep_latest = Number(e.target.value); scheduleValidate(); },
        }))
      )
    ) : null;
    deliveryRows.push(makeSettingRow(
      "Auto-publish to Kobo Sync",
      "Send each morning build to your Kobo shelf and prune old unpinned issues. Editions in Kobo Collections stay forever.",
      makeSwitch(Boolean(state.kobo.enabled), (on) => { state.kobo.enabled = on; }, "Auto-publish to Kobo Sync"),
      koboSub,
      "kobo clara sync wireless prune"
    ));

    return [
      { id: "general", title: "General", subtitle: "Reading pace, languages, and identity.", icon: "general", rows: generalRows },
      { id: "interests", title: "Interests", subtitle: "Subjects to follow and words to exclude.", icon: "interests", rows: interestRows, count: chosen.length || null },
      { id: "local", title: "Local", subtitle: "Optional local civic and cultural reporting.", icon: "local", rows: localRows, count: policy !== "none" ? "On" : null },
      { id: "sources", title: "Sources", subtitle: "Where your morning stories come from.", icon: "sources", rows: sourceRows, count: sourceCount() || null },
      { id: "delivery", title: "Delivery", subtitle: "Cover style, photos, and Kobo Sync.", icon: "delivery", rows: deliveryRows },
    ];
  }

  function renderNav(models) {
    const nav = $("nav-list");
    nav.textContent = "";
    for (const sec of models) {
      const isAct = activeSection === sec.id && !showRawConfig;
      nav.appendChild(el("button", {
        type: "button",
        class: "nav-item" + (isAct ? " active" : ""),
        onclick: () => {
          showRawConfig = false;
          if (searchQuery) {
            searchQuery = "";
            $("search-input").value = "";
            renderContent();
          }
          activeSection = sec.id;
          renderNav(buildSectionModels());
          const target = document.getElementById("sec-" + sec.id);
          if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
        },
      },
        el("span", { class: "nav-left" },
          el("span", { class: "nav-icon" }, iconSvg(sec.icon)),
          sec.title
        ),
        sec.count !== null && sec.count !== undefined
          ? el("span", { class: "badge", "data-variant": "outline", text: String(sec.count) })
          : null
      ));
    }

    nav.appendChild(el("div", { class: "nav-sep" }));
    nav.appendChild(el("button", {
      type: "button",
      class: "nav-item" + (showRawConfig ? " active" : ""),
      onclick: () => {
        showRawConfig = !showRawConfig;
        renderContent();
        renderNav(buildSectionModels());
        if (showRawConfig) {
          const target = document.getElementById("sec-config");
          if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      },
    },
      el("span", { class: "nav-left" },
        el("span", { class: "nav-icon" }, iconSvg("config")),
        showRawConfig ? "Hide config file" : "Config file"
      )
    ));
  }

  function renderSavedBanner() {
    if (!savedResult) return null;
    const card = el("div", { class: "notice-card" },
      el("strong", { text: "Saved to " + savedResult.path })
    );
    for (const cmd of [
      "agu doctor --config " + savedResult.path,
      "agu build --config " + savedResult.path,
    ]) {
      card.appendChild(el("div", { class: "cmd-line" },
        el("code", { text: cmd }),
        el("button", {
          type: "button", class: "btn", "data-variant": "outline", "data-size": "sm", text: "Copy",
          onclick: async () => {
            try { await navigator.clipboard.writeText(cmd); toast("Copied command"); } catch (_) {}
          },
        })
      ));
    }
    return card;
  }

  function attachScrollSpy() {
    if (scrollObserver) scrollObserver.disconnect();
    if (!("IntersectionObserver" in window)) return;
    scrollObserver = new IntersectionObserver((entries) => {
      if (searchQuery || showRawConfig) return;
      const visible = entries
        .filter((e) => e.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (visible.length) {
        const nextId = visible[0].target.id.replace(/^sec-/, "");
        if (nextId !== activeSection) {
          activeSection = nextId;
          renderNav(buildSectionModels());
        }
      }
    }, { rootMargin: "-12% 0px -70% 0px", threshold: 0 });
    for (const sec of document.querySelectorAll("section.section-group[id^='sec-']")) {
      if (sec.id !== "sec-config") scrollObserver.observe(sec);
    }
  }

  function renderContent() {
    const inner = $("content-inner");
    inner.textContent = "";

    const banner = renderSavedBanner();
    if (banner) inner.appendChild(banner);

    const q = searchQuery.trim().toLowerCase();
    const models = buildSectionModels();
    let totalRendered = 0;

    for (const sec of models) {
      const rows = q ? sec.rows.filter((r) => r.searchText.includes(q)) : sec.rows;
      if (!rows.length) continue;
      totalRendered += rows.length;
      inner.appendChild(el("section", { class: "section-group", id: "sec-" + sec.id },
        el("div", { class: "section-header" },
          el("h2", { class: "section-title", text: sec.title }),
          !q ? el("p", { class: "section-sub", text: sec.subtitle }) : null
        ),
        el("div", { class: "settings-card" }, ...rows.map((r) => r.node))
      ));
    }

    if (q && totalRendered === 0) {
      inner.appendChild(el("div", { class: "empty-state", text: 'No settings match "' + searchQuery.trim() + '".' }));
    }

    if (showRawConfig) {
      inner.appendChild(el("section", { class: "section-group", id: "sec-config" },
        el("div", { class: "section-header" },
          el("h2", { class: "section-title", text: "Config file" }),
          el("p", { class: "section-sub", text: boot.target_path })
        ),
        (!isValid && lastError) ? el("div", { class: "notice-card error", text: lastError }) : null,
        el("pre", { class: "code-view", id: "code-view", text: lastToml || "# Generating..." })
      ));
    }

    attachScrollSpy();
  }

  function renderAll() {
    const models = buildSectionModels();
    renderNav(models);
    renderContent();
  }

  function renderStatus() {
    const dot = $("status-dot");
    const txt = $("status-text");
    if (savedResult) {
      dot.className = "status-dot ok";
      txt.textContent = "Saved";
    } else if (isValid) {
      dot.className = "status-dot ok";
      txt.textContent = "Ready to save";
    } else if (sourceCount() === 0) {
      dot.className = "status-dot";
      txt.textContent = "Add a source to save";
    } else {
      dot.className = "status-dot err";
      txt.textContent = lastError || "Check settings";
    }
    $("save-btn").disabled = !isValid;
    $("download-btn").disabled = !lastToml;
    const codeView = $("code-view");
    if (codeView) codeView.textContent = lastToml;
  }

  async function postJson(path, payload) {
    try {
      const res = await fetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Agu-Csrf": csrf },
        body: JSON.stringify(payload),
      });
      return await res.json();
    } catch (err) {
      return { ok: false, error: String(err) };
    }
  }

  function scheduleValidate() {
    savedResult = null;
    clearTimeout(validateTimer);
    validateTimer = setTimeout(runValidate, 140);
  }

  async function runValidate() {
    const res = await postJson("/api/validate", state);
    if (res.ok) {
      isValid = true;
      lastError = "";
      lastToml = res.toml;
    } else {
      isValid = false;
      lastError = res.error || "Invalid configuration";
      if (res.toml) lastToml = res.toml;
    }
    renderStatus();
  }

  $("search-input").addEventListener("input", (e) => {
    searchQuery = e.target.value;
    renderContent();
  });

  $("save-btn").addEventListener("click", async () => {
    const res = await postJson("/api/save", state);
    if (!res.ok) {
      isValid = false;
      lastError = res.error || "Save failed";
      renderStatus();
      toast(lastError);
      return;
    }
    savedResult = res;
    isValid = true;
    lastToml = res.toml;
    renderContent();
    renderStatus();
    toast("Saved " + boot.target_name);
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  $("download-btn").addEventListener("click", () => {
    if (!lastToml) return;
    const blob = new Blob([lastToml], { type: "application/toml;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = boot.target_name || "agu.toml";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast("Downloaded " + (boot.target_name || "agu.toml"));
  });

  $("stop-btn").addEventListener("click", async () => {
    await postJson("/api/shutdown", {});
    $("status-dot").className = "status-dot ok";
    $("status-text").textContent = "Server stopped";
    $("save-btn").disabled = true;
    $("stop-btn").disabled = true;
    toast("Server stopped — you can close this tab");
  });

  renderAll();
  runValidate();
})();
