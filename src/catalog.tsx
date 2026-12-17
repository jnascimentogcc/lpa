import { t } from "./i18n";
import { useState } from "react";
import { Copy, Pencil, Plus, Trash2, X, Search, Sparkles } from "lucide-react";
import { SuggestionDialog } from "./assistant";

type Entry = {
  updated_at?: string;
  id: number;
  name: string;
  slug: string;
  active: boolean;
};
export type Site = Entry & { url: string; description: string };
export type Action = Entry & {
  site_id: number;
  goal: string;
  criterion: string | null;
};
export type Catalog = { sites: Site[]; actions: Action[] };
export type Kind = keyof Catalog;
export type Choice = { site: Site; action: Action };

export async function request(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<Response> {
  const res = await fetch("/api/" + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = (await res.json().catch(() => ({}))).detail;
    throw new Error(
      typeof detail === "string"
        ? detail
        : t("Verifica os campos e a ligação ao servidor."),
    );
  }
  return res;
}
export async function api<T>(path: string): Promise<T> {
  return (await request(path)).json();
}

export async function loadCatalog(): Promise<Catalog> {
  const [sites, actions] = await Promise.all([
    api<Site[]>("sites"),
    api<Action[]>("actions"),
  ]);
  return { sites, actions };
}

export function CopyLink({ site, action }: Choice) {
  const [message, setMessage] = useState("");
  const link = location.origin + "/executar/" + site.slug + "/" + action.slug;
  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setMessage(t("Link copiado"));
      setTimeout(() => setMessage(""), 2200);
    } catch {
      window.prompt(t("Copia o link da configuração guardada"), link);
    }
  }
  return (
    <button
      type="button"
      className="outline"
      title={t("Copiar link da configuração guardada")}
      onClick={copy}
    >
      <Copy />
      {message || t("Copiar link")}
    </button>
  );
}

function slugify(name: string) {
  return name
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");
}

