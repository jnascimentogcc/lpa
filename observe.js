// Executed by the browser adapter. No model-supplied JavaScript is evaluated.
() => {
  const sensitive =
    /password|senha|passe|secret|credential|token|session|signature|auth|cookie|csrf|otp|api.?key|cvv|card|pin\b|one-time-code|cc-|código/i;
  const controls =
    "input,textarea,select,button,a[href],[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[contenteditable=true]";
  const visible = (e) =>
    e.checkVisibility({ visibilityProperty: true, opacityProperty: true }) &&
    e.getClientRects().length &&
    !e.closest("[inert],[aria-hidden=true]");
  const nodes = [...document.querySelectorAll(controls)].filter(
    (e) =>
      visible(e) &&
      (e.tagName !== "A" || ["http:", "https:"].includes(e.protocol)) &&
      !e.disabled &&
      !["hidden", "file", "password"].includes(e.type) &&
      !e.readOnly &&
      e.getAttribute("aria-disabled") !== "true",
  );
  const label = (e) =>
    (
      e.getAttribute("aria-label") ||
      e.labels?.[0]?.innerText.trim().split("\n")[0] ||
      e.getAttribute("placeholder") ||
      e.innerText?.trim() ||
      (["submit", "button"].includes(e.type) && e.value) ||
      e.title ||
      e.name ||
      e.id ||
      e.type ||
      e.tagName
    ).slice(0, 160);
  const consent = (e) => {
    if (
      !e.matches(
        "button,[role=button],input[type=button],input[type=submit],a[href]",
      )
    )
      return false;
    const name = label(e).trim().replace(/\s+/g, " ").replace(/[.!]$/, "");
    if (
      !/^(?:aceit(?:ar|o)|permitir|concordo|accept|allow|agree|i agree|ok)(?: (?:todos|todas|tudo|all))?(?: (?:os )?cookies)?$/i.test(
        name,
      )
    )
      return false;
    if (
      e.form &&
      e.form.querySelector(
        "input:not([type=hidden]):not([type=submit]):not([type=button]),textarea,select",
      )
    )
      return false;
    if (/cookies?/i.test(name)) return true;
    for (
      let n = e.parentElement, i = 0;
      n && n !== document.body && i < 6;
      n = n.parentElement, i++
    ) {
      if (
        n.matches("main,article,form:not([id*=cookie i])") ||
        n.querySelector(
          "input:not([type=hidden]):not([type=button]):not([type=submit]),textarea,select",
        )
      )
        break;
      if (
        /\bcookies?\b/i.test(n.innerText.slice(0, 2000)) ||
        /cookie|onetrust|cookiebot/i.test(n.id + " " + n.className)
      )
        return true;
    }
    return false;
  };
  // Custom overlays may leave all background links in the accessibility tree.
  // Require a foreground hit, so closed/off-screen popup templates don't win.
  const foreground = (e) => {
    const r = e.getBoundingClientRect();
    const x = (Math.max(0, r.left) + Math.min(innerWidth, r.right)) / 2;
    const y = (Math.max(0, r.top) + Math.min(innerHeight, r.bottom)) / 2;
    return e.contains(document.elementFromPoint(x, y));
  };
  const layerOf = (e) => {
    for (
      let n = e.parentElement;
      n && n !== document.body;
      n = n.parentElement
    ) {
      if (
        n.matches(
          "dialog[open],[aria-modal=true],[role=alertdialog], [role=dialog]",
        )
      )
        return n;
      if (
        /(?:^|[-_ ])(?:modal|popup|dialog)(?:$|[-_ ])/i.test(n.className) &&
        getComputedStyle(n).position === "fixed"
      )
        return n;
    }
    return null;
  };
  const layers = new Set();
  for (const e of nodes) {
    const layer = layerOf(e);
    if (layer && !layers.has(layer) && foreground(e)) layers.add(layer);
  }
  const dialog = [...layers].find(
    (layer) =>
      ![...layers].some((other) => other !== layer && layer.contains(other)) &&
      (layer.matches("dialog:modal,[aria-modal=true]") ||
        [
          ...layer.querySelectorAll(
            "input,textarea,select,[contenteditable=true]",
          ),
        ].some((e) => visible(e) && foreground(e))),
  );
  const safe = nodes.filter(
    (e) =>
      (consent(e) && (!dialog || foreground(e))) ||
      ((!dialog || dialog.contains(e)) &&
        !sensitive.test([e.autocomplete, e.name, e.id, label(e)].join(" "))),
  );
  const priority = (e) => {
    if (consent(e)) return 0;
    if (e.closest("[role=dialog],dialog[open],[aria-modal=true]")) return 1;
    const r = e.getBoundingClientRect();
    return r.bottom >= 0 && r.top <= innerHeight ? 2 : 3;
  };
  const shown =
    safe.length <= 120
      ? safe
      : safe
          .map((e) => ({ e, p: priority(e) }))
          .sort((a, b) => a.p - b.p)
          .slice(0, 120)
          .map((x) => x.e);
  const fields = shown.map((e, i) => {
    const kind =
      e.tagName === "A"
        ? "link"
        : e.tagName === "BUTTON" ||
            ["button", "submit", "image", "reset"].includes(e.type)
          ? "button"
          : e.isContentEditable
            ? "editable"
            : e.type || "button";
    const f = {
      id: "e" + i,
      label: label(e),
      kind,
      required: !!e.required,
      value: ["checkbox", "radio"].includes(kind)
        ? e.checked
        : kind === "editable"
          ? e.innerText.slice(0, 1000)
          : String(e.value || "").slice(0, 1000),
      options: e.options
        ? [...e.options].slice(0, 150).map((o) => o.label.slice(0, 150))
        : [],
      error: e.validationMessage || "",
    };
    if (kind === "link") {
      f.destination = e.protocol.startsWith("http")
        ? e.origin + e.pathname
        : "";
      if (e.hash && e.pathname === location.pathname) f.samePage = true;
    }
    if (e.form && kind === "button")
      f.destination = (
        e.hasAttribute("formaction") ? e.formAction : e.form.action
      ).split(/[?#]/)[0];
    if (consent(e)) f.cookieConsent = true;
    if (e.form && ["submit", "image"].includes(e.type)) {
      f.submitMethod = (
        e.getAttribute("formmethod") || e.form.method
      ).toUpperCase();
      f.search =
        e.form.matches("[role=search]") ||
        !!e.form.querySelector("input[type=search]") ||
        /^(pesquisar|procurar|buscar|filtrar|search|find|filter)$/i.test(
          f.label,
        );
    }
    return f;
  });
  const text = [
    ...(dialog || document).querySelectorAll(
      "h1,h2,h3,p,li,tr,[role=status],[role=alert],article,main,div:not(:has(*)),span:not(:has(*))",
    ),
  ]
    .filter(
      (e) =>
        visible(e) &&
        e.getBoundingClientRect().bottom >= 0 &&
        e.getBoundingClientRect().top <= innerHeight &&
        !e.querySelector("input,textarea,select,[contenteditable=true]"),
    )
    .slice(0, 70)
    .map((e) => e.innerText.slice(0, 450))
    .filter((t) => !sensitive.test(t))
    .join("\n")
    .slice(0, 5500);
  return {
    nodes: shown,
    // Kept in the browser handle only. Never sent to the model.
    approvalFields: shown.map((e) => {
      if (!e.form || e.type !== "submit" || label(e).length >= 160) return null;
      const names = [];
      for (const x of e.form.elements) {
        if (
          x.matches(
            ":disabled,fieldset,output,button,input[type=button],input[type=submit],input[type=reset]",
          )
        )
          continue;
        // A hidden, sensitive or truncated control makes this a manual approval.
        if (
          !shown.includes(x) ||
          !x.matches("input,textarea,select") ||
          label(x).length >= 160
        )
          return null;
        names.push(x.name || label(x));
      }
      if (!names.length) return null;
      if (e.name) names.push(e.name);
      return names;
    }),
    formData: shown.map((e) =>
      e.form && ["submit", "image"].includes(e.type)
        ? [...e.form.elements].map((x) => [
            x.name,
            x.type,
            x.value,
            x.checked,
            x.disabled,
          ])
        : null,
    ),
    bindings: shown.map((e) => [
      e.href,
      e.form?.action,
      e.formAction,
      e.formMethod,
      e.form?.method,
      e.target,
      e.name,
      e.value,
      e.innerText,
    ]),
    fields,
    text,
    dialogOpen: !!dialog,
    login: !![...document.querySelectorAll("input[type=password]")].find(
      visible,
    ),
    href: location.href,
  };
};