export function CatalogPage({
  kind,
  catalog,
  refresh,
}: {
  kind: Kind;
  catalog: Catalog;
  refresh: () => Promise<void>;
}) {
  const actions = kind === "actions";
  const [query, search] = useState("");
  const [filter, setFilter] = useState("");
  const [draft, setDraft] = useState<Site | Action>();
  const [suggesting, setSuggesting] = useState(false);
  const [custom, setCustom] = useState(false);
  const [error, warn] = useState("");
  const [busy, lock] = useState(false);
  const siteOf = (row: Action) =>
    catalog.sites.find((s) => s.id === row.site_id);
  const rows = (catalog[kind] as (Site | Action)[]).filter((row) => {
    if ("site_id" in row && filter && String(row.site_id) !== filter)
      return false;
    const extra =
      "url" in row
        ? row.url + " " + row.description
        : siteOf(row)?.name + " " + row.goal;
    return slugify([row.name, row.slug, extra].join(" ")).includes(
      slugify(query),
    );
  });
  function begin(row?: Site | Action) {
    warn("");
    setCustom(!!row?.id);
    setDraft(row);
  }
  function create() {
    const common = { id: 0, name: "", slug: "", active: true };
    begin(
      actions
        ? {
            ...common,
            site_id: Number(filter) || catalog.sites[0].id,
            goal: "",
            criterion: "",
          }
        : { ...common, url: "", description: "" },
    );
  }
  async function submit(row: Site | Action, remove = false) {
    if (remove && !window.confirm(t("Eliminar «") + row.name + "»?")) return;
    lock(true);
    warn("");
    const common = { name: row.name, slug: row.slug, active: row.active };
    const body =
      "url" in row
        ? { ...common, url: row.url, description: row.description }
        : {
            ...common,
            site_id: row.site_id,
            goal: row.goal,
            criterion: row.criterion || null,
          };
    try {
      await request(
        kind + (row.id ? "/" + row.id : ""),
        remove ? "DELETE" : row.id ? "PUT" : "POST",
        remove ? undefined : body,
      );
      begin();
      if (!remove) {
        search("");
        if (filter && "site_id" in row) setFilter(String(row.site_id));
      }
      await refresh();
    } catch (e) {
      warn((e as Error).message);
    } finally {
      lock(false);
    }
  }
  const siteOptions = catalog.sites.map((s) => (
    <option key={s.id} value={s.id}>
      {s.name}
      {!s.active ? " (inativo)" : ""}
    </option>
  ));
  const alert = error && <aside role="alert">{error}</aside>;
  return (
    <div className={draft ? "catalog editing" : "catalog"}>
      <section>
        <div className="tools">
          <div className="select">
            <Search />
            <input
              aria-label={t("Pesquisar")}
              placeholder={t("Pesquisar por nome ou slug")}
              value={query}
              onChange={(e) => search(e.target.value)}
            />
          </div>
          {actions && (
            <select
              aria-label={t("Filtrar por site")}
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">{t("Todos os sites")}</option>
              {siteOptions}
            </select>
          )}
          <button
            className="primary"
            disabled={busy || !!draft || (actions && !catalog.sites.length)}
            onClick={create}
          >
            <Plus />
            {actions ? t("Nova ação") : t("Novo site")}
          </button>
        </div>
        {!draft && alert}
        {!rows.length && (
          <p className="empty">
            {actions && !catalog.sites.length
              ? t("Cria primeiro um site para lhe associar ações.")
              : query || filter
                ? t("Sem resultados para esta pesquisa.")
                : actions
                  ? t("Adiciona a primeira ação.")
                  : t("Adiciona o primeiro site.")}
          </p>
        )}
        {rows.map((row) => {
          const site = "site_id" in row ? siteOf(row) : undefined;
          const enabled = row.active && (!actions || site?.active);
          return (
            <article key={row.id}>
              <div className="entry">
                <b>{row.name}</b>{" "}
                <span className={enabled ? "enabled" : ""}>
                  {enabled
                    ? t("Ativo")
                    : row.active
                      ? t("Site inativo")
                      : t("Inativo")}
                </span>
                <p>{site?.name || ("url" in row && row.url)}</p>
                <small>
                  /{site ? site.slug + "/" : ""}
                  {row.slug}
                </small>
              </div>
              <div className="commands">
                {site && enabled && "goal" in row && (
                  <CopyLink site={site} action={row} />
                )}
                <button
                  className="outline"
                  disabled={busy || !!draft}
                  onClick={() => begin(row)}
                >
                  <Pencil />
                  {t("Editar")}{" "}
                </button>
                <button
                  className="outline danger"
                  title={t("Eliminar")}
                  aria-label={t("Eliminar") + " " + row.name}
                  disabled={busy || !!draft}
                  onClick={() => submit(row, true)}
                >
                  <Trash2 />
                </button>
              </div>
            </article>
          );
        })}
      </section>
      {draft && (
        <section className="editor">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              submit(draft);
            }}
          >
            <div className="tools">
              <h2>
                {draft.id
                  ? actions
                    ? t("Editar ação")
                    : t("Editar site")
                  : actions
                    ? t("Nova ação")
                    : t("Novo site")}
              </h2>
              <button
                type="button"
                disabled={busy}
                onClick={() => begin()}
                aria-label={t("Fechar")}
              >
                <X />
              </button>
            </div>
            {"site_id" in draft && (
              <>
                <label htmlFor="parent">Site</label>
                <select
                  required
                  id="parent"
                  value={draft.site_id}
                  onChange={(e) =>
                    setDraft({ ...draft, site_id: Number(e.target.value) })
                  }
                >
                  {siteOptions}
                </select>
              </>
            )}
            <label htmlFor="name">{t("Nome")}</label>
            <input
              id="name"
              autoFocus
              required
              maxLength={120}
              value={draft.name}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  name: e.target.value,
                  slug: custom ? draft.slug : slugify(e.target.value),
                })
              }
            />
            <label htmlFor="slug">Slug</label>
            <input
              id="slug"
              required
              maxLength={120}
              value={draft.slug}
              onChange={(e) => {
                setCustom(true);
                setDraft({ ...draft, slug: e.target.value });
              }}
              onBlur={() => setDraft({ ...draft, slug: slugify(draft.slug) })}
            />
            <p className="hint">
              {t("Alterar o slug invalida os links anteriores.")}
            </p>
            {"url" in draft ? (
              <>
                <label htmlFor="initial">{t("URL inicial")}</label>
                <input
                  id="initial"
                  type="url"
                  required
                  placeholder="https://…"
                  value={draft.url}
                  onChange={(e) => setDraft({ ...draft, url: e.target.value })}
                />
                <label htmlFor="description">{t("Descrição")}</label>
                <textarea
                  id="description"
                  maxLength={1000}
                  value={draft.description}
                  onChange={(e) =>
                    setDraft({ ...draft, description: e.target.value })
                  }
                />
              </>
            ) : (
              <>
                <div className="suggest-row">
                  <label htmlFor="instructions">{t("Instruções")}</label>
                  <button
                    type="button"
                    className="outline suggest-trigger"
                    disabled={busy || !draft.name.trim() || !siteOf(draft)}
                    onClick={() => setSuggesting(true)}
                    aria-describedby="ai-notice"
                  >
                    <Sparkles />
                    {t("Sugerir com IA")}{" "}
                  </button>
                </div>
                <p id="ai-notice" className="hint">
                  {t(
                    "Ao pedir sugestões, envias à OpenAI o nome, URL e descrição do site, o nome da ação e os dois textos. Remove dados sensíveis antes de continuar.",
                  )}{" "}
                </p>
                <textarea
                  required
                  id="instructions"
                  maxLength={3000}
                  value={draft.goal}
                  onChange={(e) => setDraft({ ...draft, goal: e.target.value })}
                />
                <label htmlFor="completion">
                  {t("Critério de conclusão")} <small>{t("Opcional")}</small>
                </label>
                <textarea
                  id="completion"
                  maxLength={2000}
                  placeholder={t("Em branco, o LLM deduz o critério.")}
                  value={draft.criterion || ""}
                  onChange={(e) =>
                    setDraft({ ...draft, criterion: e.target.value })
                  }
                />
                <p className="hint">
                  {t("Usa variáveis como")} <b>{"{{telefone}}"}</b>{" "}
                  {t(
                    "nas instruções e no critério para receber valores em cada execução.",
                  )}{" "}
                </p>
              </>
            )}
            <label className="capture">
              <input
                type="checkbox"
                checked={draft.active}
                onChange={(e) =>
                  setDraft({ ...draft, active: e.target.checked })
                }
              />
              {t("Ativo")}{" "}
            </label>
            <p className="hint notice">
              {t(
                "O catálogo fica guardado neste computador. Não guardes palavras-passe, credenciais ou dados sensíveis.",
              )}{" "}
            </p>
            {alert}
            <div className="commands">
              <button type="button" disabled={busy} onClick={() => begin()}>
                {t("Cancelar")}{" "}
              </button>
              <button className="primary" disabled={busy}>
                {t("Guardar")}{" "}
              </button>
            </div>
          </form>
          {suggesting && "goal" in draft && (
            <SuggestionDialog
              draft={draft}
              close={() => setSuggesting(false)}
              apply={(changes) => {
                setDraft({ ...draft, ...changes });
                setSuggesting(false);
              }}
            />
          )}
        </section>
      )}
    </div>
  );
}
